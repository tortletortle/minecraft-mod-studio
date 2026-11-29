import unittest

from studio_kernel import (
    CORE_MODULE_IDS,
    CapabilityCost,
    ContextClass,
    ModuleDependency,
    ModuleManifest,
    ModuleRegistry,
    ModuleResolver,
    ProjectType,
    ResolutionStatus,
    TaskRequest,
)


def manifest(
    module_id,
    capabilities,
    dependencies=(),
    conflicts=(),
    triggers=(),
    object_kinds=("entity",),
    version="1.0.0",
    context_class=ContextClass.SMALL,
    estimated_tool_calls=1,
):
    return ModuleManifest(
        module_id=module_id,
        version=version,
        domain="entity",
        project_types=(ProjectType.MOD_PROJECT,),
        object_kinds=tuple(object_kinds),
        capabilities=tuple(capabilities),
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        risk="read_only",
        approval="none",
        validators=(),
        cost=CapabilityCost(context_class, estimated_tool_calls),
        triggers=tuple(triggers),
        dependencies=tuple(dependencies),
        conflicts=tuple(conflicts),
    )


def request(*capabilities, triggers=(), object_kind="entity"):
    return TaskRequest(
        intent="Edit the selected entity",
        project_type=ProjectType.MOD_PROJECT,
        required_capabilities=tuple(capabilities),
        object_kind=object_kind,
        triggers=tuple(triggers),
    )


