from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DOMAIN_KINDS = (
    "items", "blocks", "entities", "mobs", "recipes", "textures", "models", "animations",
    "sounds", "particles", "tags", "loot_tables", "advancements", "effects",
    "mechanics", "behaviors", "state_machines", "guis", "worldgen", "structures",
    "quests", "objectives", "npcs", "dialogues", "locations", "journal_entries",
    "triggers", "conditions", "rewards", "narrative_variables", "configs",
    "functions", "datapacks", "resource_packs", "modpack_entries",
    "languages", "fonts", "shaders", "atlases", "item_models", "block_states", "sound_definitions",
)

RELATION_TYPES = {
    "references", "depends_on", "derived_from", "overrides", "implements",
    "drop_item", "recipe_input", "recipe_output", "quest_target", "quest_reward",
    "quest_objective", "npc_dialogue", "located_at", "uses_model", "uses_texture",
    "uses_animation", "uses_sound", "uses_behavior", "uses_mechanic", "contains",
    "item_effect_link", "item_recipe", "item_gui_link",
}

IDENTIFIER = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")
MAX_ASSETS = 10000
MAX_RELATIONS = 50000
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9_.-]+", "-", value.lower()).strip("-.")
    return value[:80] or "asset"


class DomainAssetStore:
    """Versioned domain-object store stored beside the active V0.1 project file.

    The V0.1 creature compiler remains authoritative for generated runtime code.
    This store provides typed project objects for the wider product domains without
    pretending that unsupported domains already have Fabric code generators.
    """

    def __init__(self, workspace: Any):
        self.workspace = workspace
        self._lock = threading.RLock()

    def _project_path(self) -> Path:
        path = self.workspace._active_path()
        if path.suffix.lower() != ".json":
            raise ValueError("active project must be a JSON project file")
        return path

    def _store_path(self) -> Path:
        return self._project_path().parent / "project.assets.json"

    def _empty(self) -> dict[str, Any]:
        path = self._project_path()
        project = self.workspace._read_project(path)
        return {
            "schemaVersion": "1.0.0",
            "projectId": project["project"]["modId"],
            "projectType": "mod",
            "sourceProject": self.workspace.relative_path(path),
            "revision": 0,
            "createdAt": _utc(),
            "updatedAt": _utc(),
            "assets": {kind: [] for kind in DOMAIN_KINDS},
            "relations": [],
            "metadata": {
                "description": "Extended Studio domain objects. Runtime generation is tracked separately per backend.",
                "minecraftVersion": project["target"]["minecraftVersion"],
                "loader": project["target"]["loader"],
            },
        }

    def _load(self) -> dict[str, Any]:
        path = self._store_path()
        if not path.exists():
            return self._empty()
        raw = path.read_bytes()
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("project.assets.json exceeds the 16 MiB safety limit")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("project.assets.json is not valid UTF-8 JSON") from exc
        if data.get("schemaVersion") != "1.0.0":
            raise ValueError("unsupported project.assets.json schemaVersion")
        if not isinstance(data.get("assets"), dict) or not isinstance(data.get("relations"), list):
            raise ValueError("project.assets.json has an invalid root structure")
        for kind in DOMAIN_KINDS:
            data["assets"].setdefault(kind, [])
        self._validate_store(data)
        return data

    def _validate_store(self, data: dict[str, Any]) -> None:
        ids: set[str] = set()
        count = 0
        for kind, objects in data["assets"].items():
            if kind not in DOMAIN_KINDS:
                raise ValueError("unknown domain collection: " + str(kind))
            if not isinstance(objects, list):
                raise ValueError("asset collection must be an array: " + kind)
            for obj in objects:
                count += 1
                if count > MAX_ASSETS:
                    raise ValueError("project exceeds maximum asset count")
                if not isinstance(obj, dict):
                    raise ValueError("asset must be an object")
                object_id = obj.get("id")
                if not isinstance(object_id, str) or not IDENTIFIER.fullmatch(object_id):
                    raise ValueError("asset id must match " + IDENTIFIER.pattern)
                if object_id in ids:
                    raise ValueError("duplicate project object id: " + object_id)
                ids.add(object_id)
                if obj.get("kind") != kind:
                    raise ValueError("asset kind does not match its collection: " + object_id)
                if not isinstance(obj.get("properties", {}), dict):
                    raise ValueError("asset properties must be an object: " + object_id)
                if not isinstance(obj.get("revision", 1), int) or obj.get("revision", 1) < 1:
                    raise ValueError("asset revision must be a positive integer")
        if len(data["relations"]) > MAX_RELATIONS:
            raise ValueError("project exceeds maximum relation count")
        for relation in data["relations"]:
            if not isinstance(relation, dict):
                raise ValueError("relation must be an object")
            if relation.get("type") not in RELATION_TYPES:
                raise ValueError("unsupported relation type: " + str(relation.get("type")))
            if relation.get("from") not in ids or relation.get("to") not in ids:
                raise ValueError("relation references a missing object")
            if relation["from"] == relation["to"] and relation["type"] in {"depends_on", "contains"}:
                raise ValueError("self-referential dependency/containment is not allowed")

    def _save(self, data: dict[str, Any]) -> None:
        self._validate_store(data)
        data["revision"] = int(data.get("revision", 0)) + 1
        data["updatedAt"] = _utc()
        raw = _canonical(data)
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError("project.assets.json would exceed the 16 MiB safety limit")
        target = self._store_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-assets-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def catalog(self) -> dict[str, Any]:
        return {
            "projectTypes": ["mod", "resource", "adventure", "modpack"],
            "domains": [
                {"id": "items", "name": "Items", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "blocks", "name": "Blocks", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "entities", "name": "Entities", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "mobs", "name": "Mobs", "projectTypes": ["mod", "adventure"], "runtimeBackend": "fabric-entity"},
                {"id": "recipes", "name": "Recipes", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "textures", "name": "Textures", "projectTypes": ["mod", "resource"], "runtimeBackend": "resource-pack"},
                {"id": "models", "name": "Models", "projectTypes": ["mod", "resource"], "runtimeBackend": "blockbench"},
                {"id": "animations", "name": "Animations", "projectTypes": ["mod", "resource"], "runtimeBackend": "geckolib"},
                {"id": "sounds", "name": "Sounds", "projectTypes": ["mod", "resource"], "runtimeBackend": "fabric-resource"},
                {"id": "particles", "name": "Particles", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "tags", "name": "Tags", "projectTypes": ["mod", "resource"], "runtimeBackend": "datapack"},
                {"id": "loot_tables", "name": "Loot tables", "projectTypes": ["mod"], "runtimeBackend": "datapack"},
                {"id": "advancements", "name": "Advancements", "projectTypes": ["mod"], "runtimeBackend": "datapack"},
                {"id": "effects", "name": "Status effects", "projectTypes": ["mod"], "runtimeBackend": "fabric"},
                {"id": "mechanics", "name": "Mechanics", "projectTypes": ["mod", "adventure"], "runtimeBackend": "fabric"},
                {"id": "behaviors", "name": "Behavior graphs", "projectTypes": ["mod", "adventure"], "runtimeBackend": "behavior-graph"},
                {"id": "state_machines", "name": "State machines", "projectTypes": ["mod"], "runtimeBackend": "geckolib"},
                {"id": "guis", "name": "Screens and menus", "projectTypes": ["mod"], "runtimeBackend": "fabric-screen"},
                {"id": "worldgen", "name": "World generation", "projectTypes": ["mod"], "runtimeBackend": "fabric-worldgen"},
                {"id": "structures", "name": "Structures", "projectTypes": ["mod", "adventure"], "runtimeBackend": "structure-adapter"},
                {"id": "quests", "name": "Quests", "projectTypes": ["adventure"], "runtimeBackend": "quest-adapter"},
                {"id": "objectives", "name": "Quest objectives", "projectTypes": ["adventure"], "runtimeBackend": "quest-adapter"},
                {"id": "npcs", "name": "NPCs", "projectTypes": ["mod", "adventure"], "runtimeBackend": "fabric-entity"},
                {"id": "dialogues", "name": "Dialogues", "projectTypes": ["adventure"], "runtimeBackend": "dialogue-adapter"},
                {"id": "locations", "name": "Locations", "projectTypes": ["adventure"], "runtimeBackend": "world"},
                {"id": "journal_entries", "name": "Journal entries", "projectTypes": ["adventure"], "runtimeBackend": "quest-adapter"},
                {"id": "triggers", "name": "Triggers", "projectTypes": ["mod", "adventure"], "runtimeBackend": "event-adapter"},
                {"id": "conditions", "name": "Conditions", "projectTypes": ["mod", "adventure"], "runtimeBackend": "condition-engine"},
                {"id": "rewards", "name": "Rewards", "projectTypes": ["adventure"], "runtimeBackend": "quest-adapter"},
                {"id": "narrative_variables", "name": "Narrative variables", "projectTypes": ["adventure"], "runtimeBackend": "quest-adapter"},
                {"id": "configs", "name": "Configurations", "projectTypes": ["mod", "modpack"], "runtimeBackend": "config"},
                {"id": "functions", "name": "Functions", "projectTypes": ["mod"], "runtimeBackend": "datapack"},
                {"id": "datapacks", "name": "Data packs", "projectTypes": ["mod", "adventure"], "runtimeBackend": "datapack"},
                {"id": "resource_packs", "name": "Resource packs", "projectTypes": ["resource", "modpack"], "runtimeBackend": "resource-pack"},
                {"id": "modpack_entries", "name": "Modpack entries", "projectTypes": ["modpack"], "runtimeBackend": "modpack"},
            ],
            "objectIdentity": ["id", "kind", "revision", "source", "createdAt", "updatedAt"],
            "persistence": "project.assets.json beside the active V0.1 project file",
            "runtimeBoundary": "Domain objects are persisted and validated independently from generated runtime support. The V0.1 creature compiler only generates its declared creature feature set.",
        }

    def list_assets(self, kind: str = "", query: str = "", limit: int = 200) -> dict[str, Any]:
        data = self._load()
        if kind and kind not in DOMAIN_KINDS:
            raise ValueError("unsupported domain kind: " + kind)
        rows = []
        kinds = (kind,) if kind else DOMAIN_KINDS
        needle = query.casefold().strip()
        for collection in kinds:
            for obj in data["assets"].get(collection, []):
                searchable = json.dumps(obj, ensure_ascii=False, sort_keys=True).casefold()
                if not needle or needle in searchable:
                    rows.append(copy.deepcopy(obj))
        rows.sort(key=lambda item: (item["kind"], item["id"]))
        return {"status": "ok", "projectId": data["projectId"], "revision": data["revision"], "count": len(rows[:limit]), "total": len(rows), "assets": rows[:limit]}

    def get_asset(self, object_id: str) -> dict[str, Any]:
        data = self._load()
        for objects in data["assets"].values():
            for obj in objects:
                if obj["id"] == object_id:
                    return {"status": "ok", "projectRevision": data["revision"], "asset": copy.deepcopy(obj)}
        return {"status": "not_found", "objectId": object_id}

    def create_asset(self, kind: str, object_id: str, name: str, properties: dict[str, Any], source: str = "user") -> dict[str, Any]:
        if kind not in DOMAIN_KINDS:
            raise ValueError("unsupported domain kind: " + kind)
        if not IDENTIFIER.fullmatch(object_id):
            raise ValueError("object_id must match " + IDENTIFIER.pattern)
        if not isinstance(name, str) or not name.strip() or len(name) > 160:
            raise ValueError("name must contain 1-160 characters")
        if not isinstance(properties, dict):
            raise ValueError("properties must be an object")
        with self._lock:
            data = self._load()
            if any(obj["id"] == object_id for rows in data["assets"].values() for obj in rows):
                raise ValueError("object id already exists: " + object_id)
            now = _utc()
            obj = {
                "id": object_id, "kind": kind, "name": name.strip(),
                "properties": copy.deepcopy(properties), "revision": 1,
                "source": {"type": source, "id": None},
                "createdAt": now, "updatedAt": now,
            }
            data["assets"][kind].append(obj)
            self._save(data)
            return {"status": "created", "projectRevision": data["revision"], "asset": obj}

    def update_asset(self, object_id: str, expected_revision: int, name: str = "", properties: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            data = self._load()
            for rows in data["assets"].values():
                for obj in rows:
                    if obj["id"] != object_id:
                        continue
                    if obj["revision"] != expected_revision:
                        return {"status": "conflict", "expectedRevision": expected_revision, "actualRevision": obj["revision"]}
                    if name:
                        if not name.strip() or len(name) > 160:
                            raise ValueError("name must contain 1-160 characters")
                        obj["name"] = name.strip()
                    if properties is not None:
                        if not isinstance(properties, dict):
                            raise ValueError("properties must be an object")
                        obj["properties"] = copy.deepcopy(properties)
                    obj["revision"] += 1
                    obj["updatedAt"] = _utc()
                    self._save(data)
                    return {"status": "updated", "projectRevision": data["revision"], "asset": copy.deepcopy(obj)}
            return {"status": "not_found", "objectId": object_id}

    def delete_asset(self, object_id: str, expected_revision: int, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "objectId": object_id}
        with self._lock:
            data = self._load()
            references = [r for r in data["relations"] if r["from"] == object_id or r["to"] == object_id]
            if references:
                return {"status": "blocked", "reason": "object_is_referenced", "relations": references}
            for kind, rows in data["assets"].items():
                for index, obj in enumerate(rows):
                    if obj["id"] == object_id:
                        if obj["revision"] != expected_revision:
                            return {"status": "conflict", "expectedRevision": expected_revision, "actualRevision": obj["revision"]}
                        del rows[index]
                        self._save(data)
                        return {"status": "deleted", "objectId": object_id, "projectRevision": data["revision"]}
            return {"status": "not_found", "objectId": object_id}

    def add_relation(self, relation_type: str, source_id: str, target_id: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "relation": {"type": relation_type, "from": source_id, "to": target_id}}
        if relation_type not in RELATION_TYPES:
            raise ValueError("unsupported relation type: " + relation_type)
        with self._lock:
            data = self._load()
            ids = {obj["id"] for rows in data["assets"].values() for obj in rows}
            if source_id not in ids or target_id not in ids:
                raise ValueError("both relation endpoints must exist in this project")
            relation = {"type": relation_type, "from": source_id, "to": target_id}
            if relation in data["relations"]:
                return {"status": "unchanged", "relation": relation}
            data["relations"].append(relation)
            self._save(data)
            return {"status": "created", "relation": relation, "projectRevision": data["revision"]}

    def list_relations(self, object_id: str = "") -> dict[str, Any]:
        data = self._load()
        rows = [r for r in data["relations"] if not object_id or object_id in (r["from"], r["to"])]
        return {"status": "ok", "revision": data["revision"], "count": len(rows), "relations": copy.deepcopy(rows)}

    def dependency_graph(self) -> dict[str, Any]:
        data = self._load()
        nodes = []
        edges = []
        for kind, objects in data["assets"].items():
            for obj in objects:
                nodes.append({"id": obj["id"], "kind": kind, "name": obj["name"], "revision": obj["revision"]})
        for relation in data["relations"]:
            edges.append({"from": relation["from"], "to": relation["to"], "type": relation["type"]})
        return {"status": "ok", "revision": data["revision"], "nodes": nodes, "edges": edges}

    def instantiate_template(self, template_id: str, prefix: str = "", confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "templateId": template_id}
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "mod-templates-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        template = next((item for item in catalog["templates"] if item["id"] == template_id), None)
        if template is None:
            return {"status": "not_found", "templateId": template_id}
        with self._lock:
            data = self._load()
            created = []
            key_to_id = {}
            used = {obj["id"] for rows in data["assets"].values() for obj in rows}
            for resource in template["resources"]:
                base = _slug(prefix or resource["id"])
                candidate = base
                suffix = 2
                while candidate in used:
                    candidate = "{}_{}".format(base, suffix)
                    suffix += 1
                used.add(candidate)
                key_to_id[resource["key"]] = candidate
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
                data["assets"][kind].append(obj)
                created.append(obj)
            for relation in template.get("relations", []):
                data["relations"].append({
                    "type": relation["type"],
                    "from": key_to_id[relation["from"]],
                    "to": key_to_id[relation["to"]],
                })
            self._save(data)
            return {
                "status": "instantiated",
                "templateId": template_id,
                "supportLevel": template["supportLevel"],
                "limitations": template["limitations"],
                "createdAssets": created,
                "keyToId": key_to_id,
                "projectRevision": data["revision"],
                "runtimeGeneration": "not_claimed",
            }


    def compatibility_report(self, target_minecraft_version: str = "", target_loader: str = "") -> dict[str, Any]:
        """Compare the requested target with the active V0.1 target and report per-domain backend coverage."""
        project_path = self._project_path()
        project = self.workspace._read_project(project_path)
        target = project["target"]
        requested_version = target_minecraft_version or target["minecraftVersion"]
        requested_loader = (target_loader or target["loader"]).casefold()
        target_match = requested_version == target["minecraftVersion"] and requested_loader == target["loader"].casefold()
        data = self._load()
        counts = {kind: len(rows) for kind, rows in data["assets"].items() if rows}
        return {
            "status": "compatible_target" if target_match else "target_mismatch",
            "sourceProject": self.workspace.relative_path(project_path),
            "declaredTarget": {"minecraftVersion": target["minecraftVersion"], "loader": target["loader"], "javaVersion": target["javaVersion"]},
            "requestedTarget": {"minecraftVersion": requested_version, "loader": requested_loader},
            "targetMatch": target_match,
            "domainAssetCounts": counts,
            "runtimeCoverage": {
                "creature": "v0.1_compiler_backend",
                "all_project_assets_sidecar": "data_model_only_unless_domain_backend_is_registered",
            },
            "diagnostics": [] if target_match else [{
                "severity": "error",
                "code": "TARGET_VERSION_MISMATCH",
                "message": "The active project schema/compiler target does not match the requested Minecraft/Loader target.",
            }],
            "notClaimed": ["third-party mod compatibility", "Fabric runtime behavior", "Minecraft in-game compatibility"],
        }

    def migration_preview(self, old_object_id: str, new_object_id: str) -> dict[str, Any]:
        data = self._load()
        ids = {obj["id"] for rows in data["assets"].values() for obj in rows}
        if old_object_id not in ids:
            return {"status": "not_found", "objectId": old_object_id}
        if new_object_id not in ids:
            return {"status": "target_not_found", "objectId": new_object_id}
        if old_object_id == new_object_id:
            return {"status": "unchanged", "objectId": old_object_id}
        affected = [copy.deepcopy(r) for r in data["relations"] if old_object_id in (r["from"], r["to"])]
        replacements = []
        for relation in affected:
            updated = dict(relation)
            if updated["from"] == old_object_id:
                updated["from"] = new_object_id
            if updated["to"] == old_object_id:
                updated["to"] = new_object_id
            replacements.append({"before": relation, "after": updated})
        return {
            "status": "ready",
            "projectRevision": data["revision"],
            "oldObjectId": old_object_id,
            "newObjectId": new_object_id,
            "affectedRelationCount": len(affected),
            "replacements": replacements,
            "note": "This migrates explicit project relations only; it does not rewrite arbitrary strings inside properties or generated source files.",
        }

    def migration_apply(self, old_object_id: str, new_object_id: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "oldObjectId": old_object_id, "newObjectId": new_object_id}
        with self._lock:
            preview = self.migration_preview(old_object_id, new_object_id)
            if preview["status"] != "ready":
                return preview
            data = self._load()
            for relation in data["relations"]:
                if relation["from"] == old_object_id:
                    relation["from"] = new_object_id
                if relation["to"] == old_object_id:
                    relation["to"] = new_object_id
            unique = []
            seen = set()
            for relation in data["relations"]:
                key = (relation["type"], relation["from"], relation["to"])
                if key not in seen:
                    seen.add(key)
                    unique.append(relation)
            data["relations"] = unique
            self._save(data)
            return {
                "status": "migrated",
                "oldObjectId": old_object_id,
                "newObjectId": new_object_id,
                "migratedRelationCount": preview["affectedRelationCount"],
                "projectRevision": data["revision"],
            }

    def summary(self) -> dict[str, Any]:
        data = self._load()
        counts = {kind: len(rows) for kind, rows in data["assets"].items() if rows}
        return {"status": "ok", "projectId": data["projectId"], "revision": data["revision"], "assetCounts": counts, "relationCount": len(data["relations"]), "totalAssets": sum(counts.values())}
