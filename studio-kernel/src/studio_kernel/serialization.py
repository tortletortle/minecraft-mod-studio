"""JSON serialization and typed deserialization for Studio Kernel contracts."""

from __future__ import annotations

import json
from typing import Any, Type, TypeVar

from .models import (
    CapabilityCall,
    CapabilityCost,
    CapabilityManifest,
    CapabilityResult,
    CapabilityStatus,
    ContextClass,
    Diagnostic,
    ObjectReference,
    ObjectRegistry,
    ObjectRelation,
    ObjectRelationType,
    ObjectSource,
    ObjectSourceType,
    ProjectObject,
    ProjectIR,
    ProjectType,
)
from .validation import (
    validate_capability_call,
    validate_capability_manifest,
    validate_capability_result,
    validate_model,
    validate_object_registry,
    validate_object_relation,
    validate_project_object,
)


T = TypeVar("T")


def object_source_to_dict(source: ObjectSource) -> dict:
    result = {"type": source.source_type.value}
    if source.reference is not None:
        result["reference"] = source.reference
    return result


def project_object_to_dict(obj: ProjectObject) -> dict:
    result = {
        "objectId": obj.object_id,
        "projectId": obj.project_id,
        "kind": obj.kind,
        "schemaVersion": obj.schema_version,
        "objectRevision": obj.object_revision,
        "source": object_source_to_dict(obj.source),
        "localizedName": dict(obj.localized_name),
        "properties": dict(obj.properties),
    }
    if obj.created_at is not None:
        result["createdAt"] = obj.created_at
    if obj.updated_at is not None:
        result["updatedAt"] = obj.updated_at
    return result


def object_relation_to_dict(relation: ObjectRelation) -> dict:
    return {
        "sourceObjectId": relation.source_object_id,
        "targetObjectId": relation.target_object_id,
        "relationType": relation.relation_type.value,
    }


def object_reference_to_dict(reference: ObjectReference) -> dict:
    result = {"objectId": reference.object_id, "kind": reference.kind}
    if reference.expected_revision is not None:
        result["expectedRevision"] = reference.expected_revision
    return result


def object_registry_to_dict(registry: ObjectRegistry) -> dict:
    return {
        "projectId": registry.project_id,
        "objects": [project_object_to_dict(obj) for obj in registry.objects],
        "relations": [object_relation_to_dict(relation) for relation in registry.relations],
    }


def capability_manifest_to_dict(manifest: CapabilityManifest) -> dict:
    return {
        "moduleId": manifest.module_id,
        "version": manifest.version,
        "domain": manifest.domain,
        "projectTypes": [item.value for item in manifest.project_types],
        "objectKinds": list(manifest.object_kinds),
        "capabilities": list(manifest.capabilities),
        "inputSchema": dict(manifest.input_schema),
        "outputSchema": dict(manifest.output_schema),
        "risk": manifest.risk,
        "approval": manifest.approval,
        "validators": list(manifest.validators),
        "cost": {
            "contextClass": manifest.cost.context_class.value,
            "estimatedToolCalls": manifest.cost.estimated_tool_calls,
        },
    }


def capability_call_to_dict(call: CapabilityCall) -> dict:
    return {
        "protocolVersion": call.protocol_version,
        "taskId": call.task_id,
        "projectId": call.project_id,
        "capabilityId": call.capability_id,
        "version": call.version,
        "target": object_reference_to_dict(call.target),
        "input": dict(call.input_data),
        "preconditions": list(call.preconditions),
        "approvalContext": dict(call.approval_context),
    }


def capability_result_to_dict(result: CapabilityResult) -> dict:
    return {
        "status": result.status.value,
        "result": dict(result.result_data),
        "diagnostics": [
            {
                "code": item.code,
                "message": item.message,
                "severity": item.severity,
                "details": dict(item.details),
            }
            for item in result.diagnostics
        ],
        "affectedObjects": [object_reference_to_dict(item) for item in result.affected_objects],
        "evidence": list(result.evidence),
    }


def to_dict(value: Any) -> dict:
    if isinstance(value, ProjectObject):
        return project_object_to_dict(value)
    if isinstance(value, ObjectRelation):
        return object_relation_to_dict(value)
    if isinstance(value, ObjectRegistry):
        return object_registry_to_dict(value)
    if isinstance(value, CapabilityManifest):
        return capability_manifest_to_dict(value)
    if isinstance(value, CapabilityCall):
        return capability_call_to_dict(value)
    if isinstance(value, CapabilityResult):
        return capability_result_to_dict(value)
    raise TypeError("unsupported Studio Kernel model: {}".format(type(value).__name__))


def _source_from_dict(payload: dict) -> ObjectSource:
    return ObjectSource(
        source_type=ObjectSourceType(payload["type"]),
        reference=payload.get("reference"),
    )


