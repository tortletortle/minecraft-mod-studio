import json
import tempfile
import unittest
from pathlib import Path

from studio_kernel import (
    CoreKernel,
    ObjectReference,
    ObjectRegistry,
    ObjectSource,
    ObjectSourceType,
    ProjectObject,
    ProjectType,
    TaskRequest,
)
from studio_kernel.v01_integration import (
    OperationMode,
    TaskRouteStatus,
    V01ProjectReader,
    V01ProjectSnapshot,
    V01TaskRouter,
    register_v01_readonly_adapter,
)


def project_payload():
    return {
        "schemaVersion": "1.0.0",
        "project": {"modId": "voidscout", "name": "Void Scout"},
        "target": {"renderBackend": "vanilla"},
        "creature": {
            "id": "void_scout",
            "displayName": "Void Scout",
            "model": {"format": "blockbench_bbmodel", "file": "void_scout.bbmodel"},
        },
    }


def task_request(*capabilities):
    return TaskRequest(
        intent="Inspect the selected creature and locate declared resources",
        project_type=ProjectType.MOD_PROJECT,
        required_capabilities=tuple(
            capabilities or ("entity.inspect", "asset.reference.search")
        ),
        object_kind="entity",
    )


def make_router():
    kernel = CoreKernel()
    register_v01_readonly_adapter(kernel.capability_registry)
    return V01TaskRouter(kernel=kernel)


def make_object(object_id, name):
    return ProjectObject(
        object_id=object_id,
        project_id="project-voidscout",
        kind="entity",
        schema_version="1.0.0",
        object_revision=1,
        source=ObjectSource(ObjectSourceType.IMPORTED, "test-fixture"),
        localized_name={"en-US": name},
    )


class V01ProjectReaderTests(unittest.TestCase):
    def test_reads_creature_project_json_into_kernel_object_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "creature-project.json"
            path.write_text(
                json.dumps(project_payload()),
                encoding="utf-8",
            )
            snapshot = V01ProjectReader().read_file(path)

        self.assertEqual(snapshot.object_registry.project_id, "project-voidscout")
        self.assertEqual(snapshot.resource_references, ("void_scout.bbmodel",))
        self.assertTrue(snapshot.revision_is_synthetic)

        kernel = CoreKernel()
        target = kernel.object_resolver.resolve(
            ObjectReference("entity-void-scout", "entity", expected_revision=1),
            snapshot.object_registry,
        )
        self.assertEqual(target.localized_name["en-US"], "Void Scout")
        self.assertEqual(target.source.source_type, ObjectSourceType.IMPORTED)

    def test_resource_search_returns_only_declared_matching_references(self):
        snapshot = V01ProjectReader().read_text(project_payload())

        self.assertEqual(
            V01ProjectReader.search_resources(snapshot, "BBMODEL"),
            ("void_scout.bbmodel",),
        )
        self.assertEqual(
            V01ProjectReader.search_resources(snapshot, "missing"),
            (),
        )


class V01TaskRouterTests(unittest.TestCase):
    def test_one_route_checks_capabilities_and_returns_read_only_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "creature-project.json"
            path.write_text(json.dumps(project_payload()), encoding="utf-8")
            result = make_router().route_file(
                path,
                task_request(),
                resource_query="bbmodel",
            )

        self.assertEqual(result.status, TaskRouteStatus.READY)
        self.assertEqual(result.target.object_id, "entity-void-scout")
        self.assertEqual(
            result.capability_resolution.selected_module_ids,
            ("adapter.v01-project-reader",),
        )
        self.assertEqual(result.resource_references, ("void_scout.bbmodel",))
        self.assertEqual(
            result.summary["revisionSource"],
            "synthetic_import_snapshot",
        )

    def test_write_intent_is_denied_before_project_access(self):
        result = make_router().route_file(
            "/path/that/does/not/exist/creature-project.json",
            task_request(),
            operation_mode=OperationMode.WRITE,
        )

        self.assertEqual(result.status, TaskRouteStatus.DENIED)
        self.assertEqual(result.reason_code, "write_requires_project_patch")

    def test_ambiguous_target_requires_explicit_user_selection(self):
        snapshot = V01ProjectSnapshot(
            object_registry=ObjectRegistry(
                project_id="project-voidscout",
                objects=(
                    make_object("entity-void-scout", "Void Scout"),
                    make_object("entity-iron-golem", "Iron Golem"),
                ),
            ),
            resource_references=(),
            source_reference="test-fixture",
            revision_is_synthetic=True,
        )

        result = make_router().route_and_check(snapshot, task_request())

        self.assertEqual(result.status, TaskRouteStatus.SELECTION_REQUIRED)
        self.assertEqual(result.reason_code, "ambiguous_target")
        self.assertIsNone(result.target)
        self.assertEqual(
            tuple(item.object_id for item in result.candidate_objects),
            ("entity-void-scout", "entity-iron-golem"),
        )

    def test_non_read_only_or_unknown_capability_is_denied(self):
        snapshot = V01ProjectReader().read_text(project_payload())

        result = make_router().route_and_check(
            snapshot,
            task_request("entity.delete"),
        )

        self.assertEqual(result.status, TaskRouteStatus.DENIED)
        self.assertEqual(result.reason_code, "non_read_only_capability")


if __name__ == "__main__":
    unittest.main()
