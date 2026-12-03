from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .domain_assets import DomainAssetStore
from .nbt import encode_structure_nbt


class StructureStudio:
    """Voxel/room-graph editor over the shared project asset registry."""

    def __init__(self, assets: DomainAssetStore):
        self.assets = assets

    def create(self, structure_id: str, name: str, size: dict[str, int], palette: list[str], confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "size": size}
        normalized_size = self._size(size)
        if not isinstance(palette, list) or not palette or len(palette) > 256 or any(not isinstance(x, str) or not x for x in palette):
            raise ValueError("palette must contain 1–256 block registry IDs")
        return self.assets.create_asset("structures", structure_id, name, {
            "format": "mms-structure-v1",
            "size": normalized_size,
            "palette": list(dict.fromkeys(palette)),
            "blocks": [],
            "rooms": [],
            "connections": [],
            "mechanics": [],
        })

    def _size(self, size: dict[str, int]) -> dict[str, int]:
        if not isinstance(size, dict):
            raise ValueError("size must be an object with x/y/z")
        result = {}
        for axis in ("x", "y", "z"):
            value = size.get(axis)
            if type(value) is not int or not 1 <= value <= 128:
                raise ValueError("structure size axis {} must be an integer from 1 to 128".format(axis))
            result[axis] = value
        return result

    def _asset(self, structure_id: str) -> dict[str, Any]:
        result = self.assets.get_asset(structure_id)
        if result.get("status") != "ok" or result["asset"]["kind"] != "structures":
            raise ValueError("structure asset not found: " + structure_id)
        return result["asset"]

    def inspect(self, structure_id: str) -> dict[str, Any]:
        asset = self._asset(structure_id)
        properties = asset["properties"]
        return {
            "status": "ok",
            "structure": {
                "id": asset["id"], "name": asset["name"], "revision": asset["revision"],
                "size": properties.get("size", {}),
                "paletteCount": len(properties.get("palette", [])),
                "blockCount": len(properties.get("blocks", [])),
                "roomCount": len(properties.get("rooms", [])),
                "connectionCount": len(properties.get("connections", [])),
                "mechanicCount": len(properties.get("mechanics", [])),
            },
        }

    def place_block(self, structure_id: str, expected_revision: int, position: dict[str, int], block_id: str, state: dict[str, Any] | None = None, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "position": position, "blockId": block_id}
        asset = self._asset(structure_id)
        properties = copy.deepcopy(asset["properties"])
        size = self._size(properties.get("size", {}))
        pos = self._position(position, size)
        palette = properties.setdefault("palette", [])
        if block_id not in palette:
            if len(palette) >= 256:
                raise ValueError("structure palette limit of 256 entries reached")
            palette.append(block_id)
        blocks = properties.setdefault("blocks", [])
        existing = next((b for b in blocks if b.get("pos") == pos), None)
        new_block = {"pos": pos, "block": block_id, "state": copy.deepcopy(state or {})}
        if existing:
            blocks[blocks.index(existing)] = new_block
        else:
            if len(blocks) >= 65536:
                raise ValueError("structure block limit of 65536 reached")
            blocks.append(new_block)
        return self.assets.update_asset(structure_id, expected_revision, properties=properties)

    def remove_block(self, structure_id: str, expected_revision: int, position: dict[str, int], confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "position": position}
        asset = self._asset(structure_id)
        properties = copy.deepcopy(asset["properties"])
        pos = self._position(position, self._size(properties.get("size", {})))
        before = len(properties.get("blocks", []))
        properties["blocks"] = [b for b in properties.get("blocks", []) if b.get("pos") != pos]
        if len(properties["blocks"]) == before:
            return {"status": "not_found", "position": pos}
        return self.assets.update_asset(structure_id, expected_revision, properties=properties)

    def add_room(self, structure_id: str, expected_revision: int, room_id: str, name: str, bounds: dict[str, Any], confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "roomId": room_id}
        if not isinstance(room_id, str) or not room_id.strip() or len(room_id) > 64:
            raise ValueError("room_id must be a non-empty string of at most 64 characters")
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ValueError("room name must be a non-empty string of at most 120 characters")
        asset = self._asset(structure_id)
        properties = copy.deepcopy(asset["properties"])
        size = self._size(properties.get("size", {}))
        if not isinstance(bounds, dict):
            raise ValueError("room bounds must be an object")
        minimum = bounds.get("min")
        maximum = bounds.get("max")
        min_pos = self._position(minimum, size)
        max_pos = self._position(maximum, size)
        if any(min_pos[axis] > max_pos[axis] for axis in ("x", "y", "z")):
            raise ValueError("room minimum bounds must not exceed maximum bounds")
        rooms = properties.setdefault("rooms", [])
        if not isinstance(rooms, list) or any(not isinstance(room, dict) for room in rooms):
            raise ValueError("existing room collection is malformed")
        if any(room.get("id") == room_id for room in rooms):
            raise ValueError("room id already exists")
        rooms.append({"id": room_id, "name": name.strip(), "bounds": {"min": min_pos, "max": max_pos}})
        # Validate the candidate before writing so a rejected room never leaves corrupt persisted state.
        issues = []
        for edge in properties.get("connections", []):
            if not isinstance(edge, dict) or edge.get("from") not in {r["id"] for r in rooms} or edge.get("to") not in {r["id"] for r in rooms}:
                issues.append({"code": "ROOM_CONNECTION_INVALID", "edge": edge})
        if issues:
            raise ValueError("room graph is invalid: " + str(issues))
        return self.assets.update_asset(structure_id, expected_revision, properties=properties)

    def add_connection(self, structure_id: str, expected_revision: int, from_room: str, to_room: str, connection_type: str = "door", confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "from": from_room, "to": to_room}
        asset = self._asset(structure_id)
        properties = copy.deepcopy(asset["properties"])
        rooms = {room.get("id") for room in properties.get("rooms", [])}
        if from_room not in rooms or to_room not in rooms or from_room == to_room:
            raise ValueError("room connection endpoints must be two different existing rooms")
        connections = properties.setdefault("connections", [])
        edge = {"from": from_room, "to": to_room, "type": connection_type}
        if edge not in connections:
            connections.append(edge)
        return self.assets.update_asset(structure_id, expected_revision, properties=properties)

    def _position(self, position: dict[str, int], size: dict[str, int]) -> dict[str, int]:
        if not isinstance(position, dict):
            raise ValueError("position must be an object with x/y/z")
        result = {}
        for axis in ("x", "y", "z"):
            value = position.get(axis)
            if type(value) is not int or not 0 <= value < size[axis]:
                raise ValueError("position axis {} is outside structure bounds".format(axis))
            result[axis] = value
        return result

    def validate(self, structure_id: str) -> dict[str, Any]:
        asset = self._asset(structure_id)
        props = asset["properties"]
        issues = []
        try:
            size = self._size(props.get("size", {}))
        except ValueError as exc:
            return {"status": "invalid", "issues": [{"code": "SIZE_INVALID", "message": str(exc)}]}
        palette = props.get("palette", [])
        if not isinstance(palette, list) or not palette or len(palette) > 256:
            issues.append({"code": "PALETTE_INVALID", "message": "palette must contain 1–256 block IDs"})
            palette = []
        blocks = props.get("blocks", [])
        if not isinstance(blocks, list) or len(blocks) > 65536:
            issues.append({"code": "BLOCKS_INVALID", "message": "blocks must be an array of at most 65536 entries"})
            blocks = []
        seen = set()
        for index, block in enumerate(blocks):
            try:
                pos = self._position(block.get("pos", {}), size)
                key = (pos["x"], pos["y"], pos["z"])
                if key in seen:
                    issues.append({"code": "DUPLICATE_POSITION", "index": index, "position": pos})
                seen.add(key)
                if block.get("block") not in palette:
                    issues.append({"code": "BLOCK_NOT_IN_PALETTE", "index": index, "block": block.get("block")})
            except Exception as exc:
                issues.append({"code": "BLOCK_POSITION_INVALID", "index": index, "message": str(exc)})
        rooms = props.get("rooms", [])
        if not isinstance(rooms, list):
            issues.append({"code": "ROOMS_INVALID", "message": "rooms must be an array"})
            rooms = []
        room_ids = []
        for index, room in enumerate(rooms):
            if not isinstance(room, dict) or not isinstance(room.get("id"), str):
                issues.append({"code": "ROOM_INVALID", "index": index})
                continue
            room_ids.append(room["id"])
            bounds = room.get("bounds")
            try:
                if not isinstance(bounds, dict):
                    raise ValueError("bounds must be an object")
                min_pos = self._position(bounds.get("min"), size)
                max_pos = self._position(bounds.get("max"), size)
                if any(min_pos[axis] > max_pos[axis] for axis in ("x", "y", "z")):
                    raise ValueError("minimum bounds exceed maximum bounds")
            except (TypeError, ValueError) as exc:
                issues.append({"code": "ROOM_BOUNDS_INVALID", "index": index, "message": str(exc)})
        if len(room_ids) != len(set(room_ids)):
            issues.append({"code": "DUPLICATE_ROOM_ID", "message": "room IDs must be unique"})
        connections = props.get("connections", [])
        if not isinstance(connections, list):
            issues.append({"code": "CONNECTIONS_INVALID", "message": "connections must be an array"})
            connections = []
        for edge in connections:
            if not isinstance(edge, dict) or edge.get("from") not in room_ids or edge.get("to") not in room_ids:
                issues.append({"code": "ROOM_CONNECTION_INVALID", "edge": edge})
        return {
            "status": "valid" if not issues else "invalid",
            "structureId": structure_id,
            "revision": asset["revision"],
            "size": size,
            "blockCount": len(blocks),
            "roomCount": len(rooms),
            "issues": issues,
            "exportBoundary": "Neutral MMS structure data only; Minecraft NBT/datapack export is a separate backend.",
        }

    def room_graph(self, structure_id: str) -> dict[str, Any]:
        asset = self._asset(structure_id)
        props = asset["properties"]
        return {"status": "ok", "structureId": structure_id, "rooms": copy.deepcopy(props.get("rooms", [])), "connections": copy.deepcopy(props.get("connections", []))}

    def export_plan(self, structure_id: str) -> dict[str, Any]:
        asset = self._asset(structure_id)
        validation = self.validate(structure_id)
        if validation["status"] != "valid":
            return {"status": "blocked", "validation": validation}
        project_path = self.assets._project_path()
        project = self.assets.workspace._read_project(project_path)
        version = project["target"]["minecraftVersion"]
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "minecraft-data-versions-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        data_version = catalog.get("versions", {}).get(version, {}).get("dataVersion")
        from .project_types import MultiProjectManager
        pack_format = MultiProjectManager(self.assets.workspace).pack_format_lookup(version)
        return {
            "status": "ready_for_native_export" if data_version and pack_format.get("status") == "available" else "unsupported_target_version",
            "format": "minecraft-java-structure-nbt",
            "asset": copy.deepcopy(asset),
            "target": {"minecraftVersion": version, "modId": project["project"]["modId"]},
            "dataVersion": data_version,
            "dataPackFormat": pack_format.get("dataPack"),
            "minecraftNbtExport": "available" if data_version else "unsupported",
            "datapackExport": "available" if pack_format.get("status") == "available" else "unsupported",
            "note": "Export writes a gzip-compressed Java structure NBT file into data/<namespace>/structure and packages it with pack.mcmeta.",
        }

    @staticmethod
    def _write_new_file(path: Path, content: bytes) -> None:
        fd, temporary = tempfile.mkstemp(prefix=".mms-structure-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            # Hard-linking a fully written temporary file is atomic and never overwrites an existing export.
            os.link(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    @staticmethod
    def _state_properties(value: Any, structure_id: str) -> dict[str, str]:
        if not isinstance(value, dict):
            raise ValueError("structure {} block state must be an object".format(structure_id))
        result = {}
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9_]+", key):
                raise ValueError("structure {} has an invalid block state property name".format(structure_id))
            if isinstance(item, bool):
                result[key] = "true" if item else "false"
            elif isinstance(item, int):
                result[key] = str(item)
            elif isinstance(item, str) and item:
                result[key] = item
            else:
                raise ValueError("structure {} block state values must be strings, integers or booleans".format(structure_id))
        return result

    def export_datapack(
        self,
        structure_id: str,
        description: str = "Generated by Minecraft Mod Studio",
        confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "structureId": structure_id, "format": "minecraft-java-structure-datapack"}
        if not isinstance(description, str) or not description.strip() or len(description) > 256:
            raise ValueError("description must contain 1-256 characters")
        asset = self._asset(structure_id)
        validation = self.validate(structure_id)
        if validation["status"] != "valid":
            return {"status": "blocked", "validation": validation}

        project_path = self.assets._project_path()
        project = self.assets.workspace._read_project(project_path)
        mod_id = project["project"]["modId"]
        minecraft_version = project["target"]["minecraftVersion"]
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "minecraft-data-versions-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        version_entry = catalog.get("versions", {}).get(minecraft_version)
        if not isinstance(version_entry, dict) or type(version_entry.get("dataVersion")) is not int:
            return {"status": "unsupported_target_version", "minecraftVersion": minecraft_version, "reason": "No exact DataVersion record is available; export is refused rather than guessing."}
        from .project_types import MultiProjectManager
        pack_lookup = MultiProjectManager(self.assets.workspace).pack_format_lookup(minecraft_version)
        if pack_lookup.get("status") != "available":
            return {"status": "unsupported_target_version", "minecraftVersion": minecraft_version, "reason": "No exact Data Pack format record is available."}

        properties = asset["properties"]
        size = self._size(properties.get("size", {}))
        base_palette = properties.get("palette", [])
        if not isinstance(base_palette, list) or not base_palette:
            raise ValueError("structure palette must contain at least one block registry ID")
        palette_entries: list[dict[str, Any]] = []
        palette_indexes: dict[tuple[str, tuple[tuple[str, str], ...]], int] = {}

        def add_palette(block_id: str, state: dict[str, str]) -> int:
            if not isinstance(block_id, str) or not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", block_id):
                raise ValueError("structure block IDs must be namespaced Minecraft identifiers")
            key = (block_id, tuple(sorted(state.items())))
            if key not in palette_indexes:
                palette_indexes[key] = len(palette_entries)
                entry = {"Name": block_id}
                if state:
                    entry["Properties"] = dict(state)
                palette_entries.append(entry)
            return palette_indexes[key]

        for block_id in base_palette:
            add_palette(block_id, {})
        block_entries = []
        for block in sorted(properties.get("blocks", []), key=lambda item: (item["pos"]["y"], item["pos"]["z"], item["pos"]["x"])):
            state = self._state_properties(block.get("state", {}), structure_id)
            index = add_palette(block["block"], state)
            position = block["pos"]
            block_entries.append({
                "state": index,
                "pos": [position["x"], position["y"], position["z"]],
            })

        data_version = version_entry["dataVersion"]
        nbt_bytes = encode_structure_nbt(
            data_version,
            [size["x"], size["y"], size["z"]],
            palette_entries,
            block_entries,
        )
        structure_path = re.sub(r"[^a-z0-9_.-]+", "-", structure_id.lower()).strip("-.")
        if not structure_path or len(structure_path) > 96:
            raise ValueError("structure_id cannot be converted to a safe Minecraft resource path")
        datapack_structure_path = "data/{}/structure/{}.nbt".format(mod_id, structure_path)
        pack_meta = {"pack": {**pack_lookup["dataPack"], "description": description.strip()}}
        pack_buffer = io.BytesIO()
        with zipfile.ZipFile(pack_buffer, "w") as archive:
            meta_info = zipfile.ZipInfo("pack.mcmeta", (1980, 1, 1, 0, 0, 0))
            meta_info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(meta_info, json.dumps(pack_meta, ensure_ascii=False, indent=2) + "\n")
            nbt_info = zipfile.ZipInfo(datapack_structure_path, (1980, 1, 1, 0, 0, 0))
            nbt_info.compress_type = zipfile.ZIP_STORED
            archive.writestr(nbt_info, nbt_bytes)
        zip_bytes = pack_buffer.getvalue()

        project_dir = project_path.parent.resolve()
        exports = project_dir / "exports"
        if exports.is_symlink():
            raise ValueError("project exports directory must not be a symbolic link")
        exports.mkdir(parents=True, exist_ok=True)
        exports = exports.resolve()
        if not exports.is_relative_to(project_dir):
            raise ValueError("project exports directory escapes the active project")
        structure_dir = exports / "structures"
        if structure_dir.is_symlink():
            raise ValueError("structure export directory must not be a symbolic link")
        structure_dir.mkdir(parents=True, exist_ok=True)
        structure_dir = structure_dir.resolve()
        if not structure_dir.is_relative_to(exports):
            raise ValueError("structure export directory escapes project exports")

        nbt_path = structure_dir / (structure_path + ".nbt")
        zip_path = exports / (structure_path + "-structure-datapack.zip")
        if nbt_path.exists() or zip_path.exists():
            raise FileExistsError("structure export already exists; refusing to overwrite")
        try:
            self._write_new_file(nbt_path, nbt_bytes)
            self._write_new_file(zip_path, zip_bytes)
        except Exception:
            nbt_path.unlink(missing_ok=True)
            zip_path.unlink(missing_ok=True)
            raise

        return {
            "status": "exported",
            "structureId": structure_id,
            "minecraftVersion": minecraft_version,
            "dataVersion": data_version,
            "dataPackFormat": pack_lookup["dataPack"],
            "structureFile": self.assets.workspace.relative_path(nbt_path),
            "outputPath": self.assets.workspace.relative_path(zip_path),
            "structureFileSha256": hashlib.sha256(nbt_bytes).hexdigest(),
            "archiveSha256": hashlib.sha256(zip_bytes).hexdigest(),
            "blockCount": len(block_entries),
            "paletteCount": len(palette_entries),
            "datapackEntry": datapack_structure_path,
            "format": "minecraft-java-structure-nbt-datapack",
            "runtimeVerification": "not_run",
        }
