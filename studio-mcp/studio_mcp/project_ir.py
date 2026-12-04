from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio_kernel import (
    ObjectRelation,
    ObjectRelationType,
    ObjectRegistry,
    ObjectSource,
    ObjectSourceType,
    ProjectIR,
    ProjectObject,
    ProjectType,
    validate_object_registry,
)


DOMAIN_KINDS = (
    "items", "blocks", "entities", "mobs", "recipes", "textures", "models", "animations",
    "sounds", "particles", "tags", "loot_tables", "advancements", "effects",
    "mechanics", "behaviors", "state_machines", "guis", "worldgen", "structures",
    "quests", "objectives", "npcs", "dialogues", "locations", "journal_entries",
    "triggers", "conditions", "rewards", "narrative_variables", "configs",
    "functions", "datapacks", "resource_packs", "modpack_entries",
    "languages", "fonts", "shaders", "atlases", "item_models", "block_states", "sound_definitions",
)
RELATION_TYPES = frozenset(item.value for item in ObjectRelationType)
IDENTIFIER = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
PROJECT_TYPE_MAP = {
    "mod": ProjectType.MOD_PROJECT,
    "resource_pack": ProjectType.RESOURCE_PROJECT,
    "adventure": ProjectType.ADVENTURE_PROJECT,
    "modpack": ProjectType.MODPACK_PROJECT,
}
SOURCE_TYPE_MAP = {
    "user": ObjectSourceType.USER_CREATED,
    "user_created": ObjectSourceType.USER_CREATED,
    "template": ObjectSourceType.BUILTIN,
    "builtin": ObjectSourceType.BUILTIN,
    "imported": ObjectSourceType.IMPORTED,
    "external_adapter": ObjectSourceType.EXTERNAL_ADAPTER,
}
MAX_ASSETS = 10000
MAX_RELATIONS = 50000
MAX_DOCUMENT_BYTES = 32 * 1024 * 1024


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _valid_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _validate_json_value(value: Any, path: str = "$", depth: int = 0) -> None:
    if depth > 64:
        raise ValueError(path + " exceeds maximum JSON nesting depth")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not (float("-inf") < value < float("inf")):
            raise ValueError(path + " contains a non-finite number")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json_value(item, "{}[{}]".format(path, index), depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(path + " contains a non-string object key")
            _validate_json_value(item, path + "." + key, depth + 1)
        return
    raise ValueError(path + " contains a non-JSON value")


class ProjectIRStore:
    """Shared persistence/validation adapter for the typed Studio Kernel Project IR."""

    @staticmethod
    def empty_assets() -> dict[str, list]:
        return {kind: [] for kind in DOMAIN_KINDS}

    @classmethod
    def empty_mod_manifest(
        cls,
        project: dict[str, Any],
        source_project: str,
    ) -> dict[str, Any]:
        target = copy.deepcopy(project["target"])
        target["loaderVersion"] = target.get("fabricLoaderVersion")
        return {
            "schemaVersion": "1.0.0",
            "projectId": project["project"]["modId"],
            "projectType": "mod",
            "name": project["project"]["name"],
            "description": "",
            "target": target,
            "revision": 0,
            "createdAt": _utc(),
            "updatedAt": _utc(),
            "assets": cls.empty_assets(),
            "relations": [],
            "metadata": {
                "sourceProject": source_project,
                "legacyProjectFormat": "v0.1-creature-project",
                "runtimeBackend": "v0.1-creature",
                "description": "Unified Project IR. The V0.1 creature compiler remains authoritative for creature runtime generation.",
            },
        }

    @classmethod
    def migrate_legacy_v01(
        cls,
        legacy_path: Path,
        manifest_path: Path,
        project: dict[str, Any],
        source_project: str,
        workspace_root: Path,
    ) -> dict[str, Any]:
        if legacy_path.is_symlink() or not legacy_path.is_file():
            raise ValueError("legacy project.assets.json must be a regular file")
        raw = legacy_path.read_bytes()
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("legacy project.assets.json exceeds the 16 MiB migration limit")
        try:
            legacy = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("legacy project.assets.json is not valid UTF-8 JSON") from exc
        if not isinstance(legacy, dict) or legacy.get("schemaVersion") != "1.0.0":
            raise ValueError("unsupported legacy project.assets.json format")
        if not isinstance(legacy.get("assets"), dict) or not isinstance(legacy.get("relations"), list) or not isinstance(legacy.get("metadata", {}), dict):
            raise ValueError("legacy project.assets.json has an invalid root structure")
        if legacy.get("projectId") != project["project"]["modId"]:
            raise ValueError("legacy domain store projectId does not match the active V0.1 project")
        manifest = cls.empty_mod_manifest(project, source_project)
        for key in ("revision", "createdAt", "updatedAt", "assets", "relations", "metadata"):
            if key in legacy:
                manifest[key] = copy.deepcopy(legacy[key])
        manifest["assets"] = manifest.get("assets") or {}
        for kind in DOMAIN_KINDS:
            manifest["assets"].setdefault(kind, [])
        manifest["metadata"].update({
            "sourceProject": source_project,
            "legacyProjectFormat": "v0.1-creature-project",
            "migratedFrom": "project.assets.json",
        })
        manifest["revision"] = max(0, int(manifest.get("revision", 0))) + 1
        manifest["updatedAt"] = _utc()

        # Keep one migration snapshot for recovery, but remove the stale sidecar from the active project root.
        snapshot_dir = manifest_path.parent / "snapshots"
        if snapshot_dir.is_symlink() or not snapshot_dir.resolve().is_relative_to(workspace_root.resolve()):
            raise ValueError("migration snapshots must remain inside the project")
        snapshot_dir.mkdir(parents=True, exist_ok=True)
        snapshot_path = snapshot_dir / "project.assets.v1.migrated.json"
        if snapshot_path.exists():
            suffix = 2
            while (snapshot_dir / "project.assets.v1.migrated_{}.json".format(suffix)).exists():
                suffix += 1
            snapshot_path = snapshot_dir / "project.assets.v1.migrated_{}.json".format(suffix)
        cls.write_manifest(manifest_path, manifest, workspace_root)
        os.replace(legacy_path, snapshot_path)
        return manifest

    @classmethod
    def _normalise_manifest(cls, data: dict[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(data)
        if not isinstance(result, dict):
            return result
        if isinstance(result.get("assets"), dict):
            for kind in DOMAIN_KINDS:
                result["assets"].setdefault(kind, [])
        return result

    @classmethod
    def validate_manifest(cls, data: Any) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        if not isinstance(data, dict):
            return [{"severity": "error", "code": "PROJECT_IR_INVALID", "message": "Project IR root must be an object"}]
        if data.get("schemaVersion") != "1.0.0":
            issues.append({"severity": "error", "code": "PROJECT_IR_SCHEMA_UNSUPPORTED", "message": "schemaVersion must be 1.0.0"})
        if data.get("projectType") not in PROJECT_TYPE_MAP:
            issues.append({"severity": "error", "code": "PROJECT_IR_TYPE_INVALID", "message": "projectType must be mod, resource_pack, adventure or modpack"})
        project_id = data.get("projectId")
        if not isinstance(project_id, str) or not IDENTIFIER.fullmatch(project_id):
            issues.append({"severity": "error", "code": "PROJECT_IR_ID_INVALID", "message": "projectId is invalid"})
        if not isinstance(data.get("name"), str) or not data["name"].strip() or len(data["name"]) > 160:
            issues.append({"severity": "error", "code": "PROJECT_IR_NAME_INVALID", "message": "name must contain 1-160 characters"})
        if not isinstance(data.get("description", ""), str) or len(data.get("description", "")) > 2000:
            issues.append({"severity": "error", "code": "PROJECT_IR_DESCRIPTION_INVALID", "message": "description must be a string of at most 2000 characters"})
        target = data.get("target")
        if not isinstance(target, dict) or not isinstance(target.get("minecraftVersion"), str) or not target["minecraftVersion"].strip():
            issues.append({"severity": "error", "code": "PROJECT_IR_TARGET_INVALID", "message": "target.minecraftVersion is required"})
        elif target.get("loader", "vanilla") not in {"vanilla", "fabric", "forge", "neoforge", "quilt"}:
            issues.append({"severity": "error", "code": "PROJECT_IR_LOADER_INVALID", "message": "target.loader is unsupported"})
        revision = data.get("revision")
        if type(revision) is not int or revision < 0:
            issues.append({"severity": "error", "code": "PROJECT_IR_REVISION_INVALID", "message": "revision must be a non-negative integer"})
        for field in ("createdAt", "updatedAt"):
            if not _valid_timestamp(data.get(field)):
                issues.append({"severity": "error", "code": "PROJECT_IR_TIMESTAMP_INVALID", "field": field})
        assets = data.get("assets")
        relations = data.get("relations")
        if not isinstance(assets, dict) or not isinstance(relations, list):
            issues.append({"severity": "error", "code": "PROJECT_IR_CONTENT_INVALID", "message": "assets must be an object and relations an array"})
            return issues
        unknown_kinds = set(assets) - set(DOMAIN_KINDS)
        for kind in sorted(unknown_kinds):
            issues.append({"severity": "error", "code": "PROJECT_IR_KIND_UNKNOWN", "kind": kind})
        ids: set[str] = set()
        count = 0
        for kind in DOMAIN_KINDS:
            rows = assets.get(kind)
            if not isinstance(rows, list):
                issues.append({"severity": "error", "code": "PROJECT_IR_COLLECTION_INVALID", "kind": kind})
                continue
            for index, obj in enumerate(rows):
                count += 1
                if not isinstance(obj, dict):
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_INVALID", "kind": kind, "index": index})
                    continue
                object_id = obj.get("id")
                if not isinstance(object_id, str) or not IDENTIFIER.fullmatch(object_id):
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_ID_INVALID", "kind": kind, "index": index})
                elif object_id in ids:
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_ID_DUPLICATE", "objectId": object_id})
                else:
                    ids.add(object_id)
                if obj.get("kind") != kind:
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_KIND_MISMATCH", "objectId": object_id, "expectedKind": kind})
                if not isinstance(obj.get("name"), str) or not obj["name"].strip() or len(obj["name"]) > 160:
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_NAME_INVALID", "objectId": object_id})
                properties = obj.get("properties")
                if not isinstance(properties, dict):
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_PROPERTIES_INVALID", "objectId": object_id})
                else:
                    try:
                        _validate_json_value(properties, "$.assets.{}[{}].properties".format(kind, index))
                    except ValueError as exc:
                        issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_PROPERTIES_INVALID", "objectId": object_id, "message": str(exc)})
                object_revision = obj.get("revision")
                if type(object_revision) is not int or object_revision < 1:
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_REVISION_INVALID", "objectId": object_id})
                source = obj.get("source")
                if not isinstance(source, dict) or source.get("type") not in SOURCE_TYPE_MAP:
                    issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_SOURCE_INVALID", "objectId": object_id})
                for field in ("createdAt", "updatedAt"):
                    if not _valid_timestamp(obj.get(field)):
                        issues.append({"severity": "error", "code": "PROJECT_IR_OBJECT_TIMESTAMP_INVALID", "objectId": object_id, "field": field})
        if count > MAX_ASSETS:
            issues.append({"severity": "error", "code": "PROJECT_IR_ASSET_LIMIT", "count": count, "limit": MAX_ASSETS})
        if len(relations) > MAX_RELATIONS:
            issues.append({"severity": "error", "code": "PROJECT_IR_RELATION_LIMIT", "count": len(relations), "limit": MAX_RELATIONS})
        for index, relation in enumerate(relations):
            if not isinstance(relation, dict):
                issues.append({"severity": "error", "code": "PROJECT_IR_RELATION_INVALID", "index": index})
                continue
            if relation.get("type") not in RELATION_TYPES:
                issues.append({"severity": "error", "code": "PROJECT_IR_RELATION_TYPE_INVALID", "index": index, "type": relation.get("type")})
            if relation.get("from") not in ids or relation.get("to") not in ids:
                issues.append({"severity": "error", "code": "PROJECT_IR_RELATION_ENDPOINT_MISSING", "index": index})
            if relation.get("from") == relation.get("to") and relation.get("type") in {"depends_on", "contains"}:
                issues.append({"severity": "error", "code": "PROJECT_IR_RELATION_SELF_REFERENCE", "index": index})
        if not isinstance(data.get("metadata", {}), dict):
            issues.append({"severity": "error", "code": "PROJECT_IR_METADATA_INVALID", "message": "metadata must be an object"})
        if not issues:
            try:
                cls.to_ir(data)
            except (TypeError, ValueError, KeyError) as exc:
                issues.append({"severity": "error", "code": "PROJECT_IR_KERNEL_CONTRACT_INVALID", "message": str(exc)})
        return issues

    @classmethod
    def to_ir(cls, data: dict[str, Any]) -> ProjectIR:
        objects = []
        for kind in DOMAIN_KINDS:
            for asset in data["assets"][kind]:
                source_data = asset.get("source", {})
                source_type = SOURCE_TYPE_MAP.get(source_data.get("type"))
                if source_type is None:
                    raise ValueError("unsupported object source type: " + str(source_data.get("type")))
                reference = source_data.get("reference") or source_data.get("id")
                if reference and source_data.get("version"):
                    reference = "{}@{}".format(reference, source_data["version"])
                localized = asset.get("localizedName")
                if not isinstance(localized, dict) or not localized:
                    localized = {"en-US": asset["name"]}
                objects.append(ProjectObject(
                    object_id=asset["id"],
                    project_id=data["projectId"],
                    kind=kind,
                    schema_version=asset.get("schemaVersion", "1.0.0"),
                    object_revision=asset.get("revision", 1),
                    source=ObjectSource(source_type, reference),
                    localized_name=localized,
                    properties=asset.get("properties", {}),
                    created_at=asset.get("createdAt"),
                    updated_at=asset.get("updatedAt"),
                ))
        relations = tuple(
            ObjectRelation(
                source_object_id=item["from"],
                target_object_id=item["to"],
                relation_type=ObjectRelationType(item["type"]),
            )
            for item in data.get("relations", [])
        )
        registry = validate_object_registry({
            "projectId": data["projectId"],
            "objects": [
                {
                    "objectId": item.object_id,
                    "projectId": item.project_id,
                    "kind": item.kind,
                    "schemaVersion": item.schema_version,
                    "objectRevision": item.object_revision,
                    "source": {"type": item.source.source_type.value, **({"reference": item.source.reference} if item.source.reference else {})},
                    "localizedName": dict(item.localized_name),
                    "properties": dict(item.properties),
                    **({"createdAt": item.created_at} if item.created_at else {}),
                    **({"updatedAt": item.updated_at} if item.updated_at else {}),
                }
                for item in objects
            ],
            "relations": [
                {"sourceObjectId": item.source_object_id, "targetObjectId": item.target_object_id, "relationType": item.relation_type.value}
                for item in relations
            ],
        })
        return ProjectIR(
            project_id=data["projectId"],
            project_type=PROJECT_TYPE_MAP[data["projectType"]],
            schema_version=data["schemaVersion"],
            revision=data["revision"],
            name=data["name"],
            target=copy.deepcopy(data["target"]),
            object_registry=registry,
            description=data.get("description", ""),
            created_at=data.get("createdAt"),
            updated_at=data.get("updatedAt"),
            metadata=copy.deepcopy(data.get("metadata", {})),
        )

    @classmethod
    def load_manifest(cls, path: Path, workspace_root: Path) -> dict[str, Any]:
        candidate = path.expanduser()
        if candidate.is_symlink():
            raise ValueError("Project IR manifest must not be a symbolic link")
        resolved = candidate.resolve()
        root = workspace_root.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("Project IR manifest must remain inside the configured workspace")
        if not resolved.is_file():
            raise FileNotFoundError("Project IR manifest does not exist")
        raw = resolved.read_bytes()
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("Project IR manifest exceeds the 32 MiB safety limit")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Project IR manifest is not valid UTF-8 JSON") from exc
        data = cls._normalise_manifest(data)
        issues = cls.validate_manifest(data)
        errors = [item for item in issues if item["severity"] == "error"]
        if errors:
            raise ValueError("Project IR validation failed: " + json.dumps(errors[:8], ensure_ascii=False))
        return data

    @classmethod
    def write_manifest(cls, path: Path, data: dict[str, Any], workspace_root: Path) -> None:
        candidate = path.expanduser()
        root = workspace_root.resolve()
        parent = candidate.parent.resolve()
        if not parent.is_relative_to(root):
            raise ValueError("Project IR destination must remain inside the configured workspace")
        if candidate.is_symlink():
            raise ValueError("Project IR destination must not be a symbolic link")
        normalized = cls._normalise_manifest(data)
        issues = cls.validate_manifest(normalized)
        errors = [item for item in issues if item["severity"] == "error"]
        if errors:
            raise ValueError("Project IR write failed validation: " + json.dumps(errors[:8], ensure_ascii=False))
        raw = (json.dumps(normalized, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("Project IR manifest would exceed the 32 MiB safety limit")
        parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-project-ir-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, candidate)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
