import unittest

from studio_kernel import (
    CORE_MODULE_IDS,
    CoreKernel,
    ObjectReference,
    ObjectRegistry,
    ObjectResolutionError,
    ObjectResolver,
    ObjectSource,
    ObjectSourceType,
    PolicyGate,
    ProjectContext,
    ProjectContextModule,
    ProjectObject,
    ProjectType,
    ResolutionStatus,
    ResultReporter,
    TaskRequest,
    TaskResolver,
)


def object_registry():
    obj = ProjectObject(
        object_id="entity-void-scout",
        project_id="project-main",
        kind="entity",
        schema_version="1.0.0",
        object_revision=3,
        source=ObjectSource(ObjectSourceType.USER_CREATED),
        localized_name={"en-US": "Void Scout"},
    )
    return ObjectRegistry(project_id="project-main", objects=(obj,))


class CoreModuleTests(unittest.TestCase):
    def test_core_kernel_instantiates_six_always_resident_components(self):
        kernel = CoreKernel()
        self.assertEqual(len(kernel.resident_module_ids), 6)
        self.assertEqual(kernel.resident_module_ids, CORE_MODULE_IDS)
        self.assertIsNotNone(kernel.project_context)
        self.assertIsNotNone(kernel.task_resolver)
        self.assertIsNotNone(kernel.object_resolver)
        self.assertIsNotNone(kernel.capability_registry)
        self.assertIsNotNone(kernel.policy_gate)
        self.assertIsNotNone(kernel.result_reporter)

    def test_project_context_module_confirms_explicit_context(self):
        context = ProjectContext("project-main", ProjectType.MOD_PROJECT, "1.21.1")
        self.assertEqual(ProjectContextModule().confirm(context), context)

    def test_project_context_rejects_invalid_project_id(self):
        with self.assertRaises(ValueError):
            ProjectContextModule().confirm(
                ProjectContext("../project", ProjectType.MOD_PROJECT)
            )

    def test_task_resolver_normalizes_explicit_task_requirements(self):
        request = TaskRequest(
            intent="  Adjust health  ",
            project_type=ProjectType.MOD_PROJECT,
            required_capabilities=("entity.inspect", "entity.inspect"),
            object_kind="entity",
            triggers=(" 生命值 ",),
        )
        resolved = TaskResolver().resolve(request)
        self.assertEqual(resolved.intent, "Adjust health")
        self.assertEqual(resolved.required_capabilities, ("entity.inspect",))
        self.assertEqual(resolved.triggers, ("生命值",))

    def test_object_resolver_uses_stable_id_and_expected_revision(self):
        reference = ObjectReference("entity-void-scout", "entity", 3)
        resolved = ObjectResolver().resolve(reference, object_registry())
        self.assertEqual(resolved.object_id, "entity-void-scout")

    def test_object_resolver_rejects_stale_revision_and_wrong_kind(self):
        resolver = ObjectResolver()
        registry = object_registry()
        with self.assertRaisesRegex(ObjectResolutionError, "revision"):
            resolver.resolve(
                ObjectReference("entity-void-scout", "entity", 4), registry
            )
        with self.assertRaisesRegex(ObjectResolutionError, "kind"):
            resolver.resolve(
                ObjectReference("entity-void-scout", "block", 3), registry
            )

    def test_policy_gate_stub_fails_closed(self):
        decision = PolicyGate().evaluate("apply_patch")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "policy_not_implemented")

    def test_result_reporter_only_reports_selected_context(self):
        class FakeResolution:
            status = ResolutionStatus.RESOLVED
            core_modules = CORE_MODULE_IDS
            selected_modules = ()
            blockers = ()

        report = ResultReporter().report(FakeResolution())
        self.assertEqual(report["coreModules"], list(CORE_MODULE_IDS))
        self.assertEqual(report["selectedModules"], [])
        self.assertEqual(report["blockers"], [])


if __name__ == "__main__":
    unittest.main()
