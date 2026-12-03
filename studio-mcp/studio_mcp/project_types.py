from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .domain_assets import DOMAIN_KINDS, RELATION_TYPES, IDENTIFIER, _slug, _utc, _canonical


PROJECT_TYPES: dict[str, dict[str, Any]] = {
    "resource_pack": {
        "displayName": "Resource Pack",
        "description": "Textures, models, sounds, language, fonts, shaders, atlases and client-side assets.",
        "preferredDomains": ["textures", "models", "sounds", "particles", "languages", "fonts", "shaders", "atlases", "item_models", "block_states", "sound_definitions", "tags", "functions", "resource_packs"],
        "exportTargets": ["minecraft_resource_pack_zip"],
    },
    "adventure": {
        "displayName": "Adventure Project",
        "description": "Quests, NPCs, dialogue, locations, objectives, triggers, rewards and progression.",
        "preferredDomains": ["quests", "objectives", "npcs", "dialogues", "locations", "journal_entries", "triggers", "conditions", "rewards", "narrative_variables", "structures", "guis", "sounds", "particles", "functions", "datapacks"],
        "exportTargets": ["minecraft_datapack_zip", "minecraft_resource_pack_zip"],
    },
    "modpack": {
        "displayName": "Modpack Project",
        "description": "Loader and game-version profile, mod entries, dependencies, overrides, configs and bundled packs.",
        "preferredDomains": ["modpack_entries", "configs", "resource_packs", "datapacks", "functions"],
        "exportTargets": ["modrinth_modpack", "curseforge_modpack"],
    },
}


ASSET_FILE_RULES: dict[str, dict[str, Any]] = {
    "textures": {"folder": "textures", "extensions": {".png"}},
    "models": {"folder": "models", "extensions": {".json"}},
    "sounds": {"folder": "sounds", "extensions": {".ogg"}},
    "particles": {"folder": "particles", "extensions": {".json"}},
    "languages": {"folder": "lang", "extensions": {".json"}},
    "fonts": {"folder": "font", "extensions": {".json"}},
    "shaders": {"folder": "shaders", "extensions": {".fsh", ".vsh", ".glsl"}},
    "atlases": {"folder": "atlases", "extensions": {".json"}},
    "item_models": {"folder": "items", "extensions": {".json"}},
    "block_states": {"folder": "blockstates", "extensions": {".json"}},
    "sound_definitions": {"filename": "sounds.json", "extensions": {".json"}, "root_file": True},
}

DATAPACK_FILE_RULES: dict[str, dict[str, Any]] = {
    "recipes": {"folder": "recipe", "extensions": {".json"}},
    "loot_tables": {"folder": "loot_table", "extensions": {".json"}},
    "advancements": {"folder": "advancement", "extensions": {".json"}},
    "functions": {"folder": "function", "extensions": {".mcfunction"}},
    "worldgen": {"folder": "worldgen", "extensions": {".json"}},
    "structures": {"folder": "structure", "extensions": {".nbt"}},
    "tags": {"folder": "tags", "extensions": {".json"}, "nested": True},
}


MODPACK_OVERRIDE_KINDS = {"configs", "resource_packs", "datapacks", "functions"}
MODRINTH_DOWNLOAD_HOSTS = {"cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com"}
MODRINTH_ENV_VALUES = {"required", "optional", "unsupported"}

PROJECT_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
MAX_PROJECT_BYTES = 32 * 1024 * 1024
MAX_ASSETS = 10000
MAX_RELATIONS = 50000



def _safe_instance_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        raise ValueError("modpack file path must be a safe relative POSIX path")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts) or re.match(r"^[A-Za-z]:", value):
        raise ValueError("modpack file path must not contain traversal or drive prefixes")
    return "/".join(parts)


def _validate_modrinth_downloads(downloads: Any) -> list[str]:
    if not isinstance(downloads, list) or not downloads:
        raise ValueError("Modrinth entries require at least one HTTPS download URL")
    normalized = []
    for url in downloads:
        if not isinstance(url, str) or len(url) > 2048:
            raise ValueError("download URLs must be strings up to 2048 characters")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in MODRINTH_DOWNLOAD_HOSTS or parsed.username or parsed.password:
            raise ValueError("Modrinth downloads must use HTTPS on an allowed host")
        normalized.append(url)
    return normalized



