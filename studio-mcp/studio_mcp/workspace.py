from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from creature_studio.blockbench import export_bbmodel, import_bbmodel
from creature_studio.compiler import CompilationResult, GenerationError, compile_project
from creature_studio.core.archive import read_archive
from creature_studio.generator import generate
from creature_studio.schema import validate_project
from studio_kernel.project_patch import (
    InMemoryProject,
    PatchIssue,
    PatchOperation,
    PatchOperationType,
    PatchStatus,
    PatchTarget,
    ProjectPatch,
    ProjectPatchEngine,
)

from . import REPO_ROOT
from .domain_assets import DomainAssetStore
from .domain_generator import generate_domain_assets


_EXCLUDED_DIRS = {
    ".git", ".studio-mcp", ".venv", "venv", "node_modules", "__pycache__",
    ".gradle", "build", "dist", ".idea",
}
_ALLOWED_PATCH_PATHS = {
    "/project/name",
    "/target/renderBackend",
    "/target/geckolibVersion",
    "/creature/displayName",
    "/creature/category",
    "/creature/attributes/maxHealth",
    "/creature/attributes/attackDamage",
    "/creature/attributes/movementSpeed",
    "/creature/dimensions/width",
    "/creature/dimensions/height",
    "/creature/interaction/message",
}
_ALLOWED_PATCH_ROOTS = ("/behavior_graph", "/state_machine")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _slug(value: str) -> str:
    result = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    if not result or not result[0].isalpha():
        raise ValueError("identifier cannot be converted to a stable project object ID")
    return result


def _model_signature(model: dict[str, Any]) -> dict[str, Any]:
    import base64

    texture = base64.b64decode(model["texture"]["pngBase64"], validate=True)
    return {
        "bones": [
            {
                "uuid": bone["uuid"],
                "name": bone["name"],
                "parent": bone["parent"],
                "origin": bone["origin"],
                "pivot": bone["pivot"],
                "cubes": [
                    {
                        "uuid": cube["uuid"],
                        "from": cube["from"],
                        "to": cube["to"],
                        "localFrom": cube["localFrom"],
                        "size": cube["size"],
                        "uv": cube["uv"],
                    }
                    for cube in bone["cubes"]
                ],
            }
            for bone in model["bones"]
        ],
        "textureSize": model["textureSize"],
        "textureSha256": _sha256(texture),
        "animations": model["animations"],
    }


