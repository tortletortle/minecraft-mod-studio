import unittest

from jsonschema import Draft202012Validator

from studio_kernel import (
    CapabilityCost,
    CapabilityManifest,
    ContextClass,
    ModuleDependency,
    ModuleManifest,
    ModuleRegistry,
    ProjectType,
    module_manifest_from_dict,
    module_manifest_to_dict,
    validate_module_manifest,
)
from studio_kernel.module_models import _load_module_schema


def make_manifest(module_id="entity.editor", version="1.0.0", **overrides):
    values = {
        "module_id": module_id,
        "version": version,
        "domain": "entity",
        "project_types": (ProjectType.MOD_PROJECT,),
        "object_kinds": ("entity",),
        "capabilities": ("entity.inspect",),
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
        "risk": "read_only",
        "approval": "none",
        "validators": (),
        "cost": CapabilityCost(ContextClass.SMALL, 1),
        "description": "Entity editor module",
        "triggers": ("生物属性", "生命值"),
        "dependencies": (ModuleDependency("entity.common", "1.0.0"),),
        "conflicts": (),
    }
    values.update(overrides)
    return ModuleManifest(**values)


class ModuleManifestTests(unittest.TestCase):
    def test_module_manifest_schema_is_valid_draft_2020_12(self):
        Draft202012Validator.check_schema(_load_module_schema())

    def test_module_manifest_round_trip_preserves_routing_and_dependency_metadata(self):
        original = make_manifest()
        payload = module_manifest_to_dict(original)
        restored = module_manifest_from_dict(payload)
        self.assertEqual(restored, original)

    def test_invalid_dependency_version_is_rejected(self):
        payload = module_manifest_to_dict(make_manifest())
        payload["dependencies"][0]["version"] = "latest"
        with self.assertRaisesRegex(ValueError, "module manifest validation failed"):
            validate_module_manifest(payload)

    def test_task_card_one_capability_manifest_can_be_registered_as_generic_module(self):
        original = CapabilityManifest(
            module_id="entity.legacy",
            version="1.0.0",
            domain="entity",
            project_types=(ProjectType.MOD_PROJECT,),
            object_kinds=("entity",),
            capabilities=("entity.inspect",),
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            risk="read_only",
            approval="none",
            validators=(),
            cost=CapabilityCost(ContextClass.SMALL, 1),
        )
        registry = ModuleRegistry()
        registered = registry.register(original)
        self.assertEqual(registered.triggers, ())
        self.assertEqual(registered.dependencies, ())
        self.assertEqual(registered.module_id, "entity.legacy")


if __name__ == "__main__":
    unittest.main()
