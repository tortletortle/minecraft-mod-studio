import unittest
from dataclasses import replace

from jsonschema import Draft202012Validator

from studio_kernel import (
    InMemoryProject,
    PatchIssue,
    PatchOperation,
    PatchOperationType,
    PatchStatus,
    PatchTarget,
    ProjectPatch,
    ProjectPatchEngine,
    load_project_patch_schema,
    project_patch_from_dict,
    project_patch_to_dict,
    validate_project_patch,
)
from studio_kernel.models import ObjectRelation, ObjectRelationType


def make_project(revision=7, object_revision=3, relations=(), tags=("hostile",)):
    return InMemoryProject(
        project_id="project-main",
        revision=revision,
        objects={
            "entity-void-scout": {
                "attributes": {"max_health": 20, "speed": 0.25},
                "tags": list(tags),
                "enabled": True,
            },
            "asset-void-scout": {"format": "png"},
        },
        object_revisions={
            "entity-void-scout": object_revision,
            "asset-void-scout": 1,
        },
        relations=relations,
    )


def make_patch(
    patch_id="patch-health-001",
    project_revision=7,
    object_revision=3,
    operations=None,
):
    return ProjectPatch(
        patch_id=patch_id,
        project_id="project-main",
        base_project_revision=project_revision,
        target=PatchTarget("entity-void-scout", object_revision),
        operations=tuple(
            operations
            or (
                PatchOperation(
                    PatchOperationType.REPLACE,
                    "/attributes/max_health",
                    28,
                ),
            )
        ),
        reason="User requested a balance adjustment",
    )


def approve(engine, preview):
    return engine.approve(preview, approved_by="user:explicit-approval")


class ProjectPatchContractTests(unittest.TestCase):
    def test_patch_contract_round_trips_and_schema_is_valid(self):
        Draft202012Validator.check_schema(load_project_patch_schema())
        patch = make_patch()
        payload = project_patch_to_dict(patch)
        self.assertEqual(validate_project_patch(patch), payload)
        self.assertEqual(project_patch_from_dict(payload), patch)

    def test_invalid_patch_payload_is_rejected(self):
        payload = project_patch_to_dict(make_patch())
        payload["operations"][0]["op"] = "execute"
        with self.assertRaises(ValueError):
            project_patch_from_dict(payload)

    def test_patch_contract_requires_all_mandatory_safety_preconditions(self):
        patch = make_patch()
        with self.assertRaisesRegex(ValueError, "all mandatory safety checks"):
            replace(patch, preconditions=("target_exists",))

        payload = project_patch_to_dict(patch)
        payload["preconditions"] = ["target_exists"]
        with self.assertRaises(ValueError):
            project_patch_from_dict(payload)


