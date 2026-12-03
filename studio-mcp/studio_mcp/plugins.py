from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

from .domain_assets import DOMAIN_KINDS


PLUGIN_ID = re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")
ALLOWED_PERMISSIONS = {
    "project.read", "project.patch", "asset.read", "asset.write",
    "resource.import", "build.request", "runtime.observe", "runtime.control",
}
FORBIDDEN_KEYS = {"code", "script", "javascript", "python", "shell", "java", "command"}
MAX_PLUGIN_BYTES = 512 * 1024


class PluginRegistry:
    """Data-only extension registry. Plugin payloads are metadata, never executable code."""

    def __init__(self, workspace: Any):
        self.workspace = workspace
        self._lock = threading.RLock()

    def _path(self) -> Path:
        return self.workspace._active_path().parent / "plugins.json"

    def _load(self) -> dict[str, Any]:
        path = self._path()
        if not path.exists():
            return {"schemaVersion": "1.0.0", "revision": 0, "plugins": []}
        raw = path.read_bytes()
        if len(raw) > MAX_PLUGIN_BYTES:
            raise ValueError("plugins.json exceeds the 512 KiB limit")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("plugins.json is not valid UTF-8 JSON") from exc
        if data.get("schemaVersion") != "1.0.0" or not isinstance(data.get("plugins"), list):
            raise ValueError("unsupported plugin registry schema")
        return data

    def _reject_executable_payload(self, value: Any, path: str = "$") -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if str(key).casefold() in FORBIDDEN_KEYS:
                    raise ValueError("executable plugin field is forbidden: " + path + "." + str(key))
                self._reject_executable_payload(child, path + "." + str(key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                self._reject_executable_payload(child, "{}[{}]".format(path, index))
        elif isinstance(value, str) and len(value) > 4096:
            raise ValueError("plugin metadata string exceeds 4096 characters")

    def validate_manifest(self, manifest: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(manifest, dict):
            raise ValueError("plugin manifest must be an object")
        allowed_fields = {
            "pluginId", "version", "name", "description", "author",
            "apiVersion", "domains", "capabilities", "permissions",
            "dependencies", "compatibility",
        }
        unknown_fields = set(manifest) - allowed_fields
        if unknown_fields:
            raise ValueError("unknown plugin manifest fields: " + ", ".join(sorted(map(str, unknown_fields))))
        self._reject_executable_payload(manifest)
        plugin_id = manifest.get("pluginId")
        version = manifest.get("version")
        if not isinstance(plugin_id, str) or not PLUGIN_ID.fullmatch(plugin_id):
            raise ValueError("pluginId is invalid")
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ValueError("plugin version must be SemVer")
        if not isinstance(manifest.get("name"), str) or not manifest["name"].strip() or len(manifest["name"]) > 120:
            raise ValueError("plugin name must contain 1-120 characters")
        api_version = manifest.get("apiVersion", "1.0")
        if not isinstance(api_version, str) or not re.fullmatch(r"[0-9]+[.][0-9]+", api_version):
            raise ValueError("plugin apiVersion must be major.minor")
        domains = manifest.get("domains", [])
        if not isinstance(domains, list) or any(domain not in DOMAIN_KINDS for domain in domains):
            raise ValueError("plugin contains unknown domain declarations")
        capabilities = manifest.get("capabilities", [])
        if not isinstance(capabilities, list) or any(not isinstance(item, str) or len(item) > 128 for item in capabilities):
            raise ValueError("plugin capabilities must be bounded strings")
        permissions = manifest.get("permissions", [])
        if not isinstance(permissions, list) or any(item not in ALLOWED_PERMISSIONS for item in permissions):
            raise ValueError("plugin requests an unknown permission")
        dependencies = manifest.get("dependencies", [])
        if not isinstance(dependencies, list):
            raise ValueError("plugin dependencies must be an array")
        normalized_dependencies = []
        seen_dependencies = set()
        for dependency in dependencies:
            if not isinstance(dependency, dict) or set(dependency) - {"pluginId", "version"}:
                raise ValueError("plugin dependencies may contain only pluginId and version")
            dependency_id = dependency.get("pluginId")
            dependency_version = dependency.get("version")
            if not isinstance(dependency_id, str) or not PLUGIN_ID.fullmatch(dependency_id):
                raise ValueError("plugin dependency pluginId is invalid")
            if dependency_id == plugin_id or dependency_id in seen_dependencies:
                raise ValueError("plugin dependencies must be unique and cannot depend on themselves")
            if dependency_version is not None and (
                not isinstance(dependency_version, str)
                or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", dependency_version)
            ):
                raise ValueError("plugin dependency version must be SemVer")
            seen_dependencies.add(dependency_id)
            normalized_dependencies.append({"pluginId": dependency_id, **({"version": dependency_version} if dependency_version else {})})
        compatibility = manifest.get("compatibility", {})
        if not isinstance(compatibility, dict):
            raise ValueError("plugin compatibility must be an object")
        return {
            "pluginId": plugin_id,
            "version": version,
            "name": manifest["name"].strip()[:120],
            "description": str(manifest.get("description", ""))[:1000],
            "author": str(manifest.get("author", ""))[:120],
            "apiVersion": api_version,
            "domains": sorted(set(domains)),
            "capabilities": sorted(set(capabilities)),
            "permissions": sorted(set(permissions)),
            "dependencies": normalized_dependencies,
            "compatibility": copy.deepcopy(compatibility),
            "enabled": False,
            "grantedPermissions": [],
            "source": {"type": "data_only_manifest", "sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()},
        }

    def _save(self, data: dict[str, Any]) -> None:
        data["revision"] = int(data.get("revision", 0)) + 1
        raw = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        if len(raw) > MAX_PLUGIN_BYTES:
            raise ValueError("plugin registry exceeds the 512 KiB limit")
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".mms-plugins-", suffix=".tmp", dir=path.parent)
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

    def list_plugins(self) -> dict[str, Any]:
        data = self._load()
        return {"status": "ok", "revision": data["revision"], "count": len(data["plugins"]), "plugins": copy.deepcopy(data["plugins"])}

    def install(self, manifest: dict[str, Any], confirm: bool = False) -> dict[str, Any]:
        normalized = self.validate_manifest(manifest)
        if confirm is not True:
            return {"status": "approval_required", "manifest": normalized, "requestedPermissions": normalized["permissions"]}
        with self._lock:
            data = self._load()
            existing = next((p for p in data["plugins"] if p["pluginId"] == normalized["pluginId"]), None)
            if existing:
                return {"status": "conflict", "reason": "plugin_id_already_installed", "pluginId": normalized["pluginId"]}
            missing = [
                dependency["pluginId"]
                for dependency in normalized["dependencies"]
                if not any(
                    installed["pluginId"] == dependency["pluginId"]
                    and installed["enabled"]
                    and (dependency.get("version") is None or installed["version"] == dependency["version"])
                    for installed in data["plugins"]
                )
            ]
            if missing:
                return {"status": "blocked", "reason": "missing_plugin_dependencies", "dependencies": missing}
            data["plugins"].append(normalized)
            self._save(data)
            return {"status": "installed_disabled", "plugin": normalized, "revision": data["revision"]}

    def set_enabled(self, plugin_id: str, enabled: bool, permissions: list[str] | None = None, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "pluginId": plugin_id, "enabled": enabled, "permissions": permissions or []}
        with self._lock:
            data = self._load()
            plugin = next((p for p in data["plugins"] if p["pluginId"] == plugin_id), None)
            if plugin is None:
                return {"status": "not_found", "pluginId": plugin_id}
            if enabled:
                requested = set(plugin["permissions"])
                granted = set(permissions or [])
                if not granted.issubset(requested) or not granted.issubset(ALLOWED_PERMISSIONS):
                    return {"status": "denied", "reason": "permission_not_declared_or_not_allowlisted"}
                missing = [
                    dependency["pluginId"]
                    for dependency in plugin["dependencies"]
                    if not any(
                        installed["pluginId"] == dependency["pluginId"]
                        and installed["enabled"]
                        and (dependency.get("version") is None or installed["version"] == dependency["version"])
                        for installed in data["plugins"]
                    )
                ]
                if missing:
                    return {"status": "blocked", "reason": "missing_or_disabled_dependencies", "dependencies": missing}
                plugin["grantedPermissions"] = sorted(granted)
                plugin["enabled"] = True
            else:
                dependents = [
                    installed["pluginId"]
                    for installed in data["plugins"]
                    if installed["pluginId"] != plugin_id
                    and installed["enabled"]
                    and any(dependency.get("pluginId") == plugin_id for dependency in installed["dependencies"])
                ]
                if dependents:
                    return {"status": "blocked", "reason": "enabled_dependents_require_plugin", "dependents": dependents}
                plugin["enabled"] = False
                plugin["grantedPermissions"] = []
            self._save(data)
            return {"status": "enabled" if enabled else "disabled", "plugin": copy.deepcopy(plugin), "revision": data["revision"]}

    def uninstall(self, plugin_id: str, confirm: bool = False) -> dict[str, Any]:
        if confirm is not True:
            return {"status": "approval_required", "pluginId": plugin_id}
        with self._lock:
            data = self._load()
            dependents = [p["pluginId"] for p in data["plugins"] if p["pluginId"] != plugin_id and any(d.get("pluginId") == plugin_id for d in p["dependencies"])]
            if dependents:
                return {"status": "blocked", "reason": "plugin_has_dependents", "dependents": dependents}
            before = len(data["plugins"])
            data["plugins"] = [p for p in data["plugins"] if p["pluginId"] != plugin_id]
            if len(data["plugins"]) == before:
                return {"status": "not_found", "pluginId": plugin_id}
            self._save(data)
            return {"status": "uninstalled", "pluginId": plugin_id, "revision": data["revision"]}

    def capability_preview(self, plugin_id: str) -> dict[str, Any]:
        data = self._load()
        plugin = next((p for p in data["plugins"] if p["pluginId"] == plugin_id), None)
        if plugin is None:
            return {"status": "not_found", "pluginId": plugin_id}
        return {
            "status": "preview",
            "pluginId": plugin_id,
            "enabled": plugin["enabled"],
            "declaredCapabilities": plugin["capabilities"],
            "declaredPermissions": plugin["permissions"],
            "grantedPermissions": plugin["grantedPermissions"],
            "execution": "disabled_data_only",
            "note": "This SDK registers metadata and permission contracts only. It does not import or execute plugin code.",
        }