def _zip_write_bytes(archive: zipfile.ZipFile, archive_name: str, content: bytes) -> None:
    info = zipfile.ZipInfo(archive_name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def _zip_write_file(archive: zipfile.ZipFile, source: Path, archive_name: str) -> None:
    _zip_write_bytes(archive, archive_name, source.read_bytes())


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_json_value(value: Any, path: str = "$", depth: int = 0) -> None:
    if depth > 24:
        raise ValueError("asset properties exceed maximum nesting depth 24 at " + path)
    if value is None or isinstance(value, (str, bool, int)):
        if isinstance(value, str) and len(value) > 16384:
            raise ValueError("asset string exceeds 16384 characters at " + path)
        return
    if isinstance(value, float):
        import math
        if not math.isfinite(value):
            raise ValueError("asset numbers must be finite at " + path)
        return
    if isinstance(value, list):
        if len(value) > 10000:
            raise ValueError("asset array exceeds 10000 entries at " + path)
        for index, item in enumerate(value):
            _validate_json_value(item, "{}[{}]".format(path, index), depth + 1)
        return
    if isinstance(value, dict):
        if len(value) > 512:
            raise ValueError("asset object exceeds 512 keys at " + path)
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 128:
                raise ValueError("asset object keys must be non-empty strings up to 128 characters at " + path)
            _validate_json_value(item, path + "." + key, depth + 1)
        return
    raise ValueError("asset properties must contain JSON-compatible values at " + path)


class MultiProjectManager:
    """Lifecycle and domain-asset manager for Resource Pack, Adventure and Modpack projects.

    V0.1 creature mods continue to use ProjectWorkspace. These project types use a
    separate, explicit manifest so they do not masquerade as V0.1 creature projects.
    """

    def __init__(self, workspace: Any):
        self.workspace = workspace
        self.root = workspace.root
        self._active_path: Path | None = None
        self._lock = threading.RLock()

    def type_catalog(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "legacyProjectType": {
                "id": "mod",
                "displayName": "Fabric Mod",
                "creationTool": "studio_project_create",
                "note": "The maintained V0.1 creature project lifecycle remains the active mod-generation backend.",
            },
            "projectTypes": copy.deepcopy(PROJECT_TYPES),
            "schemaVersion": "1.0.0",
            "storage": "projects/<projectId>/studio.project.json",
        }

    def _project_dir(self) -> Path:
        path = self.root / "projects"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _manifest_path(self, project_id: str) -> Path:
        if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
            raise ValueError("project_id must match " + PROJECT_ID.pattern)
        return self._project_dir() / project_id / "studio.project.json"

    def _atomic_write(self, path: Path, raw: bytes) -> None:
        if len(raw) > MAX_PROJECT_BYTES:
            raise ValueError("project manifest exceeds the 32 MiB limit")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-project-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _validate_manifest(self, data: dict[str, Any], path: Path | None = None) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        if not isinstance(data, dict) or data.get("schemaVersion") != "1.0.0":
            return [{"severity": "error", "code": "PROJECT_SCHEMA_UNSUPPORTED", "message": "schemaVersion must be 1.0.0"}]
        if data.get("projectType") not in PROJECT_TYPES:
            issues.append({"severity": "error", "code": "PROJECT_TYPE_UNSUPPORTED", "message": "projectType must be resource_pack, adventure or modpack"})
        if not isinstance(data.get("projectId"), str) or not PROJECT_ID.fullmatch(data.get("projectId", "")):
            issues.append({"severity": "error", "code": "PROJECT_ID_INVALID", "message": "projectId is invalid"})
        if not isinstance(data.get("name"), str) or not data["name"].strip():
            issues.append({"severity": "error", "code": "PROJECT_NAME_INVALID", "message": "project name is required"})
        target = data.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("minecraftVersion"), str) or not target.get("minecraftVersion"):
            issues.append({"severity": "error", "code": "PROJECT_TARGET_INVALID", "message": "target.minecraftVersion is required"})
        if isinstance(target, dict) and target.get("loader", "vanilla") not in {"vanilla", "fabric", "forge", "neoforge", "quilt"}:
            issues.append({"severity": "error", "code": "PROJECT_LOADER_INVALID", "message": "target.loader is unsupported"})
        if isinstance(target, dict) and data.get("projectType") == "modpack" and target.get("loader", "vanilla") != "vanilla":
            if not isinstance(target.get("loaderVersion"), str) or not re.fullmatch(r"[0-9A-Za-z.+_-]{1,48}", target["loaderVersion"]):
                issues.append({"severity": "error", "code": "LOADER_VERSION_REQUIRED", "message": "Modpack projects require a valid target.loaderVersion when a mod loader is selected"})
        assets = data.get("assets")
        relations = data.get("relations")
        if not isinstance(assets, dict) or not isinstance(relations, list):
            issues.append({"severity": "error", "code": "PROJECT_ASSETS_INVALID", "message": "assets object and relations array are required"})
            return issues
        ids: set[str] = set()
        count = 0
        for kind, rows in assets.items():
            if kind not in DOMAIN_KINDS:
                issues.append({"severity": "error", "code": "DOMAIN_KIND_UNKNOWN", "kind": kind})
                continue
            if not isinstance(rows, list):
                issues.append({"severity": "error", "code": "DOMAIN_COLLECTION_INVALID", "kind": kind})
                continue
            for index, obj in enumerate(rows):
                count += 1
                if not isinstance(obj, dict):
                    issues.append({"severity": "error", "code": "ASSET_INVALID", "kind": kind, "index": index})
                    continue
                object_id = obj.get("id")
                if not isinstance(object_id, str) or not IDENTIFIER.fullmatch(object_id):
                    issues.append({"severity": "error", "code": "ASSET_ID_INVALID", "kind": kind, "index": index})
                elif object_id in ids:
                    issues.append({"severity": "error", "code": "ASSET_ID_DUPLICATE", "objectId": object_id})
                else:
                    ids.add(object_id)
                if obj.get("kind") != kind or not isinstance(obj.get("name"), str) or not isinstance(obj.get("properties"), dict):
                    issues.append({"severity": "error", "code": "ASSET_SHAPE_INVALID", "kind": kind, "index": index})
                try:
                    _validate_json_value(obj.get("properties", {}), "$.assets.{}[{}]".format(kind, index))
                except ValueError as exc:
                    issues.append({"severity": "error", "code": "ASSET_PROPERTIES_INVALID", "kind": kind, "index": index, "message": str(exc)})
        if count > MAX_ASSETS:
            issues.append({"severity": "error", "code": "ASSET_LIMIT_EXCEEDED", "count": count, "limit": MAX_ASSETS})
        if len(relations) > MAX_RELATIONS:
            issues.append({"severity": "error", "code": "RELATION_LIMIT_EXCEEDED", "count": len(relations), "limit": MAX_RELATIONS})
        for index, relation in enumerate(relations):
            if not isinstance(relation, dict):
                issues.append({"severity": "error", "code": "RELATION_INVALID", "index": index})
                continue
            if relation.get("type") not in RELATION_TYPES:
                issues.append({"severity": "error", "code": "RELATION_TYPE_UNKNOWN", "index": index, "type": relation.get("type")})
            if relation.get("from") not in ids or relation.get("to") not in ids:
                issues.append({"severity": "error", "code": "RELATION_ENDPOINT_MISSING", "index": index, "from": relation.get("from"), "to": relation.get("to")})
        return issues

    def _load_path(self, path: Path) -> dict[str, Any]:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError("project manifest must remain inside the configured workspace")
        if not resolved.is_file():
            raise FileNotFoundError("project manifest does not exist")
        raw = resolved.read_bytes()
        if len(raw) > MAX_PROJECT_BYTES:
            raise ValueError("project manifest exceeds the 32 MiB limit")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("project manifest is not valid UTF-8 JSON") from exc
        issues = self._validate_manifest(data, resolved)
        errors = [issue for issue in issues if issue["severity"] == "error"]
        if errors:
            raise ValueError("project manifest validation failed: " + json.dumps(errors[:8], ensure_ascii=False))
        return data

    def _load_active(self) -> tuple[Path, dict[str, Any]]:
        if self._active_path is None:
            raise ValueError("no Resource Pack, Adventure or Modpack project is open")
        path = self._active_path
        return path, self._load_path(path)

    def _save(self, path: Path, data: dict[str, Any]) -> None:
        data["revision"] = int(data.get("revision", 0)) + 1
        data["updatedAt"] = _utc()
        issues = self._validate_manifest(data, path)
        errors = [issue for issue in issues if issue["severity"] == "error"]
        if errors:
            raise ValueError("project update failed validation: " + json.dumps(errors[:8], ensure_ascii=False))
        self._atomic_write(path, _canonical(data))

    def create(
        self,
        project_type: str,
        project_id: str,
        name: str,
        minecraft_version: str,
        loader: str = "vanilla",
        loader_version: str = "",
        description: str = "",
        project_dir: str = "",
        confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "projectType": project_type, "projectId": project_id, "name": name}
        if project_type not in PROJECT_TYPES:
            raise ValueError("project_type must be one of: " + ", ".join(PROJECT_TYPES))
        if not PROJECT_ID.fullmatch(project_id):
            raise ValueError("project_id must match " + PROJECT_ID.pattern)
        if not isinstance(name, str) or not name.strip() or len(name) > 160:
            raise ValueError("name must contain 1-160 characters")
        if not isinstance(minecraft_version, str) or not re.fullmatch(r"[0-9A-Za-z.+_-]{1,48}", minecraft_version):
            raise ValueError("minecraft_version is invalid")
        if loader not in {"vanilla", "fabric", "forge", "neoforge", "quilt"}:
            raise ValueError("loader is unsupported")
        if project_type == "resource_pack" and loader != "vanilla":
            raise ValueError("resource_pack projects use loader=vanilla")
        if project_type == "adventure" and loader != "vanilla":
            raise ValueError("adventure projects currently target vanilla datapack/resource-pack formats")
        if project_type == "modpack" and loader != "vanilla" and not re.fullmatch(r"[0-9A-Za-z.+_-]{1,48}", loader_version):
            raise ValueError("modpack projects using a loader require a valid loader_version")
        if loader == "vanilla" and loader_version:
            raise ValueError("loader_version must be empty when loader=vanilla")
        existing_ids = {item["projectId"] for item in self.list_projects(limit=1000)["projects"]}
        if project_id in existing_ids:
            raise ValueError("project_id already exists in the workspace: " + project_id)
        relative = project_dir.strip() or "projects/" + project_id
        projects_root = self._project_dir().resolve()
        directory = self.workspace.resolve_path(relative)
        if not directory.resolve().is_relative_to(projects_root):
            raise ValueError("multi-domain projects must remain inside the workspace projects/ directory")
        if directory.exists():
            raise FileExistsError("project directory already exists; choose another project_id or project_dir")
        manifest_path = directory / "studio.project.json"
        now = _utc()
        data = {
            "schemaVersion": "1.0.0",
            "projectId": project_id,
            "projectType": project_type,
            "name": name.strip(),
            "description": description.strip()[:2000],
            "target": {"minecraftVersion": minecraft_version, "loader": loader, "loaderVersion": loader_version or None},
            "revision": 1,
            "createdAt": now,
            "updatedAt": now,
            "assets": {kind: [] for kind in DOMAIN_KINDS},
            "relations": [],
            "metadata": {
                "preferredDomains": copy.deepcopy(PROJECT_TYPES[project_type]["preferredDomains"]),
                "exportTargets": copy.deepcopy(PROJECT_TYPES[project_type]["exportTargets"]),
                "backendStatus": {
                    "resource_pack": "file_import_and_zip_export_available",
                    "adventure": "vanilla_datapack_file_import_and_zip_export_available_custom_story_runtime_not_implemented",
                    "modpack": "modrinth_and_curseforge_manifest_packaging_available_with_complete_metadata",
                }[project_type],
            },
        }
        validation_issues = self._validate_manifest(data, manifest_path)
        validation_errors = [issue for issue in validation_issues if issue["severity"] == "error"]
        if validation_errors:
            raise ValueError("new project manifest is invalid: " + json.dumps(validation_errors, ensure_ascii=False))
        directory.mkdir(parents=True, exist_ok=False)
        try:
            self._atomic_write(manifest_path, _canonical(data))
            for child in ("assets", "exports", "snapshots"):
                (directory / child).mkdir(exist_ok=True)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        self._active_path = manifest_path
        return self.info()

    def list_projects(self, limit: int = 100) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer from 1 to 1000")
        base = self._project_dir()
        projects = []
        for path in base.rglob("studio.project.json"):
            if path.is_symlink():
                continue
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(self.root):
                    continue
                data = self._load_path(resolved)
                projects.append({
                    "projectId": data["projectId"],
                    "projectType": data["projectType"],
                    "name": data["name"],
                    "target": data["target"],
                    "revision": data["revision"],
                    "path": self.workspace.relative_path(resolved),
                    "updatedAt": data["updatedAt"],
                })
            except (OSError, ValueError):
                continue
        projects.sort(key=lambda item: item["updatedAt"], reverse=True)
        return {"status": "ok", "count": len(projects[:limit]), "total": len(projects), "projects": projects[:limit]}

    def open(self, project_id_or_path: str) -> dict[str, Any]:
        if not isinstance(project_id_or_path, str) or not project_id_or_path.strip():
            raise ValueError("project_id_or_path is required")
        value = project_id_or_path.strip()
        if value.endswith(".json") or "/" in value or "\\" in value:
            path = self.workspace.resolve_path(value, must_exist=True)
        else:
            path = self._manifest_path(value)
        if path.name != "studio.project.json":
            raise ValueError("path must identify a studio.project.json manifest")
        self._load_path(path)
        self._active_path = path
        return self.info()

    def close(self) -> dict[str, Any]:
        previous = self.workspace.relative_path(self._active_path) if self._active_path else None
        self._active_path = None
        return {"status": "closed", "previousProject": previous}

    def info(self) -> dict[str, Any]:
        path, data = self._load_active()
        raw = path.read_bytes()
        counts = {kind: len(rows) for kind, rows in data["assets"].items() if rows}
        return {
            "status": "open",
            "projectPath": self.workspace.relative_path(path),
            "projectSha256": _sha256(raw),
            "projectId": data["projectId"],
            "projectType": data["projectType"],
            "name": data["name"],
            "description": data["description"],
            "target": data["target"],
            "revision": data["revision"],
            "assetCounts": counts,
            "relationCount": len(data["relations"]),
            "metadata": data["metadata"],
        }

    def validate(self) -> dict[str, Any]:
        path, data = self._load_active()
        issues = self._validate_manifest(data, path)
        return {
            "status": "valid" if not any(i["severity"] == "error" for i in issues) else "invalid",
            "projectId": data["projectId"],
            "projectType": data["projectType"],
            "revision": data["revision"],
            "assetCount": sum(len(rows) for rows in data["assets"].values()),
            "relationCount": len(data["relations"]),
            "issues": issues,
            "backendStatus": data["metadata"].get("backendStatus", "unknown"),
        }

    def snapshot(self, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required"}
        path, data = self._load_active()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = path.parent / "snapshots" / stamp
        folder.mkdir(parents=True, exist_ok=False)
        copy_path = folder / "studio.project.json"
        shutil.copyfile(path, copy_path)
        asset_file_count = 0
        project_root = path.parent.resolve()
        for root_name in ("assets", "data", "overrides", "client-overrides", "server-overrides"):
            source_root = path.parent / root_name
            if not source_root.is_dir():
                continue
            target_root = folder / root_name
            target_root.mkdir(parents=True, exist_ok=True)
            for source_file in source_root.rglob("*"):
                if source_file.is_symlink():
                    raise ValueError("project file snapshots do not follow symbolic links")
                resolved_source = source_file.resolve()
                if not resolved_source.is_relative_to(project_root):
                    raise ValueError("project file path escapes its project directory")
                relative_file = source_file.relative_to(source_root)
                target_file = target_root / relative_file
                if source_file.is_dir():
                    target_file.mkdir(parents=True, exist_ok=True)
                elif source_file.is_file():
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source_file, target_file)
                    asset_file_count += 1
        manifest = {
            "createdAt": _utc(),
            "projectId": data["projectId"],
            "source": self.workspace.relative_path(path),
            "snapshot": self.workspace.relative_path(copy_path),
            "sha256": _sha256(copy_path.read_bytes()),
            "assetFileCount": asset_file_count,
            "revision": data["revision"],
        }
        self._atomic_write(folder / "snapshot.json", _canonical(manifest))
        return {"status": "snapshotted", **manifest}


    def pack_format_lookup(self, minecraft_version: str = "") -> dict[str, Any]:
        """Resolve exact known resource/data pack format metadata without guessing."""
        version = minecraft_version.strip() if isinstance(minecraft_version, str) else ""
        if not version:
            _path, data = self._load_active()
            version = data["target"]["minecraftVersion"]
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "minecraft-pack-formats-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        entry = catalog.get("versions", {}).get(version)
        if not isinstance(entry, dict):
            return {
                "status": "unknown_version",
                "minecraftVersion": version,
                "message": "No exact format record is available. Read resource_pack_version/resource_pack_version_minor and data_pack_version/data_pack_version_minor from the target client version.json.",
                "source": "target Minecraft client version.json",
            }
        return {
            "status": "available",
            "minecraftVersion": version,
            "resourcePack": copy.deepcopy(entry["resourcePack"]),
            "dataPack": copy.deepcopy(entry["dataPack"]),
            "metadataMode": "modern_min_max",
            "source": catalog.get("sources", []),
        }

    def export_plan(self) -> dict[str, Any]:
        path, data = self._load_active()
        validation = self.validate()
        if validation["status"] != "valid":
            return {"status": "blocked", "validation": validation}
        project_type = data["projectType"]
        return {
            "status": "ready_for_export_adapter",
            "projectId": data["projectId"],
            "projectType": project_type,
            "target": data["target"],
            "assetCounts": {kind: len(rows) for kind, rows in data["assets"].items() if rows},
            "targets": copy.deepcopy(PROJECT_TYPES[project_type]["exportTargets"]),
            "outputRoot": self.workspace.relative_path(path.parent / "exports"),
            "exportAdapters": {
                target: ("available" if project_type == "resource_pack" else "not_implemented")
                for target in PROJECT_TYPES[project_type]["exportTargets"]
            },
            "resourcePackAssetFiles": sum(
                1 for rows in data["assets"].values() for asset in rows
                if isinstance(asset.get("properties"), dict) and isinstance(asset["properties"].get("file"), str)
            ) if project_type == "resource_pack" else None,
            "note": "Resource Pack ZIP export is implemented when pack_format is supplied. Adventure Data Pack and Modpack launcher exporters remain unimplemented.",

        }

    def list_assets(self, kind: str = "", query: str = "", limit: int = 200) -> dict[str, Any]:
        _, data = self._load_active()
        if kind and kind not in DOMAIN_KINDS:
            raise ValueError("unsupported domain kind: " + kind)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer from 1 to 1000")
        needle = query.casefold().strip()
        rows = []
        for current_kind, assets in data["assets"].items():
            if kind and current_kind != kind:
                continue
            for asset in assets:
                searchable = (asset["id"] + " " + asset["name"] + " " + json.dumps(asset["properties"], ensure_ascii=False, sort_keys=True)).casefold()
                if needle and needle not in searchable:
                    continue
                rows.append({"id": asset["id"], "kind": current_kind, "name": asset["name"], "revision": asset["revision"], "source": asset["source"]})
        return {"status": "ok", "total": len(rows), "assets": rows[:limit]}

    def get_asset(self, object_id: str) -> dict[str, Any]:
        _, data = self._load_active()
        for rows in data["assets"].values():
            for asset in rows:
                if asset["id"] == object_id:
                    return {"status": "ok", "asset": copy.deepcopy(asset), "projectRevision": data["revision"]}
        return {"status": "not_found", "objectId": object_id}

    def create_asset(self, kind: str, object_id: str, name: str, properties: dict[str, Any], confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "kind": kind, "objectId": object_id}
        if kind not in DOMAIN_KINDS:
            raise ValueError("unsupported domain kind: " + kind)
        if not IDENTIFIER.fullmatch(object_id):
            raise ValueError("object_id must match " + IDENTIFIER.pattern)
        if not isinstance(name, str) or not name.strip() or len(name) > 160:
            raise ValueError("name must contain 1-160 characters")
        if not isinstance(properties, dict):
            raise ValueError("properties must be an object")
        _validate_json_value(properties)
        with self._lock:
            path, data = self._load_active()
            if sum(len(rows) for rows in data["assets"].values()) >= MAX_ASSETS:
                raise ValueError("project asset limit of 10000 reached")
            if any(obj["id"] == object_id for rows in data["assets"].values() for obj in rows):
                raise ValueError("object id already exists: " + object_id)
            now = _utc()
            asset = {"id": object_id, "kind": kind, "name": name.strip(), "properties": copy.deepcopy(properties), "revision": 1, "source": {"type": "user", "id": None}, "createdAt": now, "updatedAt": now}
            data["assets"][kind].append(asset)
            self._save(path, data)
            return {"status": "created", "projectRevision": data["revision"], "asset": asset}

    def update_asset(self, object_id: str, expected_revision: int, name: str = "", properties: dict[str, Any] | None = None, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "objectId": object_id}
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected_revision must be a positive integer")
        if name and (not name.strip() or len(name) > 160):
            raise ValueError("name must contain 1-160 characters")
        if properties is not None:
            if not isinstance(properties, dict):
                raise ValueError("properties must be an object")
            _validate_json_value(properties)
        with self._lock:
            path, data = self._load_active()
            for rows in data["assets"].values():
                for asset in rows:
                    if asset["id"] != object_id:
                        continue
                    if asset["revision"] != expected_revision:
                        return {"status": "conflict", "expectedRevision": expected_revision, "actualRevision": asset["revision"]}
                    if name:
                        asset["name"] = name.strip()
                    if properties is not None:
                        asset["properties"] = copy.deepcopy(properties)
                    asset["revision"] += 1
                    asset["updatedAt"] = _utc()
                    self._save(path, data)
                    return {"status": "updated", "projectRevision": data["revision"], "asset": copy.deepcopy(asset)}
            return {"status": "not_found", "objectId": object_id}

    def delete_asset(self, object_id: str, expected_revision: int, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "objectId": object_id}
        with self._lock:
            path, data = self._load_active()
            references = [r for r in data["relations"] if r["from"] == object_id or r["to"] == object_id]
            if references:
                return {"status": "blocked", "reason": "object_is_referenced", "relations": references}
            for rows in data["assets"].values():
                for index, asset in enumerate(rows):
                    if asset["id"] == object_id:
                        if asset["revision"] != expected_revision:
                            return {"status": "conflict", "expectedRevision": expected_revision, "actualRevision": asset["revision"]}
                        del rows[index]
                        self._save(path, data)
                        return {"status": "deleted", "objectId": object_id, "projectRevision": data["revision"]}
            return {"status": "not_found", "objectId": object_id}

    def add_relation(self, relation_type: str, source_id: str, target_id: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "type": relation_type, "from": source_id, "to": target_id}
        if relation_type not in RELATION_TYPES:
            raise ValueError("unsupported relation type: " + relation_type)
        if source_id == target_id:
            raise ValueError("self-relations are not allowed")
        with self._lock:
            path, data = self._load_active()
            ids = {obj["id"] for rows in data["assets"].values() for obj in rows}
            if source_id not in ids or target_id not in ids:
                return {"status": "blocked", "reason": "relation_endpoint_missing"}
            relation = {"type": relation_type, "from": source_id, "to": target_id}
            if relation in data["relations"]:
                return {"status": "unchanged", "relation": relation}
            if len(data["relations"]) >= MAX_RELATIONS:
                raise ValueError("project relation limit of 50000 reached")
            data["relations"].append(relation)
            self._save(path, data)
            return {"status": "created", "relation": relation, "projectRevision": data["revision"]}

    def list_relations(self, object_id: str = "") -> dict[str, Any]:
        _, data = self._load_active()
        rows = [r for r in data["relations"] if not object_id or object_id in (r["from"], r["to"])]
        return {"status": "ok", "total": len(rows), "relations": copy.deepcopy(rows)}

    def dependency_graph(self) -> dict[str, Any]:
        _, data = self._load_active()
        nodes = [{"id": obj["id"], "kind": obj["kind"], "name": obj["name"]} for rows in data["assets"].values() for obj in rows]
        edges = [{"from": r["from"], "to": r["to"], "type": r["type"]} for r in data["relations"] if r["type"] in {"depends_on", "references", "implements", "uses_model", "uses_texture", "uses_animation", "uses_sound", "uses_behavior", "uses_mechanic"}]
        adjacency: dict[str, list[str]] = {node["id"]: [] for node in nodes}
        for edge in edges:
            adjacency[edge["from"]].append(edge["to"])
        visited: set[str] = set()
        active: set[str] = set()
        cycles: list[list[str]] = []
        stack: list[str] = []
        def visit(node: str) -> None:
            if node in active:
                if node in stack:
                    cycles.append(stack[stack.index(node):] + [node])
                return
            if node in visited:
                return
            visited.add(node)
            active.add(node)
            stack.append(node)
            for target in adjacency.get(node, []):
                visit(target)
            stack.pop()
            active.remove(node)
        for node in adjacency:
            visit(node)
        return {"status": "ok", "nodes": nodes, "edges": edges, "cycleCount": len(cycles), "cycles": cycles[:100]}



    def import_asset_file(
        self,
        asset_kind: str,
        object_id: str,
        name: str,
        source_path: str,
        destination_relative_path: str,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Copy a workspace file into a Resource Pack or Adventure data tree and register its asset record."""
        if confirm is not True:
            return {"status": "approval_required", "kind": asset_kind, "objectId": object_id}
        if not IDENTIFIER.fullmatch(object_id):
            raise ValueError("object_id must match " + IDENTIFIER.pattern)
        if not isinstance(name, str) or not name.strip() or len(name) > 160:
            raise ValueError("name must contain 1-160 characters")
        path, data = self._load_active()
        project_type = data["projectType"]
        if project_type == "resource_pack":
            file_rules = ASSET_FILE_RULES
            expected_root = "assets"
        elif project_type == "adventure":
            file_rules = DATAPACK_FILE_RULES
            expected_root = "data"
        elif project_type == "modpack":
            if asset_kind not in MODPACK_OVERRIDE_KINDS:
                raise ValueError("modpack override asset_kind must be one of: " + ", ".join(sorted(MODPACK_OVERRIDE_KINDS)))
            file_rules = {asset_kind: {"extensions": None}}
            expected_root = ""
        else:
            raise ValueError("unsupported project type for file import")
        if asset_kind not in file_rules:
            raise ValueError("asset_kind is not supported for {} projects".format(project_type))
        source_input = Path(source_path).expanduser()
        source_candidate = source_input if source_input.is_absolute() else self.workspace.root / source_input
        source = self.workspace.resolve_path(source_path, must_exist=True)
        if source_input.is_symlink() or source_candidate.is_symlink() or not source.is_file():
            raise ValueError("source_path must be a regular, non-symlink file")
        source_size = source.stat().st_size
        if source_size < 1 or source_size > 64 * 1024 * 1024:
            raise ValueError("source file must be between 1 byte and 64 MiB")
        relative = destination_relative_path.replace("\\", "/")
        parts = Path(relative).parts
        if Path(relative).is_absolute() or not parts or any(part in {"", ".", ".."} for part in parts):
            raise ValueError("destination_relative_path must be a safe relative path")
        if project_type == "modpack":
            if len(parts) < 2 or parts[0] not in {"overrides", "client-overrides", "server-overrides"}:
                raise ValueError("modpack files must be placed under overrides/, client-overrides/ or server-overrides/")
            namespace = ""
            suffix = Path(parts[-1]).suffix.casefold()
            if asset_kind == "functions" and suffix != ".mcfunction":
                raise ValueError("functions override files must use .mcfunction")
            if asset_kind in {"resource_packs", "datapacks"} and suffix not in {".zip", ".mrpack"}:
                raise ValueError("{} override files must use .zip or .mrpack".format(asset_kind))
            if suffix == ".jar" or "/mods/" in "/" + relative:
                raise ValueError("mod JARs must be represented as provider entries, not bundled through the override importer")
        else:
            rule = file_rules[asset_kind]
            minimum_parts = 3 if rule.get("root_file") else 5 if rule.get("nested") else 4
            if len(parts) < minimum_parts or parts[0] != expected_root:
                raise ValueError("{} files must use {}/<namespace>/<folder>/<file>".format(project_type, expected_root))
            namespace = parts[1]
            if not re.fullmatch(r"[a-z0-9_.-]{1,64}", namespace):
                raise ValueError("asset namespace is invalid")
            if rule.get("root_file"):
                if len(parts) != 3 or parts[2] != rule["filename"]:
                    raise ValueError("asset kind {} must be placed at {}/<namespace>/{}".format(asset_kind, expected_root, rule["filename"]))
            elif parts[2] != rule["folder"]:
                raise ValueError("asset kind {} must be placed under {}/<namespace>/{}".format(asset_kind, expected_root, rule["folder"]))
            suffix = Path(parts[-1]).suffix.casefold()
            if suffix not in rule["extensions"]:
                raise ValueError("file extension {} is not allowed for {}".format(suffix, asset_kind))
        destination_candidate = path.parent / relative
        if destination_candidate.is_symlink():
            raise ValueError("destination must not be a symbolic link")
        destination = destination_candidate.resolve()
        if not destination.is_relative_to(path.parent.resolve()):
            raise ValueError("destination path escapes the project directory")
        if destination.exists():
            raise FileExistsError("destination asset file already exists")
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-import-", suffix=".tmp", dir=destination.parent)
        os.close(fd)
        try:
            shutil.copyfile(source, temporary)
            digest = _sha256(Path(temporary).read_bytes())
            os.replace(temporary, destination)
            try:
                created = self.create_asset(asset_kind, object_id, name, {
                    "file": relative,
                    "namespace": namespace,
                    "extension": suffix,
                    "sizeBytes": source_size,
                    "sha256": digest,
                    "importedFrom": self.workspace.relative_path(source),
                }, confirm=True)
            except Exception:
                destination.unlink(missing_ok=True)
                raise
            return {
                "status": "imported",
                "asset": created["asset"],
                "projectRevision": created["projectRevision"],
                "file": self.workspace.relative_path(destination),
                "sizeBytes": source_size,
                "sha256": digest,
            }
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def export_resource_pack(
        self,
        description: str,
        format_mode: str = "modern",
        pack_format: int | None = None,
        min_format: list[int] | None = None,
        max_format: list[int] | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Build a resource-pack ZIP using modern min/max format ranges or legacy pack_format."""
        if confirm is not True:
            return {"status": "approval_required", "formatMode": format_mode}
        if format_mode not in {"auto", "modern", "legacy"}:
            raise ValueError("format_mode must be auto, modern or legacy")
        if not isinstance(description, str) or not description.strip() or len(description) > 256:
            raise ValueError("description must contain 1-256 characters")
        path, data = self._load_active()
        if data["projectType"] != "resource_pack":
            raise ValueError("resource pack export requires a resource_pack project")
        def normalize_format(value: list[int] | None, label: str) -> list[int]:
            if not isinstance(value, list) or len(value) not in {1, 2}:
                raise ValueError(label + " must be [major] or [major, minor]")
            if any(type(part) is not int or part < 0 or part > 10000 for part in value):
                raise ValueError(label + " components must be integers from 0 to 10000")
            return [value[0], value[1] if len(value) == 2 else 0]
        if format_mode == "auto":
            if pack_format is not None or min_format is not None or max_format is not None:
                raise ValueError("auto mode does not accept explicit format values")
            lookup = self.pack_format_lookup(data["target"]["minecraftVersion"])
            if lookup["status"] != "available":
                raise ValueError("no exact resource pack format record for {}. Use modern mode with min_format/max_format or legacy mode with pack_format.".format(data["target"]["minecraftVersion"]))
            format_metadata = lookup["resourcePack"]
        elif format_mode == "modern":
            minimum = normalize_format(min_format, "min_format")
            maximum = normalize_format(max_format, "max_format")
            if tuple(minimum) > tuple(maximum):
                raise ValueError("min_format must not be greater than max_format")
            format_metadata = {"min_format": minimum, "max_format": maximum}
        else:
            if type(pack_format) is not int or not 1 <= pack_format <= 10000:
                raise ValueError("legacy mode requires pack_format from 1 to 10000")
            if min_format is not None or max_format is not None:
                raise ValueError("legacy mode does not accept min_format/max_format")
            format_metadata = {"pack_format": pack_format}
        tracked: list[tuple[Path, str, int]] = []
        seen_paths: set[str] = set()
        total_bytes = 0
        for kind, rows in data["assets"].items():
            for asset in rows:
                properties = asset.get("properties", {})
                relative = properties.get("file") if isinstance(properties, dict) else None
                if not isinstance(relative, str):
                    continue
                normalized = relative.replace("\\", "/")
                parts = Path(normalized).parts
                min_parts = 3 if kind == "sound_definitions" else 4
                if Path(normalized).is_absolute() or len(parts) < min_parts or parts[0] != "assets" or any(part in {"", ".", ".."} for part in parts):
                    raise ValueError("tracked resource path is unsafe: " + relative)
                if kind == "sound_definitions" and (len(parts) != 3 or parts[2] != "sounds.json"):
                    raise ValueError("sound definitions must use assets/<namespace>/sounds.json")
                if normalized in seen_paths:
                    raise ValueError("duplicate resource pack path: " + normalized)
                seen_paths.add(normalized)
                file_candidate = path.parent / normalized
                if file_candidate.is_symlink():
                    raise ValueError("tracked resource file must not be a symbolic link: " + normalized)
                file_path = file_candidate.resolve()
                if not file_path.is_relative_to(path.parent.resolve()) or not file_path.is_file():
                    raise ValueError("tracked resource file is missing or escapes the project: " + normalized)
                file_size = file_path.stat().st_size
                total_bytes += file_size
                if file_size > 64 * 1024 * 1024 or total_bytes > 512 * 1024 * 1024:
                    raise ValueError("resource pack exceeds the 512 MiB total input limit")
                expected_hash = properties.get("sha256")
                if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                    raise ValueError("tracked resource file is missing a valid SHA-256: " + normalized)
                if _sha256(file_path.read_bytes()) != expected_hash:
                    raise ValueError("tracked resource file hash mismatch: " + normalized)
                tracked.append((file_path, normalized, file_size))
        exports = path.parent / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        safe_version = re.sub(r"[^A-Za-z0-9_.-]+", "_", data["target"]["minecraftVersion"])
        output = exports / "{}-{}-resource-pack.zip".format(data["projectId"], safe_version)
        if output.exists():
            raise FileExistsError("resource pack export already exists; move or rename the previous archive first")
        pack_meta = {"pack": {**format_metadata, "description": description.strip()}}
        fd, temporary = tempfile.mkstemp(prefix=".mms-resource-pack-", suffix=".zip", dir=exports)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                _zip_write_bytes(archive, "pack.mcmeta", (json.dumps(pack_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                for file_path, archive_name, _size in sorted(tracked, key=lambda item: item[1]):
                    _zip_write_file(archive, file_path, archive_name)
            os.replace(temporary, output)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        archive_bytes = output.read_bytes()
        return {
            "status": "exported",
            "projectId": data["projectId"],
            "projectRevision": data["revision"],
            "outputPath": self.workspace.relative_path(output),
            "sha256": _sha256(archive_bytes),
            "formatMode": format_mode,
            "formatMetadata": format_metadata,
            "fileCount": len(tracked) + 1,
            "assetFileCount": len(tracked),
            "inputBytes": total_bytes,
            "archiveBytes": len(archive_bytes),
            "format": "minecraft-resource-pack-zip",
            "note": "Auto mode uses an exact version registry entry when available; modern 1.21.9+/26.x uses min_format/max_format, while older versions require explicit legacy pack_format.",
        }


    def export_adventure_datapack(
        self,
        description: str,
        format_mode: str = "modern",
        pack_format: int | None = None,
        min_format: list[int] | None = None,
        max_format: list[int] | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Build a Data Pack ZIP from tracked vanilla datapack files; custom quest runtime is not compiled."""
        if confirm is not True:
            return {"status": "approval_required", "formatMode": format_mode}
        if format_mode not in {"auto", "modern", "legacy"}:
            raise ValueError("format_mode must be auto, modern or legacy")
        if not isinstance(description, str) or not description.strip() or len(description) > 256:
            raise ValueError("description must contain 1-256 characters")
        path, data = self._load_active()
        if data["projectType"] != "adventure":
            raise ValueError("Data Pack export requires an adventure project")
        def normalize_format(value: list[int] | None, label: str) -> list[int]:
            if not isinstance(value, list) or len(value) not in {1, 2}:
                raise ValueError(label + " must be [major] or [major, minor]")
            if any(type(part) is not int or part < 0 or part > 10000 for part in value):
                raise ValueError(label + " components must be integers from 0 to 10000")
            return [value[0], value[1] if len(value) == 2 else 0]
        if format_mode == "auto":
            if pack_format is not None or min_format is not None or max_format is not None:
                raise ValueError("auto mode does not accept explicit format values")
            lookup = self.pack_format_lookup(data["target"]["minecraftVersion"])
            if lookup["status"] != "available":
                raise ValueError("no exact data pack format record for {}. Use modern mode with min_format/max_format or legacy mode with pack_format.".format(data["target"]["minecraftVersion"]))
            format_metadata = lookup["dataPack"]
        elif format_mode == "modern":
            minimum = normalize_format(min_format, "min_format")
            maximum = normalize_format(max_format, "max_format")
            if tuple(minimum) > tuple(maximum):
                raise ValueError("min_format must not be greater than max_format")
            format_metadata = {"min_format": minimum, "max_format": maximum}
        else:
            if type(pack_format) is not int or not 1 <= pack_format <= 10000:
                raise ValueError("legacy mode requires pack_format from 1 to 10000")
            if min_format is not None or max_format is not None:
                raise ValueError("legacy mode does not accept min_format/max_format")
            format_metadata = {"pack_format": pack_format}
        tracked: list[tuple[Path, str, int]] = []
        seen_paths: set[str] = set()
        total_bytes = 0
        for rows in data["assets"].values():
            for asset in rows:
                properties = asset.get("properties", {})
                relative = properties.get("file") if isinstance(properties, dict) else None
                if not isinstance(relative, str):
                    continue
                normalized = relative.replace("\\", "/")
                parts = Path(normalized).parts
                if Path(normalized).is_absolute() or len(parts) < 4 or parts[0] != "data" or any(part in {"", ".", ".."} for part in parts):
                    raise ValueError("tracked datapack path is unsafe: " + relative)
                if normalized in seen_paths:
                    raise ValueError("duplicate datapack path: " + normalized)
                seen_paths.add(normalized)
                file_candidate = path.parent / normalized
                if file_candidate.is_symlink():
                    raise ValueError("tracked datapack file must not be a symbolic link: " + normalized)
                file_path = file_candidate.resolve()
                if not file_path.is_relative_to(path.parent.resolve()) or not file_path.is_file():
                    raise ValueError("tracked datapack file is missing or escapes the project: " + normalized)
                file_size = file_path.stat().st_size
                total_bytes += file_size
                if file_size > 64 * 1024 * 1024 or total_bytes > 512 * 1024 * 1024:
                    raise ValueError("datapack exceeds the 512 MiB total input limit")
                expected_hash = properties.get("sha256")
                if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                    raise ValueError("tracked datapack file is missing a valid SHA-256: " + normalized)
                if _sha256(file_path.read_bytes()) != expected_hash:
                    raise ValueError("tracked datapack file hash mismatch: " + normalized)
                tracked.append((file_path, normalized, file_size))
        exports = path.parent / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        safe_version = re.sub(r"[^A-Za-z0-9_.-]+", "_", data["target"]["minecraftVersion"])
        output = exports / "{}-{}-adventure-datapack.zip".format(data["projectId"], safe_version)
        if output.exists():
            raise FileExistsError("datapack export already exists; move or rename the previous archive first")
        pack_meta = {"pack": {**format_metadata, "description": description.strip()}}
        fd, temporary = tempfile.mkstemp(prefix=".mms-adventure-pack-", suffix=".zip", dir=exports)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                _zip_write_bytes(archive, "pack.mcmeta", (json.dumps(pack_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                for file_path, archive_name, _size in sorted(tracked, key=lambda item: item[1]):
                    _zip_write_file(archive, file_path, archive_name)
            os.replace(temporary, output)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        archive_bytes = output.read_bytes()
        return {
            "status": "exported",
            "projectId": data["projectId"],
            "projectRevision": data["revision"],
            "outputPath": self.workspace.relative_path(output),
            "sha256": _sha256(archive_bytes),
            "formatMode": format_mode,
            "formatMetadata": format_metadata,
            "fileCount": len(tracked) + 1,
            "assetFileCount": len(tracked),
            "inputBytes": total_bytes,
            "archiveBytes": len(archive_bytes),
            "format": "minecraft-adventure-datapack-zip",
            "customQuestRuntime": "not_implemented",
            "note": "This exports imported vanilla datapack resources only; it does not compile custom quest/NPC/dialogue objects into progression code.",
        }


    def add_modpack_entry(
        self,
        object_id: str,
        name: str,
        provider: str,
        path: str = "",
        sha1: str = "",
        sha512: str = "",
        downloads: list[str] | None = None,
        file_size: int = 0,
        curseforge_project_id: int | None = None,
        curseforge_file_id: int | None = None,
        required: bool = True,
        client: str = "required",
        server: str = "required",
        confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "objectId": object_id, "provider": provider}
        if provider not in {"modrinth", "curseforge", "both"}:
            raise ValueError("provider must be modrinth, curseforge or both")
        _active_path, active_data = self._load_active()
        if active_data["projectType"] != "modpack":
            raise ValueError("modpack entries can only be added to a modpack project")
        path_value = _safe_instance_path(path) if provider in {"modrinth", "both"} else ""
        if path_value.startswith(("overrides/", "client-overrides/", "server-overrides/")):
            raise ValueError("Modrinth download paths must not use override directory prefixes")
        properties: dict[str, Any] = {"providers": ["modrinth", "curseforge"] if provider == "both" else [provider]}
        if provider in {"modrinth", "both"}:
            if not re.fullmatch(r"[0-9a-fA-F]{40}", sha1):
                raise ValueError("Modrinth entries require a 40-character SHA-1")
            if not re.fullmatch(r"[0-9a-fA-F]{128}", sha512):
                raise ValueError("Modrinth entries require a 128-character SHA-512")
            if type(file_size) is not int or file_size < 1:
                raise ValueError("Modrinth entries require a positive file_size")
            if client not in MODRINTH_ENV_VALUES or server not in MODRINTH_ENV_VALUES:
                raise ValueError("client/server environment must be required, optional or unsupported")
            properties.update({
                "path": path_value,
                "hashes": {"sha1": sha1.lower(), "sha512": sha512.lower()},
                "downloads": _validate_modrinth_downloads(downloads),
                "fileSize": file_size,
                "env": {"client": client, "server": server},
            })
        if provider in {"curseforge", "both"}:
            if type(curseforge_project_id) is not int or curseforge_project_id < 1:
                raise ValueError("CurseForge entries require a positive curseforge_project_id")
            if type(curseforge_file_id) is not int or curseforge_file_id < 1:
                raise ValueError("CurseForge entries require a positive curseforge_file_id")
            if type(required) is not bool:
                raise ValueError("required must be a boolean")
            properties.update({
                "curseforgeProjectId": curseforge_project_id,
                "curseforgeFileId": curseforge_file_id,
                "required": required,
            })
        return self.create_asset("modpack_entries", object_id, name, properties, confirm=True)

    def _modpack_overrides(self, path: Path, data: dict[str, Any]) -> list[tuple[Path, str]]:
        overrides: list[tuple[Path, str]] = []
        seen: set[str] = set()
        total = 0
        for kind in MODPACK_OVERRIDE_KINDS:
            for asset in data["assets"].get(kind, []):
                properties = asset.get("properties", {})
                relative = properties.get("file") if isinstance(properties, dict) else None
                if not isinstance(relative, str):
                    continue
                normalized = _safe_instance_path(relative)
                if not normalized.startswith(("overrides/", "client-overrides/", "server-overrides/")):
                    raise ValueError("Modpack override path must start with overrides/, client-overrides/ or server-overrides/")
                if normalized in seen:
                    raise ValueError("duplicate Modpack override path: " + normalized)
                seen.add(normalized)
                candidate = path.parent / normalized
                if candidate.is_symlink():
                    raise ValueError("Modpack override file must not be a symbolic link: " + normalized)
                resolved = candidate.resolve()
                if not resolved.is_relative_to(path.parent.resolve()) or not resolved.is_file():
                    raise ValueError("Modpack override file is missing or escapes the project: " + normalized)
                size = resolved.stat().st_size
                total += size
                if size > 64 * 1024 * 1024 or total > 512 * 1024 * 1024:
                    raise ValueError("Modpack overrides exceed the 512 MiB input limit")
                expected_hash = properties.get("sha256")
                if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
                    raise ValueError("Modpack override is missing a valid SHA-256: " + normalized)
                if _sha256(resolved.read_bytes()) != expected_hash:
                    raise ValueError("Modpack override hash mismatch: " + normalized)
                overrides.append((resolved, normalized))
        return sorted(overrides, key=lambda item: item[1])

    def _modpack_dependencies(self, data: dict[str, Any]) -> dict[str, str]:
        target = data["target"]
        dependencies = {"minecraft": target["minecraftVersion"]}
        loader = target.get("loader", "vanilla")
        loader_version = target.get("loaderVersion")
        keys = {"fabric": "fabric-loader", "forge": "forge", "neoforge": "neoforge", "quilt": "quilt-loader"}
        if loader != "vanilla":
            if loader not in keys or not loader_version:
                raise ValueError("Modpack target requires a supported loader and explicit loaderVersion")
            dependencies[keys[loader]] = loader_version
        return dependencies

    def export_modrinth_modpack(self, version_id: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "provider": "modrinth"}
        if not isinstance(version_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", version_id):
            raise ValueError("version_id must be 1-64 alphanumeric, dot, underscore or hyphen characters")
        path, data = self._load_active()
        if data["projectType"] != "modpack":
            raise ValueError("Modrinth export requires a modpack project")
        files = []
        seen_paths: set[str] = set()
        for asset in data["assets"].get("modpack_entries", []):
            props = asset["properties"]
            providers = props.get("providers", [])
            if not isinstance(providers, list):
                raise ValueError("invalid provider list in Modpack entry " + asset["id"])
            if "modrinth" not in providers:
                continue
            entry_path = _safe_instance_path(props.get("path", ""))
            if entry_path.startswith(("overrides/", "client-overrides/", "server-overrides/")):
                raise ValueError("Modrinth downloaded file path must not use override directory prefixes")
            if entry_path in seen_paths:
                raise ValueError("duplicate Modrinth instance path: " + entry_path)
            seen_paths.add(entry_path)
            hashes = props.get("hashes", {})
            sha1, sha512 = hashes.get("sha1"), hashes.get("sha512")
            if not isinstance(sha1, str) or not re.fullmatch(r"[0-9a-f]{40}", sha1):
                raise ValueError("invalid SHA-1 in Modrinth entry " + asset["id"])
            if not isinstance(sha512, str) or not re.fullmatch(r"[0-9a-f]{128}", sha512):
                raise ValueError("invalid SHA-512 in Modrinth entry " + asset["id"])
            downloads = _validate_modrinth_downloads(props.get("downloads"))
            file_size = props.get("fileSize")
            if type(file_size) is not int or file_size < 1:
                raise ValueError("invalid fileSize in Modrinth entry " + asset["id"])
            env = props.get("env")
            if env is not None:
                if not isinstance(env, dict) or any(env.get(side) not in MODRINTH_ENV_VALUES for side in ("client", "server")):
                    raise ValueError("invalid client/server env in Modrinth entry " + asset["id"])
            entry = {"path": entry_path, "hashes": {"sha1": sha1, "sha512": sha512}, "downloads": downloads, "fileSize": file_size}
            if env is not None:
                entry["env"] = {"client": env["client"], "server": env["server"]}
            files.append(entry)
        if not files and not self._modpack_overrides(path, data):
            raise ValueError("Modrinth export requires at least one mod entry or override file")
        index = {
            "formatVersion": 1,
            "game": "minecraft",
            "versionId": version_id,
            "name": data["name"],
            "summary": data["description"][:256] if data["description"] else "",
            "files": sorted(files, key=lambda item: item["path"]),
            "dependencies": self._modpack_dependencies(data),
        }
        overrides = self._modpack_overrides(path, data)
        exports = path.parent / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        output = exports / "{}-{}.mrpack".format(data["projectId"], version_id)
        if output.exists():
            raise FileExistsError("Modrinth export already exists")
        fd, temporary = tempfile.mkstemp(prefix=".mms-mrpack-", suffix=".zip", dir=exports)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                _zip_write_bytes(archive, "modrinth.index.json", (json.dumps(index, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                for file_path, archive_name in overrides:
                    _zip_write_file(archive, file_path, archive_name)
            os.replace(temporary, output)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        raw = output.read_bytes()
        return {
            "status": "exported",
            "provider": "modrinth",
            "projectId": data["projectId"],
            "outputPath": self.workspace.relative_path(output),
            "sha256": _sha256(raw),
            "modEntryCount": len(files),
            "overrideFileCount": len(overrides),
            "dependencies": index["dependencies"],
            "format": "mrpack-v1",
        }

    def export_curseforge_modpack(self, version: str, author: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "provider": "curseforge"}
        if not isinstance(version, str) or not version.strip() or len(version) > 64:
            raise ValueError("version must contain 1-64 characters")
        if not isinstance(author, str) or not author.strip() or len(author) > 120:
            raise ValueError("author must contain 1-120 characters")
        path, data = self._load_active()
        if data["projectType"] != "modpack":
            raise ValueError("CurseForge export requires a modpack project")
        target = data["target"]
        loader = target.get("loader", "vanilla")
        loader_version = target.get("loaderVersion")
        if loader == "vanilla" or not loader_version:
            raise ValueError("CurseForge modpack export requires a supported mod loader and loaderVersion")
        files = []
        seen: set[tuple[int, int]] = set()
        for asset in data["assets"].get("modpack_entries", []):
            props = asset["properties"]
            providers = props.get("providers", [])
            if not isinstance(providers, list):
                raise ValueError("invalid provider list in Modpack entry " + asset["id"])
            if "curseforge" not in providers:
                continue
            project_id = props.get("curseforgeProjectId")
            file_id = props.get("curseforgeFileId")
            if type(project_id) is not int or project_id < 1 or type(file_id) is not int or file_id < 1:
                raise ValueError("invalid CurseForge project/file IDs in entry " + asset["id"])
            key = (project_id, file_id)
            if key in seen:
                raise ValueError("duplicate CurseForge project/file pair")
            seen.add(key)
            required = props.get("required", True)
            if type(required) is not bool:
                raise ValueError("invalid required flag in CurseForge entry " + asset["id"])
            files.append({"projectID": project_id, "fileID": file_id, "required": required})
        overrides = self._modpack_overrides(path, data)
        if any(not archive_name.startswith("overrides/") for _file_path, archive_name in overrides):
            raise ValueError("CurseForge export supports overrides/ only; client-overrides and server-overrides are Modrinth-specific")
        if not files and not overrides:
            raise ValueError("CurseForge export requires at least one mod entry or override file")
        loader_prefix = {"fabric": "fabric-loader", "forge": "forge", "neoforge": "neoforge"}.get(loader)
        if loader_prefix is None:
            raise ValueError("unsupported CurseForge loader: " + loader)
        manifest = {
            "manifestType": "minecraftModpack",
            "manifestVersion": 1,
            "name": data["name"],
            "version": version,
            "author": author.strip(),
            "files": sorted(files, key=lambda item: (item["projectID"], item["fileID"])),
            "minecraft": {
                "version": target["minecraftVersion"],
                "modLoaders": [{"id": loader_prefix + "-" + loader_version, "primary": True}],
            },
        }
        exports = path.parent / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        safe_version = re.sub(r"[^A-Za-z0-9_.-]+", "_", version)
        output = exports / "{}-{}-curseforge.zip".format(data["projectId"], safe_version)
        if output.exists():
            raise FileExistsError("CurseForge export already exists")
        fd, temporary = tempfile.mkstemp(prefix=".mms-curseforge-", suffix=".zip", dir=exports)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                _zip_write_bytes(archive, "manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                for file_path, archive_name in overrides:
                    _zip_write_file(archive, file_path, archive_name)
            os.replace(temporary, output)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        raw = output.read_bytes()
        return {
            "status": "exported",
            "provider": "curseforge",
            "projectId": data["projectId"],
            "outputPath": self.workspace.relative_path(output),
            "sha256": _sha256(raw),
            "modEntryCount": len(files),
            "overrideFileCount": len(overrides),
            "loader": manifest["minecraft"]["modLoaders"][0],
            "format": "curseforge-manifest-zip",
        }

    def instantiate_template(self, template_id: str, prefix: str = "", confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "templateId": template_id}
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "mod-templates-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        template = next((item for item in catalog["templates"] if item["id"] == template_id), None)
        if template is None:
            return {"status": "not_found", "templateId": template_id}
        with self._lock:
            path, data = self._load_active()
            used = {obj["id"] for rows in data["assets"].values() for obj in rows}
            key_to_id: dict[str, str] = {}
            for resource in template["resources"]:
                base = _slug(prefix or resource["id"])
                candidate, suffix = base, 2
                while candidate in used:
                    candidate = "{}_{}".format(base, suffix)
                    suffix += 1
                used.add(candidate)
                key_to_id[resource["key"]] = candidate
            created = []
            for resource in template["resources"]:
                kind = resource["kind"]
                if kind not in DOMAIN_KINDS:
                    raise ValueError("template uses unsupported kind: " + kind)
                now = _utc()
                obj = {
                    "id": key_to_id[resource["key"]],
                    "kind": kind,
                    "name": resource["name"].get("zh-CN") or resource["name"].get("en-US"),
                    "properties": copy.deepcopy(resource["properties"]),
                    "revision": 1,
                    "source": {"type": "template", "id": template_id, "version": template["version"]},
                    "createdAt": now,
                    "updatedAt": now,
                }
                _validate_json_value(obj["properties"])
                data["assets"][kind].append(obj)
                created.append(obj)
            for relation in template.get("relations", []):
                if relation["type"] not in RELATION_TYPES:
                    raise ValueError("template relation type is not supported: " + relation["type"])
                data["relations"].append({"type": relation["type"], "from": key_to_id[relation["from"]], "to": key_to_id[relation["to"]]})
            if sum(len(rows) for rows in data["assets"].values()) > MAX_ASSETS:
                raise ValueError("project asset limit of 10000 would be exceeded")
            if len(data["relations"]) > MAX_RELATIONS:
                raise ValueError("project relation limit of 50000 would be exceeded")
            self._save(path, data)
            return {"status": "instantiated", "templateId": template_id, "supportLevel": template["supportLevel"], "limitations": template["limitations"], "createdAssets": created, "keyToId": key_to_id, "projectRevision": data["revision"], "runtimeGeneration": "not_claimed"}