class ProjectPatchApplyTests(unittest.TestCase):
    def test_non_json_preview_mutation_returns_conflict_without_writing(self):
        project = make_project()
        operation = PatchOperation(
            PatchOperationType.REPLACE,
            "/tags",
            ["approved"],
        )
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch(operations=(operation,)))
        approval = approve(engine, preview)

        # Simulate a caller corrupting a nested value after approval.
        preview.patch.operations[0].value[0] = object()
        result = engine.apply(project, preview, approval)

        self.assertEqual(result.status, PatchStatus.CONFLICT)
        self.assertEqual(result.issues[0].code, "preview_integrity_mismatch")
        self.assertEqual(project.snapshot().revision, 7)
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["hostile"])

    def test_original_mutable_patch_values_are_snapshotted_before_preview(self):
        project = make_project()
        operation = PatchOperation(
            PatchOperationType.REPLACE,
            "/tags",
            ["approved"],
        )
        patch = make_patch(operations=(operation,))
        engine = ProjectPatchEngine()
        preview = engine.preview(project, patch)

        # Frozen dataclasses can still contain mutable lists. Mutating the
        # caller's original patch must not change the engine-owned preview.
        operation.value.append("changed-after-preview")
        result = engine.apply(project, preview, approve(engine, preview))

        self.assertEqual(result.status, PatchStatus.APPLIED)
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["approved"])

    def test_preview_content_tampering_is_rejected_before_approval_and_apply(self):
        project = make_project()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        forged_preview = replace(
            preview,
            diff=tuple(replace(entry, after_value=999) for entry in preview.diff),
        )

        with self.assertRaisesRegex(ValueError, "modified"):
            engine.approve(forged_preview, approved_by="user:explicit-approval")

        approval = approve(engine, preview)
        result = engine.apply(project, forged_preview, approval)
        self.assertEqual(result.status, PatchStatus.CONFLICT)
        self.assertEqual(result.issues[0].code, "preview_integrity_mismatch")
        self.assertEqual(project.snapshot().revision, 7)
        self.assertEqual(
            project.read_object("entity-void-scout")["attributes"]["max_health"],
            20,
        )

    def test_validator_cannot_mutate_the_candidate_that_will_be_committed(self):
        project = make_project()

        def mutating_validator(snapshot):
            snapshot.objects["entity-void-scout"]["attributes"]["max_health"] = 999
            return ()

        engine = ProjectPatchEngine(schema_validator=mutating_validator)
        preview = engine.preview(project, make_patch())
        self.assertEqual(preview.status, PatchStatus.READY)
        result = engine.apply(project, preview, approve(engine, preview))

        self.assertEqual(result.status, PatchStatus.APPLIED)
        self.assertEqual(
            project.read_object("entity-void-scout")["attributes"]["max_health"],
            28,
        )

    def test_array_remove_reports_absence_and_can_be_rolled_back(self):
        project = make_project(tags=("hostile", "boss"))
        engine = ProjectPatchEngine(
            retain_snapshots=False,
            retain_inverse_operations=True,
        )
        patch = make_patch(
            operations=(PatchOperation(PatchOperationType.REMOVE, "/tags/0"),)
        )
        preview = engine.preview(project, patch)

        self.assertEqual(preview.status, PatchStatus.READY)
        # JSON Pointer /tags/0 now resolves to the element shifted into index 0.
        self.assertTrue(preview.diff[0].after_exists)
        self.assertEqual(preview.diff[0].after_value, "boss")

        result = engine.apply(project, preview, approve(engine, preview))
        self.assertEqual(result.status, PatchStatus.APPLIED)
        self.assertTrue(result.readback[0].exists)
        self.assertEqual(result.readback[0].actual_value, "boss")
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["boss"])

        rollback = engine.preview_rollback(project, patch.patch_id)
        self.assertEqual(rollback.status, PatchStatus.READY)
        rollback_result = engine.apply(
            project,
            rollback.preview,
            approve(engine, rollback.preview),
        )
        self.assertEqual(rollback_result.status, PatchStatus.APPLIED)
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["hostile", "boss"])

    def test_approval_flag_must_be_a_boolean(self):
        project = make_project()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        with self.assertRaisesRegex(ValueError, "boolean"):
            engine.approve(preview, approved_by="user:explicit-approval", approved="yes")

    def test_normal_application_requires_approval_and_commits_one_revision(self):
        project = make_project()
        before = project.snapshot()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())

        self.assertEqual(preview.status, PatchStatus.READY)
        self.assertTrue(preview.approval_required)
        self.assertEqual(preview.diff[0].before_value, 20)
        self.assertEqual(preview.diff[0].after_value, 28)
        self.assertEqual(project.snapshot(), before)

        blocked = engine.apply(project, preview)
        self.assertEqual(blocked.status, PatchStatus.APPROVAL_REQUIRED)
        self.assertEqual(project.snapshot(), before)

        approval = approve(engine, preview)
        result = engine.apply(project, preview, approval)
        self.assertEqual(result.status, PatchStatus.APPLIED)
        self.assertEqual(result.project_revision, 8)
        self.assertEqual(result.target_revision, 4)
        self.assertEqual(project.read_object("entity-void-scout")["attributes"]["max_health"], 28)

    def test_stale_project_revision_is_rejected(self):
        project = make_project(revision=8)
        preview = ProjectPatchEngine().preview(project, make_patch(project_revision=7))
        self.assertEqual(preview.status, PatchStatus.CONFLICT)
        self.assertEqual(preview.issues[0].code, "project_revision_mismatch")
        self.assertIn("new preview", preview.issues[0].suggestion)

    def test_stale_target_revision_is_rejected(self):
        project = make_project(object_revision=4)
        preview = ProjectPatchEngine().preview(project, make_patch(object_revision=3))
        self.assertEqual(preview.status, PatchStatus.CONFLICT)
        self.assertEqual(preview.issues[0].code, "target_revision_mismatch")

    def test_idempotent_duplicate_application_does_not_increment_revision(self):
        project = make_project()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        result = engine.apply(project, preview, approve(engine, preview))
        duplicate_preview = engine.preview(project, make_patch())
        duplicate_result = engine.apply(project, duplicate_preview)

        self.assertEqual(duplicate_preview.status, PatchStatus.ALREADY_APPLIED)
        self.assertEqual(duplicate_result.status, PatchStatus.APPLIED)
        self.assertTrue(duplicate_result.replayed)
        self.assertEqual(project.snapshot().revision, 8)
        self.assertEqual(project.snapshot().object_revisions["entity-void-scout"], 4)

    def test_reusing_idempotency_key_for_different_payload_is_conflict(self):
        project = make_project()
        engine = ProjectPatchEngine()
        first = engine.preview(project, make_patch())
        engine.apply(project, first, approve(engine, first))
        changed_payload = make_patch(
            operations=(
                PatchOperation(PatchOperationType.REPLACE, "/attributes/max_health", 35),
            )
        )
        duplicate = engine.preview(project, changed_payload)
        self.assertEqual(duplicate.status, PatchStatus.CONFLICT)
        self.assertEqual(duplicate.issues[0].code, "idempotency_key_reused")

    def test_invalid_field_type_is_rejected_without_mutation(self):
        project = make_project()
        before = project.snapshot()
        patch = make_patch(
            operations=(
                PatchOperation(PatchOperationType.REPLACE, "/attributes/max_health", "twenty-eight"),
            )
        )
        preview = ProjectPatchEngine().preview(project, patch)
        self.assertEqual(preview.status, PatchStatus.INVALID)
        self.assertEqual(preview.issues[0].code, "invalid_operation")
        self.assertEqual(project.snapshot(), before)

    def test_expected_value_conflict_never_silently_overwrites(self):
        project = make_project()
        engine = ProjectPatchEngine()
        patch = make_patch(
            operations=(
                PatchOperation(
                    PatchOperationType.REPLACE,
                    "/attributes/max_health",
                    28,
                    expected_value_hash="0" * 64,
                ),
            )
        )
        preview = engine.preview(project, patch)
        self.assertEqual(preview.status, PatchStatus.CONFLICT)
        self.assertEqual(preview.issues[0].code, "operation_conflict")
        self.assertIn("do not force", preview.issues[0].suggestion)
        self.assertEqual(project.read_object("entity-void-scout")["attributes"]["max_health"], 20)

    def test_add_refuses_to_overwrite_existing_field(self):
        project = make_project()
        patch = make_patch(
            operations=(
                PatchOperation(PatchOperationType.ADD, "/enabled", False),
            )
        )
        preview = ProjectPatchEngine().preview(project, patch)
        self.assertEqual(preview.status, PatchStatus.CONFLICT)
        self.assertEqual(project.read_object("entity-void-scout")["enabled"], True)

    def test_readback_reports_actual_values_and_missing_removed_paths(self):
        project = make_project()
        patch = make_patch(
            operations=(
                PatchOperation(PatchOperationType.REPLACE, "/attributes/max_health", 28),
                PatchOperation(PatchOperationType.REMOVE, "/enabled"),
            )
        )
        engine = ProjectPatchEngine()
        preview = engine.preview(project, patch)
        result = engine.apply(project, preview, approve(engine, preview))

        self.assertEqual(result.status, PatchStatus.APPLIED)
        self.assertEqual(result.readback[0].actual_value, 28)
        self.assertTrue(result.readback[0].exists)
        self.assertFalse(result.readback[1].exists)
        self.assertIsNone(result.readback[1].actual_value)

    def test_approval_is_bound_to_preview_and_stale_preview_is_rejected(self):
        project = make_project()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        approval = approve(engine, preview)

        # Simulate an out-of-band writer that fails to respect object revisions.
        project._objects["entity-void-scout"]["attributes"]["speed"] = 0.5
        result = engine.apply(project, preview, approval)
        self.assertEqual(result.status, PatchStatus.CONFLICT)
        self.assertEqual(result.issues[0].code, "project_changed_after_preview")
        self.assertEqual(project.snapshot().revision, 7)

    def test_reference_and_dependency_validators_block_invalid_candidate(self):
        relations = (
            ObjectRelation(
                "entity-void-scout",
                "asset-void-scout",
                ObjectRelationType.DEPENDS_ON,
            ),
        )
        project = make_project(relations=relations)
        engine = ProjectPatchEngine(
            dependency_validator=lambda snapshot: (
                # Custom validator is an additional domain-independent gate.
                # It deliberately blocks this candidate to prove fail-closed behavior.
                PatchIssue(
                    "test_dependency_gate",
                    "Injected dependency validation failure.",
                    "Fix the dependency graph.",
                ),
            )
        )
        preview = engine.preview(project, make_patch())
        self.assertEqual(preview.status, PatchStatus.INVALID)
        self.assertEqual(preview.issues[0].code, "test_dependency_gate")