def project_object_from_dict(payload: dict) -> ProjectObject:
    validate_project_object(payload)
    return ProjectObject(
        object_id=payload["objectId"],
        project_id=payload["projectId"],
        kind=payload["kind"],
        schema_version=payload["schemaVersion"],
        object_revision=payload["objectRevision"],
        source=_source_from_dict(payload["source"]),
        localized_name=dict(payload["localizedName"]),
        properties=dict(payload.get("properties", {})),
        created_at=payload.get("createdAt"),
        updated_at=payload.get("updatedAt"),
    )


def object_relation_from_dict(payload: dict) -> ObjectRelation:
    validate_object_relation(payload)
    return ObjectRelation(
        source_object_id=payload["sourceObjectId"],
        target_object_id=payload["targetObjectId"],
        relation_type=ObjectRelationType(payload["relationType"]),
    )


def object_reference_from_dict(payload: dict) -> ObjectReference:
    return ObjectReference(
        object_id=payload["objectId"],
        kind=payload["kind"],
        expected_revision=payload.get("expectedRevision"),
    )


def object_registry_from_dict(payload: dict, validate: bool = True) -> ObjectRegistry:
    if validate:
        return validate_object_registry(payload)
    return ObjectRegistry(
        project_id=payload["projectId"],
        objects=tuple(project_object_from_dict(item) for item in payload.get("objects", [])),
        relations=tuple(object_relation_from_dict(item) for item in payload.get("relations", [])),
    )


def capability_manifest_from_dict(payload: dict) -> CapabilityManifest:
    validate_capability_manifest(payload)
    cost = payload["cost"]
    return CapabilityManifest(
        module_id=payload["moduleId"],
        version=payload["version"],
        domain=payload["domain"],
        project_types=tuple(ProjectType(item) for item in payload["projectTypes"]),
        object_kinds=tuple(payload["objectKinds"]),
        capabilities=tuple(payload["capabilities"]),
        input_schema=dict(payload["inputSchema"]),
        output_schema=dict(payload["outputSchema"]),
        risk=payload["risk"],
        approval=payload["approval"],
        validators=tuple(payload["validators"]),
        cost=CapabilityCost(
            context_class=ContextClass(cost["contextClass"]),
            estimated_tool_calls=cost["estimatedToolCalls"],
        ),
    )


def capability_call_from_dict(payload: dict) -> CapabilityCall:
    validate_capability_call(payload)
    return CapabilityCall(
        protocol_version=payload["protocolVersion"],
        task_id=payload["taskId"],
        project_id=payload["projectId"],
        capability_id=payload["capabilityId"],
        version=payload["version"],
        target=object_reference_from_dict(payload["target"]),
        input_data=dict(payload["input"]),
        preconditions=tuple(payload["preconditions"]),
        approval_context=dict(payload["approvalContext"]),
    )


def capability_result_from_dict(payload: dict) -> CapabilityResult:
    validate_capability_result(payload)
    diagnostics = tuple(
        Diagnostic(
            code=item["code"],
            message=item["message"],
            severity=item["severity"],
            details=dict(item["details"]),
        )
        for item in payload["diagnostics"]
    )
    return CapabilityResult(
        status=CapabilityStatus(payload["status"]),
        result_data=dict(payload["result"]),
        diagnostics=diagnostics,
        affected_objects=tuple(
            object_reference_from_dict(item) for item in payload["affectedObjects"]
        ),
        evidence=tuple(payload["evidence"]),
    )


def from_dict(payload: dict, model_type: Type[T]) -> T:
    if model_type is ProjectObject:
        return project_object_from_dict(payload)  # type: ignore[return-value]
    if model_type is ObjectRelation:
        return object_relation_from_dict(payload)  # type: ignore[return-value]
    if model_type is ObjectRegistry:
        return object_registry_from_dict(payload)  # type: ignore[return-value]
    if model_type is CapabilityManifest:
        return capability_manifest_from_dict(payload)  # type: ignore[return-value]
    if model_type is CapabilityCall:
        return capability_call_from_dict(payload)  # type: ignore[return-value]
    if model_type is CapabilityResult:
        return capability_result_from_dict(payload)  # type: ignore[return-value]
    raise TypeError("unsupported Studio Kernel model type: {}".format(model_type.__name__))


def dumps(value: Any, *, indent: int = 2) -> str:
    validate_model(value)
    return json.dumps(to_dict(value), ensure_ascii=False, indent=indent, sort_keys=True)


def loads(payload: str, model_type: Type[T]) -> T:
    parsed = json.loads(payload)
    if not isinstance(parsed, dict):
        raise ValueError("top-level JSON value must be an object")
    return from_dict(parsed, model_type)
