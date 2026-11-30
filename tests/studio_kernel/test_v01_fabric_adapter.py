from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
V01_ROOT = ROOT / "v0.1"
if str(V01_ROOT) not in sys.path:
    sys.path.insert(0, str(V01_ROOT))

from studio_kernel import (
    AdapterCapabilityDenied,
    AdapterPatchRejected,
    CoreKernel,
    InMemoryProject,
    PatchOperation,
    PatchOperationType,
    PatchTarget,
    ProjectPatch,
    ProjectPatchEngine,
    V01FabricExternalAdapter,
    register_v01_fabric_adapter,
)


SAMPLE = V01_ROOT / "examples" / "void_scout"


def make_fixture():
    project_document = json.loads(
        (SAMPLE / "creature.json").read_text(encoding="utf-8")
    )
    model_source = (SAMPLE / "void_scout.bbmodel").read_bytes()

    from studio_kernel import V01ProjectReader

    identity = V01ProjectReader().read_text(project_document)
    object_id = identity.object_registry.objects[0].object_id
    project_id = identity.object_registry.project_id

    project = InMemoryProject(
        project_id=project_id,
        revision=1,
        objects={object_id: project_document},
        object_revisions={object_id: 1},
    )
    patch = ProjectPatch(
        patch_id="patch-fabric-export-001",
        project_id=project_id,
        base_project_revision=1,
        target=PatchTarget(object_id, expected_revision=1),
        operations=(
            PatchOperation(
                PatchOperationType.REPLACE,
                "/creature/attributes/maxHealth",
                36,
            ),
        ),
        reason="User approved a creature attribute update before Fabric export.",
    )
    engine = ProjectPatchEngine()
    preview = engine.preview(project, patch)
    approval = engine.approve(
        preview,
        approved_by="user:explicit-approval",
    )

    kernel = CoreKernel()
    register_v01_fabric_adapter(kernel.capability_registry)
    adapter = V01FabricExternalAdapter(
        registry=kernel.capability_registry,
        patch_engine=engine,
    )
    return project, patch, preview, approval, model_source, adapter


class V01FabricAdapterTests(unittest.TestCase):
    def test_approved_patch_exports_expected_fabric_files_and_field(self):
        project, patch, preview, approval, model_source, adapter = make_fixture()

        result = adapter.invoke(
            "fabric.source.export",
            project=project,
            patch=patch,
            preview=preview,
            approval=approval,
            model_source=model_source,
        )

        self.assertEqual(result.patch_result.status.value, "applied")
        self.assertIn("build.gradle", result.files)
        self.assertIn("settings.gradle", result.files)
        self.assertIn(
            "src/main/resources/fabric.mod.json",
            result.files,
        )
        self.assertIn(
            "src/main/java/com/example/voidscout/ModEntities.java",
            result.files,
        )
        entity_source = result.files[
            "src/main/java/com/example/voidscout/ModEntities.java"
        ]
        self.assertIn("Attributes.MAX_HEALTH, 36.0000D", entity_source)
        self.assertEqual(
            result.readback.project_document["creature"]["attributes"]["maxHealth"],
            36,
        )
        self.assertEqual(result.fabric_build_status, "NOT_RUN")
        self.assertEqual(result.minecraft_runtime_status, "NOT_RUN")
        self.assertEqual(result.report["fabricBuild"], "NOT_RUN")
        self.assertEqual(result.report["minecraftRuntime"], "NOT_RUN")

    def test_export_file_map_can_be_read_back_and_is_deterministic(self):
        project, patch, preview, approval, model_source, adapter = make_fixture()

        first = adapter.invoke(
            "fabric.source.export",
            project=project,
            patch=patch,
            preview=preview,
            approval=approval,
            model_source=model_source,
        )
        second = adapter.invoke(
            "fabric.source.export",
            project=project,
            patch=patch,
            preview=preview,
            approval=approval,
            model_source=model_source,
        )

        self.assertEqual(dict(first.files), dict(second.files))
        self.assertEqual(
            first.readback.fabric_manifest["id"],
            "voidscout",
        )
        self.assertEqual(
            first.readback.project_document["creature"]["attributes"]["maxHealth"],
            36,
        )
        self.assertIn(
            "src/main/java/com/example/voidscout/ModMain.java",
            first.readback.java_sources,
        )
        self.assertIn("net.fabricmc.fabric-loom", first.readback.build_gradle)
        self.assertEqual(first.readback.file_paths, tuple(sorted(first.files)))

    def test_unregistered_or_unknown_capability_is_denied_before_patch_apply(self):
        project, patch, preview, approval, model_source, adapter = make_fixture()
        before = project.snapshot()

        with self.assertRaises(AdapterCapabilityDenied):
            adapter.invoke(
                "fabric.shell.execute",
                project=project,
                patch=patch,
                preview=preview,
                approval=approval,
                model_source=model_source,
            )

        self.assertEqual(project.snapshot(), before)

        unregistered = V01FabricExternalAdapter(
            registry=CoreKernel().capability_registry,
            patch_engine=ProjectPatchEngine(),
        )
        with self.assertRaises(AdapterCapabilityDenied):
            unregistered.invoke(
                "fabric.source.export",
                project=project,
                patch=patch,
                preview=preview,
                approval=approval,
                model_source=model_source,
            )
        self.assertEqual(project.snapshot(), before)

    def test_export_requires_the_kernel_project_patch_approval(self):
        project, patch, preview, approval, model_source, adapter = make_fixture()
        before = project.snapshot()

        with self.assertRaises(AdapterPatchRejected) as caught:
            adapter.invoke(
                "fabric.source.export",
                project=project,
                patch=patch,
                preview=preview,
                approval=None,
                model_source=model_source,
            )

        self.assertEqual(caught.exception.result.status.value, "approval_required")
        self.assertEqual(project.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