class ProjectPatchRollbackTests(unittest.TestCase):
    def test_inverse_operations_produce_approved_rollback(self):
        project = make_project()
        engine = ProjectPatchEngine(retain_snapshots=False, retain_inverse_operations=True)
        original = project.read_object("entity-void-scout")
        preview = engine.preview(project, make_patch())
        applied = engine.apply(project, preview, approve(engine, preview))
        self.assertTrue(applied.rollback_available)
        self.assertTrue(engine.rollback_available("project-main", "patch-health-001"))

        rollback = engine.preview_rollback(project, "patch-health-001")
        self.assertEqual(rollback.status, PatchStatus.READY)
        self.assertEqual(rollback.preview.rollback_of, "patch-health-001")
        self.assertEqual(
            project.read_object("entity-void-scout")["attributes"]["max_health"],
            28,
        )

        rollback_approval = approve(engine, rollback.preview)
        rollback_result = engine.apply(project, rollback.preview, rollback_approval)
        self.assertEqual(rollback_result.status, PatchStatus.APPLIED)
        self.assertEqual(project.read_object("entity-void-scout"), original)
        self.assertEqual(project.snapshot().revision, 9)

    def test_retained_snapshot_alone_enables_rollback(self):
        project = make_project()
        engine = ProjectPatchEngine(
            retain_snapshots=True,
            retain_inverse_operations=False,
        )
        original = project.read_object("entity-void-scout")
        preview = engine.preview(project, make_patch())
        result = engine.apply(project, preview, approve(engine, preview))
        self.assertTrue(result.rollback_available)

        rollback = engine.preview_rollback(project, "patch-health-001")
        self.assertEqual(rollback.status, PatchStatus.READY)
        rollback_result = engine.apply(
            project,
            rollback.preview,
            approve(engine, rollback.preview),
        )
        self.assertEqual(rollback_result.status, PatchStatus.APPLIED)
        self.assertEqual(project.read_object("entity-void-scout"), original)

    def test_rollback_is_unavailable_without_snapshot_or_inverse(self):
        project = make_project()
        engine = ProjectPatchEngine(
            retain_snapshots=False,
            retain_inverse_operations=False,
        )
        preview = engine.preview(project, make_patch())
        result = engine.apply(project, preview, approve(engine, preview))
        self.assertFalse(result.rollback_available)
        self.assertFalse(engine.rollback_available("project-main", "patch-health-001"))
        rollback = engine.preview_rollback(project, "patch-health-001")
        self.assertEqual(rollback.status, PatchStatus.ROLLBACK_UNAVAILABLE)
        self.assertEqual(rollback.issues[0].code, "rollback_material_unavailable")

    def test_rollback_uses_explicit_target_id_when_related_ids_sort_first(self):
        relations = (
            ObjectRelation(
                "asset-void-scout",
                "entity-void-scout",
                ObjectRelationType.REFERENCES,
            ),
        )
        project = make_project(relations=relations)
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        engine.apply(project, preview, approve(engine, preview))

        rollback = engine.preview_rollback(project, "patch-health-001")
        self.assertEqual(rollback.status, PatchStatus.READY)
        self.assertEqual(rollback.preview.patch.target.object_id, "entity-void-scout")
        self.assertEqual(
            rollback.preview.affected_objects,
            ("asset-void-scout", "entity-void-scout"),
        )

    def test_array_append_readback_and_inverse_rollback(self):
        project = make_project()
        engine = ProjectPatchEngine(retain_snapshots=False, retain_inverse_operations=True)
        patch = make_patch(
            operations=(
                PatchOperation(PatchOperationType.ADD, "/tags/-", "boss"),
            )
        )
        preview = engine.preview(project, patch)
        self.assertEqual(preview.status, PatchStatus.READY)
        self.assertEqual(preview.diff[0].path, "/tags/1")
        self.assertTrue(preview.diff[0].after_exists)
        self.assertEqual(preview.diff[0].after_value, "boss")

        result = engine.apply(project, preview, approve(engine, preview))
        self.assertEqual(result.readback[0].path, "/tags/1")
        self.assertEqual(result.readback[0].actual_value, "boss")
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["hostile", "boss"])

        rollback = engine.preview_rollback(project, patch.patch_id)
        self.assertEqual(rollback.status, PatchStatus.READY)
        rollback_result = engine.apply(
            project,
            rollback.preview,
            approve(engine, rollback.preview),
        )
        self.assertEqual(rollback_result.status, PatchStatus.APPLIED)
        self.assertEqual(project.read_object("entity-void-scout")["tags"], ["hostile"])

    def test_builtin_dependency_cycle_validation_fails_closed(self):
        relations = (
            ObjectRelation(
                "entity-void-scout",
                "asset-void-scout",
                ObjectRelationType.DEPENDS_ON,
            ),
            ObjectRelation(
                "asset-void-scout",
                "entity-void-scout",
                ObjectRelationType.DEPENDS_ON,
            ),
        )
        project = make_project(relations=relations)
        preview = ProjectPatchEngine().preview(project, make_patch())
        self.assertEqual(preview.status, PatchStatus.INVALID)
        self.assertEqual(preview.issues[0].code, "dependency_cycle")

    def test_rollback_refuses_to_overwrite_newer_project_revision(self):
        project = make_project()
        engine = ProjectPatchEngine()
        preview = engine.preview(project, make_patch())
        engine.apply(project, preview, approve(engine, preview))
        project._revision += 1
        rollback = engine.preview_rollback(project, "patch-health-001")
        self.assertEqual(rollback.status, PatchStatus.CONFLICT)
        self.assertEqual(rollback.issues[0].code, "rollback_revision_mismatch")


if __name__ == "__main__":
    unittest.main()