class ModuleResolverTests(unittest.TestCase):
    def test_minimum_dependency_closure_excludes_unrelated_candidates(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.common", ("entity.common.read",)))
        registry.register(
            manifest(
                "entity.attribute-editor",
                ("entity.attribute.patch",),
                dependencies=(ModuleDependency("entity.common", "1.0.0"),),
                triggers=("生命值",),
            )
        )
        registry.register(
            manifest(
                "entity.texture-tools",
                ("entity.texture.edit",),
                triggers=("纹理",),
            )
        )
        registry.register(
            manifest(
                "block.editor",
                ("block.edit",),
                object_kinds=("block",),
                triggers=("生命值",),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.attribute.patch", triggers=("生命值",))
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED)
        self.assertEqual(
            set(result.selected_module_ids),
            {"entity.common", "entity.attribute-editor"},
        )
        self.assertEqual(
            set(result.context_module_ids),
            set(CORE_MODULE_IDS) | {"entity.common", "entity.attribute-editor"},
        )
        self.assertNotIn("entity.texture-tools", result.context_module_ids)
        self.assertNotIn("block.editor", result.context_module_ids)

    def test_combined_provider_is_preferred_to_two_separate_modules(self):
        registry = ModuleRegistry()
        registry.register(
            manifest(
                "entity.full-editor",
                ("entity.inspect", "entity.attribute.patch"),
            )
        )
        registry.register(manifest("entity.inspector", ("entity.inspect",)))
        registry.register(manifest("entity.patcher", ("entity.attribute.patch",)))

        result = ModuleResolver(registry).resolve(
            request("entity.inspect", "entity.attribute.patch")
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED)
        self.assertEqual(result.selected_module_ids, ("entity.full-editor",))

    def test_missing_dependency_returns_blocked_result(self):
        registry = ModuleRegistry()
        registry.register(
            manifest(
                "entity.editor",
                ("entity.attribute.patch",),
                dependencies=(ModuleDependency("entity.missing", "1.0.0"),),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.attribute.patch")
        )

        self.assertEqual(result.status, ResolutionStatus.BLOCKED)
        self.assertEqual(result.blockers[0].code, "missing_dependency")
        self.assertIn("entity.missing", result.blockers[0].message)
        self.assertEqual(result.selected_modules, ())

    def test_missing_required_capability_blocks_without_inventing_a_substitute(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.editor", ("entity.inspect",)))

        result = ModuleResolver(registry).resolve(
            request("entity.delete")
        )

        self.assertEqual(result.status, ResolutionStatus.BLOCKED)
        self.assertEqual(result.blockers[0].code, "missing_required_capability")
        self.assertIn("no substitute will be invented", result.blockers[0].message)
        self.assertEqual(result.selected_modules, ())
        self.assertEqual(result.context_module_ids, CORE_MODULE_IDS)

    def test_conflicting_transitive_dependency_versions_are_detected(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.shared", ("entity.shared.read",), version="1.0.0"))
        registry.register(manifest("entity.shared", ("entity.shared.read",), version="2.0.0"))
        registry.register(
            manifest(
                "entity.editor-a",
                ("entity.edit.a",),
                dependencies=(ModuleDependency("entity.shared", "1.0.0"),),
            )
        )
        registry.register(
            manifest(
                "entity.editor-b",
                ("entity.edit.b",),
                dependencies=(ModuleDependency("entity.shared", "2.0.0"),),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.edit.a", "entity.edit.b")
        )

        self.assertEqual(result.status, ResolutionStatus.CONFLICT)
        self.assertEqual(result.blockers[0].code, "version_conflict")

    def test_declared_module_conflict_is_detected(self):
        registry = ModuleRegistry()
        registry.register(
            manifest("entity.legacy-editor", ("entity.legacy.edit",), conflicts=("entity.new-editor",))
        )
        registry.register(manifest("entity.new-editor", ("entity.new.edit",)))

        result = ModuleResolver(registry).resolve(
            request("entity.legacy.edit", "entity.new.edit")
        )

        self.assertEqual(result.status, ResolutionStatus.CONFLICT)
        self.assertEqual(result.blockers[0].code, "declared_conflict")

    def test_resident_core_dependency_is_satisfied_without_domain_module_loading(self):
        registry = ModuleRegistry()
        registry.register(
            manifest(
                "entity.editor",
                ("entity.attribute.patch",),
                dependencies=(
                    ModuleDependency("core.object-resolver", "0.1.0"),
                ),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.attribute.patch")
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED)
        self.assertEqual(result.selected_module_ids, ("entity.editor",))
        self.assertIn("core.object-resolver", result.context_module_ids)

    def test_incompatible_core_dependency_version_is_a_conflict(self):
        registry = ModuleRegistry()
        registry.register(
            manifest(
                "entity.editor",
                ("entity.attribute.patch",),
                dependencies=(
                    ModuleDependency("core.object-resolver", "9.0.0"),
                ),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.attribute.patch")
        )

        self.assertEqual(result.status, ResolutionStatus.CONFLICT)
        self.assertEqual(result.blockers[0].code, "version_conflict")

    def test_dependency_cycle_is_detected(self):
        registry = ModuleRegistry()
        registry.register(
            manifest(
                "entity.editor-a",
                ("entity.edit.a",),
                dependencies=(ModuleDependency("entity.editor-b", "1.0.0"),),
            )
        )
        registry.register(
            manifest(
                "entity.editor-b",
                ("entity.edit.b",),
                dependencies=(ModuleDependency("entity.editor-a", "1.0.0"),),
            )
        )

        result = ModuleResolver(registry).resolve(request("entity.edit.a"))

        self.assertEqual(result.status, ResolutionStatus.CONFLICT)
        self.assertEqual(result.blockers[0].code, "dependency_cycle")

    def test_unavailable_pinned_version_is_a_conflict(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.shared", ("entity.shared.read",), version="1.0.0"))
        registry.register(
            manifest(
                "entity.editor",
                ("entity.attribute.patch",),
                dependencies=(ModuleDependency("entity.shared", "2.0.0"),),
            )
        )

        result = ModuleResolver(registry).resolve(
            request("entity.attribute.patch")
        )

        self.assertEqual(result.status, ResolutionStatus.CONFLICT)
        self.assertEqual(result.blockers[0].code, "version_conflict")

    def test_existing_capability_with_wrong_trigger_is_not_selected(self):
        registry = ModuleRegistry()
        registry.register(
            manifest("entity.texture", ("entity.inspect",), triggers=("纹理",))
        )

        result = ModuleResolver(registry).resolve(
            request("entity.inspect", triggers=("生命值",))
        )

        self.assertEqual(result.status, ResolutionStatus.BLOCKED)
        self.assertEqual(result.blockers[0].code, "no_eligible_provider")

    def test_empty_required_capabilities_are_blocked_instead_of_guessed(self):
        registry = ModuleRegistry()
        registry.register(manifest("entity.editor", ("entity.inspect",)))

        result = ModuleResolver(registry).resolve(request())

        self.assertEqual(result.status, ResolutionStatus.BLOCKED)
        self.assertEqual(result.blockers[0].code, "missing_required_capabilities")


if __name__ == "__main__":
    unittest.main()
