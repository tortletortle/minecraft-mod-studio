import copy
import unittest

from studio_kernel import (
    CapabilityCall,
    CapabilityCost,
    CapabilityManifest,
    CapabilityResult,
    CapabilityStatus,
    ContextClass,
    Diagnostic,
    ObjectReference,
    ProjectType,
    dumps,
    loads,
    validate_capability_call,
    validate_capability_manifest,
    validate_capability_result,
)
from studio_kernel.validation import ContractValidationError


INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["maxHealth"],
    "properties": {"maxHealth": {"type": "number", "minimum": 1}},
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["accepted"],
    "properties": {"accepted": {"type": "boolean"}},
}


def manifest_payload():
    return {
        "moduleId": "entity.attribute-editor",
        "version": "1.0.0",
        "domain": "entity",
        "projectTypes": ["ModProject"],
        "objectKinds": ["entity"],
        "capabilities": ["entity.inspect", "entity.attribute.patch"],
        "inputSchema": copy.deepcopy(INPUT_SCHEMA),
        "outputSchema": copy.deepcopy(OUTPUT_SCHEMA),
        "risk": "reversible_project_mutation",
        "approval": "explicit_before_apply",
        "validators": ["entity.schema", "entity.attribute-range"],
        "cost": {"contextClass": "small", "estimatedToolCalls": 2},
    }


def make_manifest():
    return CapabilityManifest(
        module_id="entity.attribute-editor",
        version="1.0.0",
        domain="entity",
        project_types=(ProjectType.MOD_PROJECT,),
        object_kinds=("entity",),
        capabilities=("entity.inspect", "entity.attribute.patch"),
        input_schema=INPUT_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        risk="reversible_project_mutation",
        approval="explicit_before_apply",
        validators=("entity.schema", "entity.attribute-range"),
        cost=CapabilityCost(ContextClass.SMALL, 2),
    )


class CapabilityManifestTests(unittest.TestCase):
    def test_valid_manifest_is_accepted(self):
        self.assertEqual(
            validate_capability_manifest(manifest_payload())["moduleId"],
            "entity.attribute-editor",
        )

    def test_missing_required_manifest_field_is_rejected(self):
        payload = manifest_payload()
        del payload["approval"]
        with self.assertRaisesRegex(ContractValidationError, "approval"):
            validate_capability_manifest(payload)

    def test_invalid_embedded_input_schema_is_rejected(self):
        payload = manifest_payload()
        payload["inputSchema"] = {"type": "not-a-json-schema-type"}
        with self.assertRaisesRegex(ContractValidationError, "inputSchema"):
            validate_capability_manifest(payload)

    def test_manifest_rejects_duplicate_capability_ids(self):
        payload = manifest_payload()
        payload["capabilities"].append("entity.inspect")
        with self.assertRaises(ContractValidationError):
            validate_capability_manifest(payload)

    def test_manifest_round_trip(self):
        manifest = make_manifest()
        restored = loads(dumps(manifest), CapabilityManifest)
        self.assertEqual(restored, manifest)


class CapabilityCallTests(unittest.TestCase):
    def _payload(self):
        return {
            "protocolVersion": "1.0",
            "taskId": "task-adjust-entity",
            "projectId": "project-main",
            "capabilityId": "entity.attribute.patch",
            "version": "1.0.0",
            "target": {
                "objectId": "entity-void-scout",
                "kind": "entity",
                "expectedRevision": 4,
            },
            "input": {"maxHealth": 28},
            "preconditions": ["target_exists", "schema_valid"],
            "approvalContext": {"mode": "plan_then_approve"},
        }

    def test_call_is_valid_against_manifest_input_schema(self):
        payload = self._payload()
        validate_capability_call(payload, manifest=make_manifest())

    def test_call_with_invalid_typed_input_is_rejected(self):
        payload = self._payload()
        payload["input"]["maxHealth"] = "high"
        with self.assertRaisesRegex(ContractValidationError, "inputSchema"):
            validate_capability_call(payload, manifest=make_manifest())

    def test_call_rejects_capability_not_declared_by_manifest(self):
        payload = self._payload()
        payload["capabilityId"] = "entity.delete"
        with self.assertRaisesRegex(ContractValidationError, "not declared"):
            validate_capability_call(payload, manifest=make_manifest())

    def test_call_round_trip(self):
        call = CapabilityCall(
            protocol_version="1.0",
            task_id="task-adjust-entity",
            project_id="project-main",
            capability_id="entity.attribute.patch",
            version="1.0.0",
            target=ObjectReference("entity-void-scout", "entity", 4),
            input_data={"maxHealth": 28},
            preconditions=("target_exists", "schema_valid"),
            approval_context={"mode": "plan_then_approve"},
        )
        self.assertEqual(loads(dumps(call), CapabilityCall), call)


class CapabilityResultTests(unittest.TestCase):
    def test_all_eight_status_values_are_present(self):
        self.assertEqual(
            {item.value for item in CapabilityStatus},
            {
                "available",
                "unavailable",
                "denied",
                "invalid_input",
                "conflict",
                "failed",
                "succeeded",
                "partially_succeeded",
            },
        )

    def test_result_round_trip(self):
        result = CapabilityResult(
            status=CapabilityStatus.PARTIALLY_SUCCEEDED,
            result_data={"updated": 1},
            diagnostics=(Diagnostic("PARTIAL", "One related object was skipped", "warning"),),
            affected_objects=(ObjectReference("entity-void-scout", "entity", 5),),
            evidence=("evidence://test/run-1",),
        )
        self.assertEqual(loads(dumps(result), CapabilityResult), result)

    def test_unknown_result_status_is_rejected(self):
        payload = {
            "status": "queued",
            "result": {},
            "diagnostics": [],
            "affectedObjects": [],
            "evidence": [],
        }
        with self.assertRaises(ContractValidationError):
            validate_capability_result(payload)


if __name__ == "__main__":
    unittest.main()
