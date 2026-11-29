"""In-memory module registry and capability lookup."""

from __future__ import annotations

import re
from typing import Dict, Optional, Sequence, Tuple

from .constants import CORE_MODULE_IDS
from .models import CapabilityManifest, ProjectType
from .module_models import ModuleManifest, validate_module_manifest


class ModuleRegistryError(ValueError):
    """Raised for invalid or duplicate module registrations."""


def _version_key(version: str) -> tuple:
    """Return a SemVer precedence key, with a stable tie-break for build metadata."""
    match = re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?",
        version,
    )
    if not match:
        raise ModuleRegistryError("invalid semantic version: {}".format(version))

    prerelease = match.group(4)
    prerelease_key = ()
    if prerelease is not None:
        identifiers = []
        for identifier in prerelease.split("."):
            if identifier.isdigit():
                identifiers.append((0, int(identifier)))
            else:
                identifiers.append((1, identifier))
        prerelease_key = tuple(identifiers)

    # A release outranks every prerelease. Numeric prerelease identifiers
    # compare numerically (rc.10 > rc.2), not lexicographically.
    # Build metadata does not affect SemVer precedence; the original string
    # provides deterministic ordering when precedence is otherwise equal.
    return (
        int(match.group(1)),
        int(match.group(2)),
        int(match.group(3)),
        1 if prerelease is None else 0,
        prerelease_key,
        version,
    )


def _normalise_trigger(value: str) -> str:
    return value.strip().casefold()


class ModuleRegistry:
    """Stores immutable manifests; it does not import or execute module code."""

    def __init__(self) -> None:
        self._manifests: Dict[Tuple[str, str], ModuleManifest] = {}

    def register(self, manifest: CapabilityManifest) -> ModuleManifest:
        if isinstance(manifest, ModuleManifest):
            normalized = manifest
        elif isinstance(manifest, CapabilityManifest):
            normalized = ModuleManifest(
                module_id=manifest.module_id,
                version=manifest.version,
                domain=manifest.domain,
                project_types=manifest.project_types,
                object_kinds=manifest.object_kinds,
                capabilities=manifest.capabilities,
                input_schema=manifest.input_schema,
                output_schema=manifest.output_schema,
                risk=manifest.risk,
                approval=manifest.approval,
                validators=manifest.validators,
                cost=manifest.cost,
            )
        else:
            raise TypeError("register expects a CapabilityManifest or ModuleManifest")

        if normalized.module_id in CORE_MODULE_IDS:
            raise ModuleRegistryError(
                "moduleId {} is reserved for the always-resident core".format(
                    normalized.module_id
                )
            )
        try:
            validate_module_manifest(normalized)
        except (TypeError, ValueError) as exc:
            raise ModuleRegistryError(str(exc)) from exc

        key = (normalized.module_id, normalized.version)
        if key in self._manifests:
            raise ModuleRegistryError(
                "module version already registered: {}@{}".format(*key)
            )
        self._manifests[key] = normalized
        return normalized

    def get(self, module_id: str, version: Optional[str] = None) -> Optional[ModuleManifest]:
        if version is not None:
            return self._manifests.get((module_id, version))
        versions = self.versions(module_id)
        if not versions:
            return None
        return versions[-1]

    def versions(self, module_id: str) -> Tuple[ModuleManifest, ...]:
        values = [
            manifest
            for (registered_id, _), manifest in self._manifests.items()
            if registered_id == module_id
        ]
        return tuple(sorted(values, key=lambda item: _version_key(item.version)))

    def list(self) -> Tuple[ModuleManifest, ...]:
        return tuple(
            sorted(
                self._manifests.values(),
                key=lambda item: (item.module_id, _version_key(item.version)),
            )
        )

    def find_providers(self, capability_id: str) -> Tuple[ModuleManifest, ...]:
        return tuple(
            manifest
            for manifest in self.list()
            if capability_id in manifest.capabilities
        )

    def query(
        self,
        project_type: Optional[ProjectType] = None,
        object_kind: Optional[str] = None,
        triggers: Sequence[str] = (),
    ) -> Tuple[ModuleManifest, ...]:
        requested_triggers = {
            _normalise_trigger(item) for item in triggers if item and item.strip()
        }
        matches = []
        for manifest in self.list():
            if project_type is not None and project_type not in manifest.project_types:
                continue
            if object_kind is not None and object_kind not in manifest.object_kinds:
                continue
            module_triggers = {
                _normalise_trigger(item) for item in manifest.triggers
            }
            # An empty trigger list means the module is generic, not ineligible.
            if (
                requested_triggers
                and module_triggers
                and not requested_triggers.intersection(module_triggers)
            ):
                continue
            matches.append(manifest)
        return tuple(matches)


class CapabilityRegistry(ModuleRegistry):
    """Always-resident core facade for capability and module-manifest lookup."""
