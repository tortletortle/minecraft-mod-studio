import unittest

from studio_kernel import (
    CapabilityCost,
    ContextClass,
    ModuleManifest,
    ModuleRegistry,
    ModuleRegistryError,
    ProjectType,
)


def manifest(
    module_id,
    capabilities=("entity.inspect",),
    project_types=(ProjectType.MOD_PROJECT,),
    object_kinds=("entity",),
    triggers=(),
    version="1.0.0",
):
    return ModuleManifest(
        module_id=module_id,
        version=version,
        domain="entity",
        project_types=project_types,
        object_kinds=object_kinds,
        capabilities=capabilities,
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk="read_only",
        approval="none",
        validators=(),
        cost=CapabilityCost(ContextClass.SMALL, 1),
        triggers=tuple(triggers),
    )


class ModuleRegistryTests(unittest.TestCase):
    def test_register_and_get_manifest_by_id_and_version(self):
        registry = ModuleRegistry()
        registered = registry.register(manifest("entity.editor"))
        self.assertEqual(registry.get("entity.editor", "1.0.0"), registered)
        self.assertEqual(registry.get("entity.editor"), registered)

    def test_duplicate_module_version_is_rejected(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.editor"))
        with self.assertRaisesRegex(ModuleRegistryError, "already registered"):
            registry.register(manifest("entity.editor"))

    def test_multiple_versions_are_sorted_semantically(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.editor", version="1.9.0"))
        registry.register(manifest("entity.editor", version="1.10.0"))
        self.assertEqual(
            [item.version for item in registry.versions("entity.editor")],
            ["1.9.0", "1.10.0"],
        )
        self.assertEqual(registry.get("entity.editor").version, "1.10.0")

    def test_prerelease_versions_follow_semver_numeric_ordering(self):
        registry = ModuleRegistry()
        for version in ("1.0.0-rc.2", "1.0.0", "1.0.0-rc.10", "1.0.0-alpha"):
            registry.register(manifest("entity.editor", version=version))

        self.assertEqual(
            [item.version for item in registry.versions("entity.editor")],
            ["1.0.0-alpha", "1.0.0-rc.2", "1.0.0-rc.10", "1.0.0"],
        )
        self.assertEqual(registry.get("entity.editor").version, "1.0.0")

    def test_reserved_core_module_id_cannot_be_registered(self):
        registry = ModuleRegistry()
        with self.assertRaisesRegex(ModuleRegistryError, "reserved"):
            registry.register(manifest("core.task-resolver"))

    def test_query_filters_project_type_and_object_kind(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.editor"))
        registry.register(
            manifest(
                "resource.texture",
                capabilities=("resource.texture.inspect",),
                project_types=(ProjectType.RESOURCE_PROJECT,),
                object_kinds=("asset",),
            )
        )
        self.assertEqual(
            [item.module_id for item in registry.query(
                project_type=ProjectType.MOD_PROJECT,
                object_kind="entity",
            )],
            ["entity.editor"],
        )

    def test_query_filters_trigger_terms_case_insensitively(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.health", triggers=("生命值", "生物属性")))
        registry.register(manifest("entity.texture", triggers=("纹理",)))
        self.assertEqual(
            [item.module_id for item in registry.query(triggers=("生命值",))],
            ["entity.health"],
        )
        self.assertEqual(
            [item.module_id for item in registry.query(triggers=("生命值".upper(),))],
            ["entity.health"],
        )

    def test_empty_trigger_list_is_a_generic_candidate(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.generic"))
        registry.register(manifest("entity.texture", triggers=("纹理",)))
        self.assertEqual(
            [item.module_id for item in registry.query(triggers=("生命值",))],
            ["entity.generic"],
        )

    def test_find_providers_returns_only_modules_with_requested_capability(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.inspect"))
        registry.register(manifest("entity.patch", capabilities=("entity.patch",)))
        self.assertEqual(
            [item.module_id for item in registry.find_providers("entity.patch")],
            ["entity.patch"],
        )


if __name__ == "__main__":
    unittest.main()
