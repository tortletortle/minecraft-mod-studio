from __future__ import annotations

import copy
from typing import Any

from .domain_assets import DomainAssetStore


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
        return {
            "status": "ready_for_adapter",
            "format": "mms-structure-v1",
            "asset": copy.deepcopy(asset),
            "target": "minecraft-java-fabric",
            "minecraftNbtExport": "not_implemented",
            "datapackExport": "not_implemented",
            "note": "This is a validated neutral structure export plan, not a Minecraft structure NBT file.",
        }