class Telemetry:
    """Append-only local call metadata; raw argument values are never persisted."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(
        self,
        tool: str,
        category: str,
        status: str,
        duration_ms: float,
        arguments: Mapping[str, Any],
        error_type: str | None = None,
    ) -> None:
        if os.environ.get("MMS_STUDIO_TELEMETRY", "on").strip().lower() in {
            "off", "0", "false", "no"
        }:
            return
        try:
            encoded = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "tool": tool,
                "category": category,
                "status": status,
                "duration_ms": round(float(duration_ms), 3),
                "argument_names": sorted(str(key) for key in arguments),
                "args_hash": _sha256(encoded.encode("utf-8"))[:16],
            }
            if error_type:
                entry["error_type"] = error_type
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            # Telemetry must never break a project operation.
            return

    def _read(self) -> list[dict[str, Any]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        result = []
        for line in lines[-10000:]:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                result.append(item)
        return result

    def summary(self) -> dict[str, Any]:
        rows = self._read()
        statuses = Counter(str(row.get("status", "unknown")) for row in rows)
        tools = Counter(str(row.get("tool", "unknown")) for row in rows)
        durations = [
            float(row["duration_ms"])
            for row in rows
            if isinstance(row.get("duration_ms"), (int, float))
        ]
        return {
            "totalCalls": len(rows),
            "byStatus": dict(statuses),
            "byTool": dict(tools.most_common()),
            "averageDurationMs": round(sum(durations) / len(durations), 3) if durations else 0,
            "telemetryEnabled": os.environ.get("MMS_STUDIO_TELEMETRY", "on").lower()
            not in {"off", "0", "false", "no"},
            "logFile": str(self.path),
            "rawArgumentsStored": False,
        }

    def recent(self, limit: int = 20) -> dict[str, Any]:
        limit = max(0, min(int(limit), 100))
        rows = self._read()
        return {"count": min(limit, len(rows)), "calls": list(reversed(rows[-limit:])) if limit else []}

    def analyze(self, catalog: tuple[str, ...]) -> dict[str, Any]:
        rows = self._read()
        calls = Counter(str(row.get("tool", "unknown")) for row in rows)
        duplicates = Counter(
            (str(row.get("tool", "")), str(row.get("args_hash", ""))) for row in rows
        )
        repeated = [
            {"tool": tool, "argsHash": digest, "count": count}
            for (tool, digest), count in duplicates.items()
            if count > 1
        ]
        repeated.sort(key=lambda item: item["count"], reverse=True)
        errors = [row for row in rows if row.get("status") == "error"]
        return {
            "totalCalls": len(rows),
            "hotTools": [{"tool": name, "count": count} for name, count in calls.most_common(10)],
            "repeatedCalls": repeated[:20],
            "errors": len(errors),
            "unusedTools": [name for name in catalog if name not in calls],
            "note": "Analysis uses call metadata and argument hashes; argument values are not logged.",
        }


class ProjectWorkspace:
    """File-backed adapter around the maintained V0.1 compiler and Studio Kernel patch engine."""

    def __init__(self, root: str | Path, telemetry_dir: str | Path | None = None):
        self.root = Path(root).expanduser().resolve()
        if not self.root.is_dir():
            raise ValueError("workspace root must be an existing directory")
        telemetry_path = (
            self.resolve_path(str(telemetry_dir), must_exist=False) / "calls.jsonl"
            if telemetry_dir
            else self.root / ".studio-mcp" / "telemetry" / "calls.jsonl"
        )
        self.telemetry = Telemetry(telemetry_path)
        self.active_project: Path | None = None
        self._pending: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def resolve_path(
        self, value: str, *, base: Path | None = None, must_exist: bool = False
    ) -> Path:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("path must be a non-empty string")
        raw = Path(value).expanduser()
        candidate = raw if raw.is_absolute() else (base or self.root) / raw
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError("path must remain inside the configured workspace root")
        if must_exist and not resolved.exists():
            raise FileNotFoundError("path does not exist inside the configured workspace")
        return resolved

    def relative_path(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def _active_path(self) -> Path:
        if self.active_project is None:
            raise ValueError("no project is open; call studio_project_open first")
        if not self.active_project.is_file():
            raise FileNotFoundError("the active project file no longer exists")
        return self.active_project

    def _read_project(self, path: Path) -> dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("cannot read project JSON: {}".format(exc)) from exc
        validate_project(payload, path)
        return payload

    def _model_path(self, project: dict[str, Any], project_path: Path) -> Path:
        relative = project["creature"]["model"]["file"]
        candidate = (project_path.parent / relative).resolve()
        if not candidate.is_relative_to(project_path.parent.resolve()):
            raise ValueError("model file must remain inside the project directory")
        if not candidate.is_file():
            raise FileNotFoundError("the declared Blockbench model file does not exist")
        return candidate

    def _load_active(self) -> tuple[Path, dict[str, Any], Path, bytes, dict[str, Any]]:
        path = self._active_path()
        project = self._read_project(path)
        model_path = self._model_path(project, path)
        model_bytes = model_path.read_bytes()
        model = import_bbmodel(model_path)
        return path, project, model_path, model_bytes, model

    def _atomic_write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def _backup_project(self, path: Path, content: bytes | None = None) -> str:
        raw = content if content is not None else path.read_bytes()
        digest = _sha256(raw)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        directory = self.root / ".studio-mcp" / "backups" / _slug(path.parent.name)
        target = directory / "{}-{}-{}.json".format(path.stem, stamp, digest[:12])
        self._atomic_write(target, raw)
        return self.relative_path(target)

    def _write_project(self, path: Path, project: dict[str, Any], *, backup: bool = True) -> str | None:
        validate_project(project, path)
        previous = path.read_bytes() if path.exists() else None
        backup_path = self._backup_project(path, previous) if backup and previous is not None else None
        self._atomic_write(path, _json_bytes(project))
        readback = json.loads(path.read_text(encoding="utf-8"))
        validate_project(readback, path)
        if readback != project:
            raise RuntimeError("project read-back does not match the committed data")
        return backup_path

    def list_projects(self, limit: int = 100) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        candidates = []
        seen = set()
        for filename in ("creature.json", "creature-project.json"):
            for discovered in self.root.rglob(filename):
                try:
                    path = self.resolve_path(str(discovered), must_exist=True)
                except ValueError:
                    # Ignore symlinks that resolve outside the configured workspace.
                    continue
                if any(part in _EXCLUDED_DIRS or part.startswith(".") for part in path.relative_to(self.root).parts):
                    continue
                if path not in seen:
                    candidates.append(path)
                    seen.add(path)
        candidates.sort()
        projects = []
        for path in candidates[:limit]:
            try:
                payload = self._read_project(path)
                projects.append({
                    "path": self.relative_path(path),
                    "modId": payload["project"]["modId"],
                    "name": payload["project"]["name"],
                    "creatureId": payload["creature"]["id"],
                    "status": "valid",
                })
            except Exception as exc:
                projects.append({"path": self.relative_path(path), "status": "invalid", "error": str(exc)})
        return {"count": len(projects), "projects": projects, "truncated": len(candidates) > limit}

    def create_project(
        self,
        *,
        project_dir: str,
        mod_id: str,
        name: str,
        creature_id: str,
        display_name: str,
        category: str,
        max_health: float,
        attack_damage: float,
        movement_speed: float,
        width: float,
        height: float,
        interaction_message: str,
        render_backend: str = "vanilla",
    ) -> dict[str, Any]:
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", mod_id):
            raise ValueError("mod_id must match [a-z][a-z0-9_]{1,63}")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", creature_id):
            raise ValueError("creature_id must match [a-z][a-z0-9_]{1,47}")
        if category not in {"MONSTER", "CREATURE", "AMBIENT", "WATER_CREATURE"}:
            raise ValueError("unsupported creature category")
        if render_backend not in {"vanilla", "geckolib"}:
            raise ValueError("render_backend must be vanilla or geckolib")
        if not name.strip() or not display_name.strip() or not interaction_message.strip():
            raise ValueError("project name, creature display name and interaction message are required")
        template_name = "creature-geckolib.json" if render_backend == "geckolib" else "creature.json"
        template_dir = REPO_ROOT / "v0.1" / "examples" / "void_scout"
        template = json.loads((template_dir / template_name).read_text(encoding="utf-8"))
        model_source = template_dir / "void_scout.bbmodel"
        directory_value = project_dir.strip() or "projects/{}".format(mod_id)
        directory = self.resolve_path(directory_value)
        if directory.exists():
            raise FileExistsError("project directory already exists; choose a new path")
        project = copy.deepcopy(template)
        project["project"]["modId"] = mod_id
        project["project"]["name"] = name
        project["creature"].update({"id": creature_id, "displayName": display_name, "category": category})
        project["creature"]["attributes"] = {
            "maxHealth": max_health,
            "attackDamage": attack_damage,
            "movementSpeed": movement_speed,
        }
        project["creature"]["dimensions"] = {"width": width, "height": height}
        project["creature"]["interaction"]["message"] = interaction_message
        project["creature"]["model"]["file"] = "model.bbmodel"
        directory.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copyfile(model_source, directory / "model.bbmodel")
            project_path = directory / "creature.json"
            validate_project(project, project_path)
            self._atomic_write(project_path, _json_bytes(project))
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        self.active_project = project_path
        return self.project_info()

    def open_project(self, project_path: str) -> dict[str, Any]:
        path = self.resolve_path(project_path, must_exist=True)
        if not path.is_file() or path.suffix.lower() != ".json":
            raise ValueError("project_path must identify a V0.1 project JSON file")
        self._read_project(path)
        self.active_project = path
        return self.project_info()

    def close_project(self) -> dict[str, Any]:
        previous = self.relative_path(self.active_project) if self.active_project else None
        self.active_project = None
        self._pending.clear()
        return {"status": "closed", "previousProject": previous}

    def project_info(self) -> dict[str, Any]:
        path, project, model_path, model_bytes, model = self._load_active()
        creature = project["creature"]
        return {
            "status": "open",
            "projectPath": self.relative_path(path),
            "projectSha256": _sha256(path.read_bytes()),
            "project": project["project"],
            "target": project["target"],
            "creature": {
                "id": creature["id"],
                "displayName": creature["displayName"],
                "category": creature["category"],
                "attributes": creature["attributes"],
                "dimensions": creature["dimensions"],
            },
            "model": {
                "path": self.relative_path(model_path),
                "sha256": _sha256(model_bytes),
                "bones": len(model["bones"]),
                "cubes": sum(len(bone["cubes"]) for bone in model["bones"]),
                "animations": len(model.get("animations", [])),
                "textureSize": model["textureSize"],
            },
        }

    def validate_active(self) -> dict[str, Any]:
        path, project, model_path, model_bytes, model = self._load_active()
        validate_project(project, path)
        return {
            "status": "VALID",
            "projectPath": self.relative_path(path),
            "projectSha256": _sha256(path.read_bytes()),
            "modelSha256": _sha256(model_bytes),
            "checks": {
                "projectSchema": "passed",
                "blockbenchImport": "passed",
                "modelPathContainment": "passed",
                "behaviorGraph": "passed" if "behavior_graph" in project else "not_present",
                "stateMachine": "passed" if "state_machine" in project else "not_present",
            },
            "model": {
                "bones": len(model["bones"]),
                "cubes": sum(len(bone["cubes"]) for bone in model["bones"]),
                "textureSize": model["textureSize"],
                "animationsPreservedInSource": len(model.get("animations", [])),
                "runtimeAnimationCompilation": "not_supported_in_v0.1",
            },
        }

    def entity_list(self) -> dict[str, Any]:
        _path, project, _model_path, _model_bytes, _model = self._load_active()
        creature = project["creature"]
        return {
            "count": 1,
            "entities": [{
                "id": creature["id"],
                "displayName": creature["displayName"],
                "category": creature["category"],
                "attributes": creature["attributes"],
                "dimensions": creature["dimensions"],
                "source": "v0.1-creature-project",
            }],
            "scope": "V0.1 currently supports one creature per project",
        }

    def entity_get(self, entity_id: str) -> dict[str, Any]:
        _path, project, _model_path, _model_bytes, _model = self._load_active()
        creature = project["creature"]
        if entity_id and entity_id != creature["id"]:
            raise KeyError("entity id does not match the single creature in the active project")
        return {"entity": creature, "scope": "single-creature V0.1 project"}

    def item_list(self) -> dict[str, Any]:
        _path, project, _model_path, _model_bytes, _model = self._load_active()
        creature = project["creature"]
        return {
            "count": 1,
            "items": [{
                "id": creature["id"] + "_spawn_egg",
                "displayName": creature["displayName"] + " Spawn Egg",
                "kind": "derived_spawn_egg",
                "derivedFrom": creature["id"],
                "independentlyEditable": False,
            }],
            "scope": "V0.1 generates one spawn egg from the creature; it has no standalone item collection",
        }

    def item_get(self, item_id: str) -> dict[str, Any]:
        result = self.item_list()
        item = result["items"][0]
        if item_id != item["id"]:
            raise KeyError("only the generated creature spawn egg exists in this project schema")
        return {"item": item}

    def inspect_model(self) -> dict[str, Any]:
        _path, project, model_path, model_bytes, model = self._load_active()
        return {
            "path": self.relative_path(model_path),
            "sha256": _sha256(model_bytes),
            "modelFormat": model["modelFormat"],
            "formatVersion": model["formatVersion"],
            "textureSize": model["textureSize"],
            "textureSha256": _model_signature(model)["textureSha256"],
            "boneCount": len(model["bones"]),
            "cubes": sum(len(bone["cubes"]) for bone in model["bones"]),
            "bones": [
                {
                    "uuid": bone["uuid"],
                    "name": bone["name"],
                    "parent": bone["parent"],
                    "cubeCount": len(bone["cubes"]),
                    "cubes": [
                        {"uuid": cube["uuid"], "name": cube["name"], "size": cube["size"], "uv": cube["uv"]}
                        for cube in bone["cubes"]
                    ],
                }
                for bone in model["bones"]
            ],
            "animationNames": [
                str(item.get("name") or item.get("id") or "unnamed")
                for item in model.get("animations", [])
                if isinstance(item, dict)
            ],
            "projectCreatureId": project["creature"]["id"],
        }

    def model_roundtrip(self, output_path: str) -> dict[str, Any]:
        _project_path, _project, _model_path, _model_bytes, model = self._load_active()
        target = self.resolve_path(output_path)
        if target.exists():
            raise FileExistsError("round-trip output already exists; refusing to overwrite")
        before = _model_signature(model)
        export_bbmodel(model, target)
        try:
            restored = import_bbmodel(target)
            after = _model_signature(restored)
            if before != after:
                raise ValueError("Blockbench round-trip changed supported geometry, hierarchy, UV or texture data")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return {
            "status": "ROUNDTRIP_VERIFIED",
            "output": self.relative_path(target),
            "sha256": _sha256(target.read_bytes()),
            "bones": len(restored["bones"]),
            "cubes": sum(len(bone["cubes"]) for bone in restored["bones"]),
            "geometryHierarchyUvTexture": "preserved",
            "runtimeAnimationCompilation": "not_supported_in_v0.1",
        }

    def preview_patch(
        self, operations: list[dict[str, Any]], reason: str, patch_id: str = ""
    ) -> dict[str, Any]:
        path, project, _model_path, _model_bytes, _model = self._load_active()
        if not isinstance(operations, list) or not operations:
            raise ValueError("operations must be a non-empty array")
        parsed = []
        for item in operations:
            if not isinstance(item, dict):
                raise ValueError("each operation must be an object")
            op = PatchOperationType(item.get("op"))
            pointer = item.get("path")
            if not isinstance(pointer, str):
                raise ValueError("each operation requires a JSON Pointer path")
            if pointer not in _ALLOWED_PATCH_PATHS and not any(
                pointer == root or pointer.startswith(root + "/") for root in _ALLOWED_PATCH_ROOTS
            ):
                raise ValueError("patch path is outside the V0.1 MCP allowlist: {}".format(pointer))
            parsed.append(PatchOperation(
                op=op,
                path=pointer,
                value=item.get("value"),
                expected_value_hash=item.get("expectedValueHash"),
            ))
        project_id = "project-" + _slug(project["project"]["modId"])
        object_id = "entity-" + _slug(project["creature"]["id"])
        memory_project = InMemoryProject(
            project_id=project_id,
            revision=1,
            objects={object_id: project},
            object_revisions={object_id: 1},
        )

        def validate_candidate(snapshot):
            issues = []
            for candidate in snapshot.objects.values():
                try:
                    validate_project(dict(candidate), path)
                except Exception as exc:
                    issues.append(PatchIssue(
                        "v01_project_validation_failed",
                        str(exc),
                        "Correct the V0.1 project schema or model reference and request a new preview.",
                    ))
            return tuple(issues)

        engine = ProjectPatchEngine(schema_validator=validate_candidate)
        patch = ProjectPatch(
            patch_id=patch_id.strip() or "mcp-" + uuid.uuid4().hex,
            project_id=project_id,
            base_project_revision=1,
            target=PatchTarget(object_id=object_id, expected_revision=1),
            operations=tuple(parsed),
            reason=reason,
        )
        preview = engine.preview(memory_project, patch)
        if preview.status == PatchStatus.READY:
            preview_record = {
                "engine": engine,
                "memory_project": memory_project,
                "preview": preview,
                "path": path,
                "base_sha256": _sha256(path.read_bytes()),
                "object_id": object_id,
            }
            self._pending[preview.preview_id] = preview_record
        return {
            "status": preview.status.value,
            "previewId": preview.preview_id,
            "previewDigest": preview.preview_digest,
            "baseSha256": _sha256(path.read_bytes()),
            "approvalRequired": preview.approval_required,
            "diff": [
                {
                    "op": item.op,
                    "path": item.path,
                    "beforeExists": item.before_exists,
                    "before": item.before_value,
                    "afterExists": item.after_exists,
                    "after": item.after_value,
                }
                for item in preview.diff
            ],
            "issues": [
                {"code": item.code, "message": item.message, "suggestion": item.suggestion, "path": item.path}
                for item in preview.issues
            ],
        }

    def apply_patch(self, preview_id: str, confirm: bool) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "message": "Set confirm=true only after reviewing the exact preview diff."}
        pending = self._pending.get(preview_id)
        if pending is None:
            raise KeyError("preview not found or expired; create a fresh preview")
        path: Path = pending["path"]
        if _sha256(path.read_bytes()) != pending["base_sha256"]:
            self._pending.pop(preview_id, None)
            return {
                "status": "conflict",
                "reason": "project_changed_after_preview",
                "message": "The project file changed after preview; no write was made. Read it again and create a new preview.",
            }
        engine: ProjectPatchEngine = pending["engine"]
        preview = pending["preview"]
        memory_project: InMemoryProject = pending["memory_project"]
        approval = engine.approve(preview, approved_by="explicit-mcp-user-confirmation", approved=True)
        result = engine.apply(memory_project, preview, approval)
        if result.status != PatchStatus.APPLIED:
            return {
                "status": result.status.value,
                "issues": [
                    {"code": issue.code, "message": issue.message, "suggestion": issue.suggestion}
                    for issue in result.issues
                ],
            }
        candidate = dict(memory_project.read_object(pending["object_id"]))
        validate_project(candidate, path)
        backup = self._write_project(path, candidate, backup=True)
        self._pending.pop(preview_id, None)
        return {
            "status": "applied",
            "projectPath": self.relative_path(path),
            "projectSha256": _sha256(path.read_bytes()),
            "backup": backup,
            "readback": [
                {"path": item.path, "exists": item.exists, "actualValue": item.actual_value}
                for item in result.readback
            ],
        }

    def snapshot(self) -> dict[str, Any]:
        path, project, model_path, model_bytes, _model = self._load_active()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = self.root / ".studio-mcp" / "snapshots" / _slug(project["project"]["modId"]) / stamp
        folder.mkdir(parents=True, exist_ok=False)
        project_copy = folder / path.name
        model_relative = PurePosixPath(project["creature"]["model"]["file"])
        model_copy = folder / Path(*model_relative.parts)
        model_copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, project_copy)
        shutil.copyfile(model_path, model_copy)
        manifest = {
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "project": self.relative_path(project_copy),
            "projectSha256": _sha256(project_copy.read_bytes()),
            "model": self.relative_path(model_copy),
            "modelSha256": _sha256(model_bytes),
        }
        # The unified Project IR is the canonical home for all 42 domain object collections.
        # Retain the old sidecar only for snapshots made before the one-time migration.
        project_ir = path.parent / "studio.project.json"
        if project_ir.is_file():
            ir_copy = folder / "studio.project.json"
            shutil.copyfile(project_ir, ir_copy)
            manifest["projectIR"] = self.relative_path(ir_copy)
            manifest["projectIRSha256"] = _sha256(ir_copy.read_bytes())
        else:
            legacy_assets = path.parent / "project.assets.json"
            if legacy_assets.is_file():
                assets_copy = folder / "project.assets.json"
                shutil.copyfile(legacy_assets, assets_copy)
                manifest["legacyDomainAssets"] = self.relative_path(assets_copy)
                manifest["legacyDomainAssetsSha256"] = _sha256(assets_copy.read_bytes())
        plugin_registry = path.parent / "plugins.json"
        if plugin_registry.is_file():
            plugins_copy = folder / "plugins.json"
            shutil.copyfile(plugin_registry, plugins_copy)
            manifest["plugins"] = self.relative_path(plugins_copy)
            manifest["pluginsSha256"] = _sha256(plugins_copy.read_bytes())
        self._atomic_write(folder / "snapshot.json", _json_bytes(manifest))
        return {"status": "snapshotted", **manifest}

    def resource_import(self, source_path: str, destination_relative_path: str = "models/creature.bbmodel") -> dict[str, Any]:
        project_path, project, _old_model_path, _old_bytes, _old_model = self._load_active()
        source = self.resolve_path(source_path, must_exist=True)
        if source.suffix.lower() != ".bbmodel":
            raise ValueError("V0.1 resource import currently accepts Blockbench .bbmodel files only")
        model = import_bbmodel(source)
        if not destination_relative_path or "\\" in destination_relative_path or ":" in destination_relative_path:
            raise ValueError("destination path must be a safe relative POSIX path")
        relative = PurePosixPath(destination_relative_path)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            raise ValueError("destination path must remain inside the active project directory")
        destination = (project_path.parent / Path(*relative.parts)).resolve()
        if not destination.is_relative_to(project_path.parent.resolve()):
            raise ValueError("destination path escapes the active project directory")
        if destination.exists():
            raise FileExistsError("destination model already exists; refusing to overwrite")
        candidate = copy.deepcopy(project)
        candidate["creature"]["model"]["file"] = relative.as_posix()
        destination.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._atomic_write(destination, source.read_bytes())
            validate_project(candidate, project_path)
            backup = self._write_project(project_path, candidate, backup=True)
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return {
            "status": "imported_and_bound",
            "source": self.relative_path(source),
            "destination": self.relative_path(destination),
            "projectBackup": backup,
            "model": {
                "bones": len(model["bones"]),
                "cubes": sum(len(bone["cubes"]) for bone in model["bones"]),
                "textureSize": model["textureSize"],
            },
        }

    def resource_analyze(self, resource_path: str) -> dict[str, Any]:
        path = self.resolve_path(resource_path, must_exist=True)
        if path.suffix.lower() == ".bbmodel":
            model = import_bbmodel(path)
            return {
                "status": "analyzed",
                "kind": "blockbench_model",
                "path": self.relative_path(path),
                "formatVersion": model["formatVersion"],
                "bones": len(model["bones"]),
                "cubes": sum(len(bone["cubes"]) for bone in model["bones"]),
                "textureSize": model["textureSize"],
                "animations": len(model.get("animations", [])),
            }
        if path.suffix.lower() in {".zip", ".jar"}:
            archive = read_archive(path)
            extensions = Counter(Path(entry.path).suffix.lower() or "<none>" for entry in archive.entries)
            return {
                "status": "analyzed",
                "kind": "safe_archive",
                "path": self.relative_path(path),
                "entryCount": len(archive.entries),
                "uncompressedBytes": archive.total_size,
                "extensions": dict(extensions),
                "entries": [
                    {"path": entry.path, "bytes": entry.size, "sha256": _sha256(entry.data)}
                    for entry in archive.entries[:200]
                ],
                "truncated": len(archive.entries) > 200,
                "extracted": False,
            }
        raise ValueError("resource analysis accepts .bbmodel, .zip or .jar files")

    def _compilation(self):
        _path, project, model_path, model_bytes, model = self._load_active()
        compilation = compile_project(project, model, model_bytes)
        project_ir = DomainAssetStore(self)._load()
        domain_result = generate_domain_assets(project, project_ir)
        files = dict(compilation.files)

        language_path = "src/main/resources/assets/{}/lang/en_us.json".format(project["project"]["modId"])
        for relative, content in domain_result["files"].items():
            if relative == language_path and relative in files:
                base_language = files[relative]
                base_data = json.loads(base_language.decode("utf-8") if isinstance(base_language, bytes) else base_language)
                domain_data = json.loads(content)
                if not isinstance(base_data, dict) or not isinstance(domain_data, dict):
                    raise GenerationError("generated language resources must be JSON objects")
                files[relative] = json.dumps({**base_data, **domain_data}, ensure_ascii=False, indent=2) + "\n"
            elif relative in files and files[relative] != content:
                raise GenerationError("domain generator would overwrite an existing generated file: " + relative)
            else:
                files[relative] = content

        domain_java = "src/main/java/com/example/{}/ModDomainContent.java".format(project["project"]["modId"])
        if domain_java in files:
            main_path = "src/main/java/com/example/{}/ModMain.java".format(project["project"]["modId"])
            main_source = files.get(main_path)
            if not isinstance(main_source, str) or "ModItems.initialize();" not in main_source:
                raise GenerationError("cannot attach domain registrations to the V0.1 ModMain entrypoint")
            if "ModDomainContent.initialize();" not in main_source:
                files[main_path] = main_source.replace(
                    "ModItems.initialize();",
                    "ModItems.initialize();\n        ModDomainContent.initialize();",
                    1,
                )

        # Rebuild the generated-file manifest after merging domain sources and native data resources.
        files.pop("studio-build-manifest.json", None)
        build_manifest = {
            "schemaVersion": 1,
            "modId": project["project"]["modId"],
            "files": {
                relative: {
                    "bytes": len(content if isinstance(content, bytes) else content.encode("utf-8")),
                    "sha256": _sha256(content if isinstance(content, bytes) else content.encode("utf-8")),
                }
                for relative, content in sorted(files.items())
            },
        }
        files["studio-build-manifest.json"] = json.dumps(build_manifest, ensure_ascii=False, indent=2) + "\n"

        report = dict(compilation.report)
        report["fileCount"] = len(files)
        report["domainGeneration"] = domain_result["report"]
        compilation = CompilationResult(files=files, report=report)
        manifest = []
        for relative, content in sorted(files.items()):
            raw = content if isinstance(content, bytes) else content.encode("utf-8")
            manifest.append({"path": relative, "bytes": len(raw), "sha256": _sha256(raw)})
        return project, compilation, manifest

    def compile_project(self) -> dict[str, Any]:
        project, compilation, manifest = self._compilation()
        return {
            "status": "COMPILED",
            "report": compilation.report,
            "fileCount": len(manifest),
            "files": manifest,
            "project": project["project"],
        }

    def generate_project(self, output_path: str) -> dict[str, Any]:
        project_path = self._active_path()
        project = self._read_project(project_path)
        requested = output_path or "build/{}".format(project["project"]["modId"])
        raw_output = Path(requested).expanduser()
        unresolved = raw_output if raw_output.is_absolute() else self.root / raw_output
        if unresolved.is_symlink():
            raise ValueError("output_path must not be a symbolic link")
        output = self.resolve_path(requested)
        if output.exists() and (not output.is_dir() or any(output.iterdir())):
            raise FileExistsError("output path must be absent or an empty directory; refusing to overwrite")

        # Use the same merged compilation as preview, manifests and guarded Gradle builds.
        # Calling the legacy V0.1 generate() here would omit Project IR domain assets.
        current_project, compilation, manifest = self._compilation()
        if current_project["project"]["modId"] != project["project"]["modId"]:
            raise RuntimeError("active project changed while preparing generation")
        output.mkdir(parents=True, exist_ok=True)
        for relative, content in sorted(compilation.files.items()):
            relative_path = PurePosixPath(relative)
            if relative_path.is_absolute() or any(part in {"", ".", ".."} for part in relative_path.parts):
                raise GenerationError("compiler emitted an unsafe output path: " + relative)
            destination = output.joinpath(*relative_path.parts)
            resolved_destination = destination.resolve()
            if not resolved_destination.is_relative_to(output.resolve()):
                raise GenerationError("compiler output escapes the generated project: " + relative)
            raw = content if isinstance(content, bytes) else content.encode("utf-8")
            self._atomic_write(destination, raw)

        # Read every generated file back and compare it to the exact compiler bytes.
        mismatches = []
        for relative, content in compilation.files.items():
            candidate = output.joinpath(*PurePosixPath(relative).parts)
            expected = content if isinstance(content, bytes) else content.encode("utf-8")
            if not candidate.is_file() or _sha256(candidate.read_bytes()) != _sha256(expected):
                mismatches.append(relative)
        if mismatches:
            raise RuntimeError("generated project read-back mismatch: " + ", ".join(mismatches[:20]))
        return {
            **compilation.report,
            "status": "GENERATED",
            "output": self.relative_path(output),
            "generatedFileCount": len(manifest),
            "gradleBuild": "NOT_RUN",
            "gameRuntime": "NOT_RUN",
        }

    def export_diff(self, output_path: str) -> dict[str, Any]:
        _project, compilation, _manifest = self._compilation()
        output = self.resolve_path(output_path, must_exist=True)
        if not output.is_dir():
            raise ValueError("output_path must be a generated project directory")
        expected = compilation.files
        actual_paths = set()
        for path in output.rglob("*"):
            if not path.is_file():
                continue
            relative = path.relative_to(output).as_posix()
            if any(part in {".gradle", "build"} for part in Path(relative).parts):
                continue
            actual_paths.add(relative)
        expected_paths = set(expected)
        missing = sorted(expected_paths - actual_paths)
        extra = sorted(actual_paths - expected_paths)
        changed = []
        for relative in sorted(expected_paths & actual_paths):
            path = (output / relative).resolve()
            if not path.is_relative_to(output.resolve()):
                raise ValueError("generated output contains a path escaping its root")
            wanted = expected[relative]
            wanted_bytes = wanted if isinstance(wanted, bytes) else wanted.encode("utf-8")
            if _sha256(path.read_bytes()) != _sha256(wanted_bytes):
                changed.append(relative)
        return {
            "status": "MATCH" if not missing and not extra and not changed else "DIFF",
            "missing": missing,
            "extra": extra,
            "modified": changed,
            "expectedFileCount": len(expected_paths),
            "actualFileCount": len(actual_paths),
        }

    def gradle_build(self, output_path: str) -> dict[str, Any]:
        _project, compilation, _manifest = self._compilation()
        output = self.resolve_path(output_path, must_exist=True)
        if not output.is_dir() or not (output / "build.gradle").is_file():
            raise ValueError("output_path must be a generated Gradle project")
        mismatches = []
        for relative, wanted in compilation.files.items():
            candidate = (output / relative).resolve()
            if not candidate.is_relative_to(output.resolve()) or not candidate.is_file():
                mismatches.append(relative)
                continue
            wanted_bytes = wanted if isinstance(wanted, bytes) else wanted.encode("utf-8")
            if _sha256(candidate.read_bytes()) != _sha256(wanted_bytes):
                mismatches.append(relative)
        if mismatches:
            return {
                "status": "blocked",
                "reason": "generated_sources_modified",
                "modifiedFiles": mismatches[:100],
                "message": "Build is restricted to files that still match the deterministic V0.1 compiler output.",
            }
        gradle = shutil.which("gradle")
        if not gradle:
            return {"status": "blocked", "reason": "gradle_not_found", "message": "Install Gradle 9.5.1 and ensure it is on PATH."}
        java = shutil.which("java")
        if not java:
            return {"status": "blocked", "reason": "java_not_found", "message": "Install JDK 25 and ensure java is on PATH."}
        try:
            gradle_version = subprocess.run(
                [gradle, "--version"], capture_output=True, text=True, timeout=30, check=False
            )
            gradle_text = (gradle_version.stdout or "") + "\n" + (gradle_version.stderr or "")
            gradle_match = re.search(r"Gradle\s+(\d+)\.(\d+)\.(\d+)", gradle_text)
            if gradle_version.returncode != 0 or not gradle_match:
                return {"status": "blocked", "reason": "gradle_version_unreadable", "message": gradle_text[-2000:]}
            if tuple(int(part) for part in gradle_match.groups()) < (9, 5, 1):
                return {"status": "blocked", "reason": "gradle_too_old", "required": "9.5.1+", "found": gradle_match.group(0)}
            java_version = subprocess.run(
                [java, "-version"], capture_output=True, text=True, timeout=30, check=False
            )
            java_text = (java_version.stdout or "") + "\n" + (java_version.stderr or "")
            java_match = re.search(r'version\s+"(\d+)', java_text)
            if java_version.returncode != 0 or not java_match or int(java_match.group(1)) < 25:
                return {"status": "blocked", "reason": "jdk_too_old", "required": "25+", "found": java_text[-2000:]}
            result = subprocess.run(
                [gradle, "--no-daemon", "--console=plain", "build"],
                cwd=output,
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
            log = (result.stdout or "") + "\n" + (result.stderr or "")
            jars = [
                self.relative_path(path)
                for path in (output / "build" / "libs").glob("*.jar")
                if path.is_file()
            ]
            return {
                "status": "built" if result.returncode == 0 else "build_failed",
                "returnCode": result.returncode,
                "output": log[-8000:],
                "jars": jars,
            }
        except subprocess.TimeoutExpired as exc:
            output_text = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return {"status": "timeout", "timeoutSeconds": 900, "output": output_text[-8000:]}

    def dependency_graph(self) -> dict[str, Any]:
        path, project, model_path, _model_bytes, model = self._load_active()
        creature = project["creature"]
        project_node = "project:" + project["project"]["modId"]
        entity_node = "entity:" + creature["id"]
        model_node = "model:" + self.relative_path(model_path)
        nodes = [
            {"id": project_node, "kind": "project", "name": project["project"]["name"]},
            {"id": entity_node, "kind": "entity", "name": creature["displayName"]},
            {"id": model_node, "kind": "blockbench_model", "name": model_path.name},
            {"id": "texture:" + model_node, "kind": "texture", "name": model["texture"]["name"]},
        ]
        edges = [
            {"from": project_node, "to": entity_node, "type": "owns"},
            {"from": entity_node, "to": model_node, "type": "uses_model"},
            {"from": model_node, "to": "texture:" + model_node, "type": "contains"},
        ]
        if "behavior_graph" in project:
            nodes.append({"id": "behavior-graph:" + creature["id"], "kind": "behavior_graph"})
            edges.append({"from": entity_node, "to": "behavior-graph:" + creature["id"], "type": "uses_behavior"})
        if "state_machine" in project:
            nodes.append({"id": "state-machine:" + creature["id"], "kind": "state_machine"})
            edges.append({"from": entity_node, "to": "state-machine:" + creature["id"], "type": "uses_state_machine"})
        return {"scope": "declared V0.1 project dependencies only", "projectPath": self.relative_path(path), "nodes": nodes, "edges": edges}

    def config_template(self) -> dict[str, Any]:
        _path, project, _model_path, _model_bytes, _model = self._load_active()
        return {
            "target": project["target"],
            "toolchain": {
                "python": "3.12+",
                "java": "25",
                "gradle": "9.5.1",
                "mcpSdk": "2.3.0",
            },
            "supportedRenderBackends": ["vanilla", "geckolib"],
            "note": "Minecraft 26.2 / Fabric is the only V0.1 target. Versions are validated against the project schema.",
        }

    def asset_manifest(self) -> dict[str, Any]:
        _project, compilation, manifest = self._compilation()
        return {"status": "COMPILED", "report": compilation.report, "fileCount": len(manifest), "files": manifest}
