"""JSON Schema and semantic validation for Studio Kernel contracts."""

from __future__ import annotations

import json
from importlib import resources
from typing import Any, Mapping, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .models import (
    CapabilityCall,
    CapabilityManifest,
    CapabilityResult,
    ObjectRegistry,
    ObjectRelation,
    ProjectObject,
    validate_object_id as _validate_object_id,
)


class ContractValidationError(ValueError):
    """Raised when a payload does not satisfy a Studio Kernel contract."""


def load_schema(schema_name: str) -> Mapping[str, Any]:
    """Load a bundled JSON Schema by its stable contract name."""
    allowed = {
        "project_object",
        "object_relation",
        "capability_manifest",
        "capability_call",
        "capability_result",
    }
    if schema_name not in allowed:
        raise ValueError("unknown schema: {}".format(schema_name))
    schema_path = resources.files("studio_kernel").joinpath(
        "schemas", schema_name + ".schema.json"
    )
    return json.loads(schema_path.read_text(encoding="utf-8"))


def _payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        return dict(value)
    from .serialization import to_dict

    try:
        return to_dict(value)
    except TypeError as exc:
        raise TypeError("expected a contract model or mapping") from exc


def _validate(schema_name: str, value: Any) -> Mapping[str, Any]:
    payload = _payload(value)
    schema = load_schema(schema_name)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ContractValidationError(
            "bundled {} schema is invalid: {}".format(schema_name, exc.message)
        ) from exc

    errors = sorted(
        Draft202012Validator(schema).iter_errors(payload),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        messages = []
        for error in errors:
            path = "/" + "/".join(str(part) for part in error.absolute_path)
            messages.append("{}: {}".format(path, error.message))
        raise ContractValidationError(
            "{} validation failed: {}".format(schema_name, "; ".join(messages))
        )
    return payload


def validate_object_id(value: str) -> str:
    try:
        _validate_object_id(value)
    except ValueError as exc:
        raise ContractValidationError(str(exc)) from exc
    return value


def validate_project_object(value: Any) -> Mapping[str, Any]:
    return _validate("project_object", value)


def validate_object_relation(value: Any) -> Mapping[str, Any]:
    return _validate("object_relation", value)


def validate_object_registry(value: Any) -> ObjectRegistry:
    from .serialization import object_registry_from_dict

    payload = _payload(value)
    project_id = validate_object_id(payload.get("projectId"))
    objects = payload.get("objects")
    relations = payload.get("relations", [])
    if not isinstance(objects, list):
        raise ContractValidationError("object registry objects must be an array")
    if not isinstance(relations, list):
        raise ContractValidationError("object registry relations must be an array")

    seen = set()
    for index, obj in enumerate(objects):
        try:
            validate_project_object(obj)
        except ContractValidationError as exc:
            raise ContractValidationError("objects[{}]: {}".format(index, exc)) from exc
        if obj["projectId"] != project_id:
            raise ContractValidationError(
                "objects[{}].projectId must match registry projectId".format(index)
            )
        object_id = obj["objectId"]
        if object_id in seen:
            raise ContractValidationError("duplicate objectId in project: {}".format(object_id))
        seen.add(object_id)

    for index, relation in enumerate(relations):
        try:
            validate_object_relation(relation)
        except ContractValidationError as exc:
            raise ContractValidationError("relations[{}]: {}".format(index, exc)) from exc
        if relation["sourceObjectId"] not in seen or relation["targetObjectId"] not in seen:
            raise ContractValidationError(
                "relations[{}] must reference objects in the same project".format(index)
            )

    return object_registry_from_dict(payload, validate=False)


def validate_capability_manifest(value: Any) -> Mapping[str, Any]:
    payload = _validate("capability_manifest", value)
    for field_name in ("inputSchema", "outputSchema"):
        try:
            Draft202012Validator.check_schema(payload[field_name])
        except SchemaError as exc:
            raise ContractValidationError(
                "{} is not a valid Draft 2020-12 JSON Schema: {}".format(
                    field_name, exc.message
                )
            ) from exc
    return payload


def validate_capability_call(
    value: Any, manifest: Optional[CapabilityManifest] = None
) -> Mapping[str, Any]:
    payload = _validate("capability_call", value)
    if manifest is not None:
        manifest_payload = validate_capability_manifest(manifest)
        if payload["capabilityId"] not in manifest_payload["capabilities"]:
            raise ContractValidationError(
                "capabilityId is not declared by the supplied manifest"
            )
        if payload["version"] != manifest_payload["version"]:
            raise ContractValidationError("capability version does not match manifest version")
        if payload["target"]["kind"] not in manifest_payload["objectKinds"]:
            raise ContractValidationError("target kind is not supported by the supplied manifest")
        input_errors = sorted(
            Draft202012Validator(manifest_payload["inputSchema"]).iter_errors(
                payload["input"]
            ),
            key=lambda error: (list(map(str, error.absolute_path)), error.message),
        )
        if input_errors:
            details = "; ".join(error.message for error in input_errors)
            raise ContractValidationError("capability input does not match inputSchema: {}".format(details))
    return payload


def validate_capability_result(value: Any) -> Mapping[str, Any]:
    return _validate("capability_result", value)


def validate_model(value: Any) -> None:
    """Validate a supported model, including registry-level uniqueness rules."""
    if isinstance(value, ProjectObject):
        validate_project_object(value)
    elif isinstance(value, ObjectRelation):
        validate_object_relation(value)
    elif isinstance(value, ObjectRegistry):
        validate_object_registry(value)
    elif isinstance(value, CapabilityManifest):
        validate_capability_manifest(value)
    elif isinstance(value, CapabilityCall):
        validate_capability_call(value)
    elif isinstance(value, CapabilityResult):
        validate_capability_result(value)
    else:
        raise TypeError("unsupported Studio Kernel model: {}".format(type(value).__name__))
