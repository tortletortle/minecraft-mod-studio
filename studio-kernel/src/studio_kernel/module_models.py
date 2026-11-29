"""Versioned module-manifest extension built on Task Card 1 contracts."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Mapping, Optional, Tuple

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .models import CapabilityManifest, validate_identifier, validate_semver
from .serialization import capability_manifest_to_dict, capability_manifest_from_dict


@dataclass(frozen=True)
class ModuleDependency:
    """An exact, reproducible dependency on one module version."""

    module_id: str
    version: str

    def __post_init__(self) -> None:
        validate_identifier(self.module_id, "dependency.moduleId")
        validate_semver(self.version, "dependency.version")


@dataclass(frozen=True)
class ModuleManifest(CapabilityManifest):
    """Capability manifest plus module-routing and dependency metadata.

    The original CapabilityManifest remains unchanged. This additive extension
    keeps Task Card 1 payloads backward compatible while giving the resolver
    explicit triggers, pinned dependencies, and conflicts.
    """

    description: Optional[str] = None
    triggers: Tuple[str, ...] = field(default_factory=tuple)
    dependencies: Tuple[ModuleDependency, ...] = field(default_factory=tuple)
    conflicts: Tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.description is not None and (
            not isinstance(self.description, str) or not self.description.strip()
        ):
            raise ValueError("description must be a non-empty string when provided")
        if any(not isinstance(item, str) or not item.strip() for item in self.triggers):
            raise ValueError("triggers must contain non-empty strings")
        if len(set(self.triggers)) != len(self.triggers):
            raise ValueError("triggers must be unique")
        if any(not isinstance(item, ModuleDependency) for item in self.dependencies):
            raise ValueError("dependencies must contain ModuleDependency values")
        dependency_ids = [item.module_id for item in self.dependencies]
        if len(set(dependency_ids)) != len(dependency_ids):
            raise ValueError("a module cannot declare the same dependency more than once")
        for module_id in self.conflicts:
            validate_identifier(module_id, "conflicts[]")
        if len(set(self.conflicts)) != len(self.conflicts):
            raise ValueError("conflicts must be unique")
        if self.module_id in self.conflicts:
            raise ValueError("a module cannot conflict with itself")


def _as_module_manifest(value: CapabilityManifest) -> ModuleManifest:
    if isinstance(value, ModuleManifest):
        return value
    if not isinstance(value, CapabilityManifest):
        raise TypeError("expected CapabilityManifest or ModuleManifest")
    return ModuleManifest(
        module_id=value.module_id,
        version=value.version,
        domain=value.domain,
        project_types=value.project_types,
        object_kinds=value.object_kinds,
        capabilities=value.capabilities,
        input_schema=value.input_schema,
        output_schema=value.output_schema,
        risk=value.risk,
        approval=value.approval,
        validators=value.validators,
        cost=value.cost,
    )


def module_manifest_to_dict(value: CapabilityManifest) -> dict:
    manifest = _as_module_manifest(value)
    payload = capability_manifest_to_dict(manifest)
    if manifest.description is not None:
        payload["description"] = manifest.description
    payload["triggers"] = list(manifest.triggers)
    payload["dependencies"] = [
        {"moduleId": item.module_id, "version": item.version}
        for item in manifest.dependencies
    ]
    payload["conflicts"] = list(manifest.conflicts)
    return payload


def _load_module_schema() -> Mapping[str, Any]:
    schema_path = resources.files("studio_kernel").joinpath(
        "schemas", "module_manifest.schema.json"
    )
    return json.loads(schema_path.read_text(encoding="utf-8"))


def validate_module_manifest(value: Any) -> Mapping[str, Any]:
    if isinstance(value, CapabilityManifest):
        payload = module_manifest_to_dict(value)
    elif isinstance(value, Mapping):
        payload = dict(value)
    else:
        raise TypeError("expected a ModuleManifest or mapping")

    schema = _load_module_schema()
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("module manifest schema is invalid: {}".format(exc.message)) from exc

    errors = sorted(
        Draft202012Validator(schema).iter_errors(payload),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        details = []
        for error in errors:
            path = "/" + "/".join(str(part) for part in error.absolute_path)
            details.append("{}: {}".format(path, error.message))
        raise ValueError("module manifest validation failed: {}".format("; ".join(details)))

    for field_name in ("inputSchema", "outputSchema"):
        try:
            Draft202012Validator.check_schema(payload[field_name])
        except SchemaError as exc:
            raise ValueError(
                "{} is not a valid Draft 2020-12 JSON Schema: {}".format(
                    field_name, exc.message
                )
            ) from exc
    return payload


def module_manifest_from_dict(payload: Mapping[str, Any]) -> ModuleManifest:
    validate_module_manifest(payload)
    base_keys = (
        "moduleId",
        "version",
        "domain",
        "projectTypes",
        "objectKinds",
        "capabilities",
        "inputSchema",
        "outputSchema",
        "risk",
        "approval",
        "validators",
        "cost",
    )
    base = capability_manifest_from_dict({key: payload[key] for key in base_keys})
    return ModuleManifest(
        module_id=base.module_id,
        version=base.version,
        domain=base.domain,
        project_types=base.project_types,
        object_kinds=base.object_kinds,
        capabilities=base.capabilities,
        input_schema=base.input_schema,
        output_schema=base.output_schema,
        risk=base.risk,
        approval=base.approval,
        validators=base.validators,
        cost=base.cost,
        description=payload.get("description"),
        triggers=tuple(payload["triggers"]),
        dependencies=tuple(
            ModuleDependency(item["moduleId"], item["version"])
            for item in payload["dependencies"]
        ),
        conflicts=tuple(payload["conflicts"]),
    )
