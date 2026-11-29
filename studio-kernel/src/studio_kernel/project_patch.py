"""Approval-gated, in-memory ProjectPatch preview/apply/rollback engine.

The engine deliberately knows no domain-specific fields. It applies generic
JSON Pointer replace/add/remove operations and delegates project-specific
schema rules to optional validators supplied by the host application.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import threading
import uuid
from dataclasses import dataclass, replace
from enum import Enum
from importlib import resources
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from .models import ObjectRelation, ObjectRelationType, validate_object_id


class PatchStatus(str, Enum):
    READY = "ready"
    CONFLICT = "conflict"
    INVALID = "invalid"
    ALREADY_APPLIED = "already_applied"
    APPROVAL_REQUIRED = "approval_required"
    REJECTED = "rejected"
    APPLIED = "applied"
    ROLLBACK_UNAVAILABLE = "rollback_unavailable"


class PatchOperationType(str, Enum):
    REPLACE = "replace"
    ADD = "add"
    REMOVE = "remove"


_ALLOWED_PRECONDITIONS = frozenset(
    (
        "target_exists",
        "project_revision_matches",
        "target_revision_matches",
        "schema_valid",
        "references_valid",
        "dependencies_valid",
    )
)


class ProjectPatchValidationError(ValueError):
    """Raised when a ProjectPatch payload violates its versioned contract."""


class _PathConflict(ValueError):
    """An operation cannot be applied without guessing or overwriting."""


class _InvalidOperation(ValueError):
    """An operation is malformed or violates generic JSON field typing."""


@dataclass(frozen=True)
class PatchTarget:
    object_id: str
    expected_revision: int

    def __post_init__(self) -> None:
        validate_object_id(self.object_id, "target.objectId")
        if (
            isinstance(self.expected_revision, bool)
            or not isinstance(self.expected_revision, int)
            or self.expected_revision < 1
        ):
            raise ValueError("target.expectedRevision must be an integer >= 1")


@dataclass(frozen=True)
class PatchOperation:
    op: PatchOperationType
    path: str
    value: Any = None
    expected_value_hash: Optional[str] = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "op", PatchOperationType(self.op))
        except (TypeError, ValueError) as exc:
            raise ValueError("op must be replace, add, or remove") from exc

        _parse_pointer(self.path)
        if self.op == PatchOperationType.REMOVE:
            if self.value is not None:
                raise ValueError("remove operations must not carry a value")
        else:
            _assert_json_value(self.value)

        if self.expected_value_hash is not None:
            if self.op == PatchOperationType.ADD:
                raise ValueError("add operations cannot have expectedValueHash")
            if not re.fullmatch(r"[0-9a-f]{64}", self.expected_value_hash):
                raise ValueError("expectedValueHash must be a lowercase SHA-256 hex digest")

        object.__setattr__(self, "value", copy.deepcopy(self.value))


@dataclass(frozen=True)
class ProjectPatch:
    patch_id: str
    project_id: str
    base_project_revision: int
    target: PatchTarget
    operations: Tuple[PatchOperation, ...]
    preconditions: Tuple[str, ...] = (
        "target_exists",
        "project_revision_matches",
        "target_revision_matches",
        "schema_valid",
        "references_valid",
        "dependencies_valid",
    )
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.patch_id, str) or not self.patch_id.strip():
            raise ValueError("patchId must be a non-empty string")
        validate_object_id(self.project_id, "projectId")
        if (
            isinstance(self.base_project_revision, bool)
            or not isinstance(self.base_project_revision, int)
            or self.base_project_revision < 0
        ):
            raise ValueError("baseProjectRevision must be an integer >= 0")
        if not isinstance(self.target, PatchTarget):
            raise ValueError("target must be a PatchTarget")
        operations = tuple(self.operations)
        if not operations or any(not isinstance(item, PatchOperation) for item in operations):
            raise ValueError("operations must contain at least one PatchOperation")
        preconditions = tuple(self.preconditions)
        if any(not isinstance(item, str) or item not in _ALLOWED_PRECONDITIONS for item in preconditions):
            raise ValueError("preconditions contain an unsupported precondition")
        if len(set(preconditions)) != len(preconditions):
            raise ValueError("preconditions must not contain duplicates")
        if set(preconditions) != _ALLOWED_PRECONDITIONS:
            raise ValueError(
                "preconditions must declare all mandatory safety checks; they cannot be disabled"
            )
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        object.__setattr__(self, "operations", operations)
        object.__setattr__(self, "preconditions", preconditions)


@dataclass(frozen=True)
class PatchIssue:
    code: str
    message: str
    suggestion: str
    path: Optional[str] = None


@dataclass(frozen=True)
class PatchDiffEntry:
    op: str
    path: str
    before_exists: bool
    before_value: Any = None
    after_exists: bool = False
    after_value: Any = None


@dataclass(frozen=True)
class PatchReadback:
    path: str
    exists: bool
    actual_value: Any = None


@dataclass(frozen=True)
class PatchApproval:
    approval_id: str
    preview_id: str
    preview_digest: str
    approved: bool
    approved_by: str


@dataclass(frozen=True)
class PatchApplyResult:
    status: PatchStatus
    patch_id: str
    project_id: str
    project_revision: int
    target_revision: Optional[int]
    readback: Tuple[PatchReadback, ...] = ()
    affected_objects: Tuple[str, ...] = ()
    issues: Tuple[PatchIssue, ...] = ()
    rollback_available: bool = False
    replayed: bool = False


@dataclass(frozen=True)
class PatchPreview:
    patch: ProjectPatch
    preview_id: str
    preview_digest: str
    status: PatchStatus
    diff: Tuple[PatchDiffEntry, ...] = ()
    affected_objects: Tuple[str, ...] = ()
    issues: Tuple[PatchIssue, ...] = ()
    approval_required: bool = True
    rollback_of: Optional[str] = None
    applied_result: Optional[PatchApplyResult] = None


@dataclass(frozen=True)
class RollbackPreviewResult:
    status: PatchStatus
    preview: Optional[PatchPreview] = None
    issues: Tuple[PatchIssue, ...] = ()


@dataclass(frozen=True)
class ProjectSnapshot:
    project_id: str
    revision: int
    objects: Mapping[str, Mapping[str, Any]]
    object_revisions: Mapping[str, int]
    relations: Tuple[ObjectRelation, ...] = ()


class InMemoryProject:
    """Small compare-and-swap project store used by tests and pure-logic hosts.

    It is intentionally not a filesystem or database adapter. A production
    adapter must provide equivalent atomic revision and snapshot checks.
    """

    def __init__(
        self,
        project_id: str,
        revision: int,
        objects: Mapping[str, Mapping[str, Any]],
        object_revisions: Optional[Mapping[str, int]] = None,
        relations: Sequence[ObjectRelation] = (),
    ) -> None:
        validate_object_id(project_id, "projectId")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValueError("project revision must be an integer >= 0")
        if not isinstance(objects, Mapping):
            raise ValueError("objects must be a mapping")
        copied_objects: Dict[str, Dict[str, Any]] = {}
        for object_id, value in objects.items():
            validate_object_id(object_id, "objectId")
            if not isinstance(value, Mapping):
                raise ValueError("each project object must be a JSON object")
            _assert_json_value(dict(value))
            copied_objects[object_id] = copy.deepcopy(dict(value))

        revisions = dict(object_revisions or {})
        for object_id in copied_objects:
            revisions.setdefault(object_id, 1)
        if set(revisions) != set(copied_objects):
            raise ValueError("objectRevisions must contain exactly the project object IDs")
        for object_id, object_revision in revisions.items():
            if (
                isinstance(object_revision, bool)
                or not isinstance(object_revision, int)
                or object_revision < 1
            ):
                raise ValueError("object revision for {} must be an integer >= 1".format(object_id))
        relation_values = tuple(relations)
        if any(not isinstance(item, ObjectRelation) for item in relation_values):
            raise ValueError("relations must contain ObjectRelation values")

        self.project_id = project_id
        self._revision = revision
        self._objects = copied_objects
        self._object_revisions = revisions
        self._relations = relation_values
        self._lock = threading.RLock()

    def snapshot(self) -> ProjectSnapshot:
        with self._lock:
            return ProjectSnapshot(
                project_id=self.project_id,
                revision=self._revision,
                objects=copy.deepcopy(self._objects),
                object_revisions=dict(self._object_revisions),
                relations=tuple(self._relations),
            )

    def read_object(self, object_id: str) -> Mapping[str, Any]:
        with self._lock:
            if object_id not in self._objects:
                raise KeyError(object_id)
            return copy.deepcopy(self._objects[object_id])

    def _commit(
        self,
        expected_revision: int,
        expected_snapshot_digest: str,
        candidate: ProjectSnapshot,
    ) -> bool:
        """Atomically commit only if both revision and complete snapshot match."""
        with self._lock:
            current = self.snapshot()
            if current.revision != expected_revision:
                return False
            if _snapshot_digest(current) != expected_snapshot_digest:
                return False
            if candidate.project_id != self.project_id or candidate.revision != expected_revision + 1:
                return False
            self._revision = candidate.revision
            self._objects = copy.deepcopy(dict(candidate.objects))
            self._object_revisions = dict(candidate.object_revisions)
            self._relations = tuple(candidate.relations)
            return True


@dataclass
class _PendingPatch:
    patch: ProjectPatch
    fingerprint: str
    base_snapshot: ProjectSnapshot
    base_digest: str
    candidate: ProjectSnapshot
    inverse_operations: Tuple[PatchOperation, ...]
    preview: PatchPreview


@dataclass
class _AppliedPatch:
    fingerprint: str
    patch: ProjectPatch
    result: PatchApplyResult
    preview_id: str
    diff: Tuple[PatchDiffEntry, ...]
    before_snapshot: Optional[ProjectSnapshot]
    inverse_operations: Optional[Tuple[PatchOperation, ...]]


ProjectValidator = Callable[[ProjectSnapshot], Optional[Iterable[PatchIssue]]]


class ProjectPatchEngine:
    """Deterministic patch engine with explicit approval and read-back gates."""

    def __init__(
        self,
        schema_validator: Optional[ProjectValidator] = None,
        reference_validator: Optional[ProjectValidator] = None,
        dependency_validator: Optional[ProjectValidator] = None,
        retain_snapshots: bool = True,
        retain_inverse_operations: bool = True,
    ) -> None:
        self._schema_validator = schema_validator
        self._reference_validator = reference_validator
        self._dependency_validator = dependency_validator
        self._retain_snapshots = bool(retain_snapshots)
        self._retain_inverse_operations = bool(retain_inverse_operations)
        self._pending: Dict[str, _PendingPatch] = {}
        self._approvals: Dict[str, PatchApproval] = {}
        self._applied: Dict[Tuple[str, str], _AppliedPatch] = {}
        self._lock = threading.RLock()

    def preview(self, project: InMemoryProject, patch: ProjectPatch) -> PatchPreview:
        if not isinstance(project, InMemoryProject):
            raise TypeError("project must implement the InMemoryProject contract")
        if not isinstance(patch, ProjectPatch):
            raise TypeError("patch must be a ProjectPatch")

        # Frozen dataclasses can still contain mutable nested values. Work from
        # a private copy so caller mutations cannot change the approved payload.
        patch = copy.deepcopy(patch)
        fingerprint = _patch_fingerprint(patch)
        key = (patch.project_id, patch.patch_id)
        with self._lock:
            previous = self._applied.get(key)
            if previous is not None:
                if previous.fingerprint != fingerprint:
                    return self._blocked_preview(
                        patch,
                        PatchStatus.CONFLICT,
                        PatchIssue(
                            "idempotency_key_reused",
                            "patchId has already been used for a different patch payload.",
                            "Use a new patchId; never change the meaning of an existing idempotency key.",
                        ),
                    )
                return PatchPreview(
                    patch=patch,
                    preview_id=previous.preview_id,
                    preview_digest="",
                    status=PatchStatus.ALREADY_APPLIED,
                    diff=previous.diff,
                    affected_objects=previous.result.affected_objects,
                    applied_result=copy.deepcopy(replace(previous.result, replayed=True)),
                )

        snapshot = project.snapshot()
        if project.project_id != patch.project_id:
            return self._blocked_preview(
                patch,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "project_id_mismatch",
                    "Patch projectId does not match the supplied project.",
                    "Resolve the intended project explicitly and rebuild the patch.",
                ),
            )
        if snapshot.revision != patch.base_project_revision:
            return self._blocked_preview(
                patch,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "project_revision_mismatch",
                    "Project revision is {}, but the patch was based on revision {}.".format(
                        snapshot.revision, patch.base_project_revision
                    ),
                    "Read the latest project revision and create a new preview. Do not overwrite automatically.",
                ),
            )
        if patch.target.object_id not in snapshot.objects:
            return self._blocked_preview(
                patch,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "target_not_found",
                    "Target object {} does not exist.".format(patch.target.object_id),
                    "Resolve the target by stable objectId again; do not guess by display name.",
                ),
            )
        actual_target_revision = snapshot.object_revisions[patch.target.object_id]
        if actual_target_revision != patch.target.expected_revision:
            return self._blocked_preview(
                patch,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "target_revision_mismatch",
                    "Target revision is {}, but expectedRevision is {}.".format(
                        actual_target_revision, patch.target.expected_revision
                    ),
                    "Read the current target revision and regenerate the patch against that revision.",
                ),
            )

        candidate_objects = copy.deepcopy(dict(snapshot.objects))
        target_data = candidate_objects[patch.target.object_id]
        diff_entries = []
        inverse_operations = []
        for operation in patch.operations:
            try:
                before_exists, before_value, after_exists, after_value, effective_path = _apply_operation(
                    target_data, operation
                )
            except _PathConflict as exc:
                return self._blocked_preview(
                    patch,
                    PatchStatus.CONFLICT,
                    PatchIssue(
                        "operation_conflict",
                        str(exc),
                        "Re-read the target field and choose an operation matching its current existence; do not force an overwrite.",
                        operation.path,
                    ),
                )
            except _InvalidOperation as exc:
                return self._blocked_preview(
                    patch,
                    PatchStatus.INVALID,
                    PatchIssue(
                        "invalid_operation",
                        str(exc),
                        "Correct the operation type or value type, then create a new patch preview.",
                        operation.path,
                    ),
                )

            diff_entries.append(
                PatchDiffEntry(
                    op=operation.op.value,
                    path=effective_path,
                    before_exists=before_exists,
                    before_value=copy.deepcopy(before_value),
                    after_exists=after_exists,
                    after_value=copy.deepcopy(after_value),
                )
            )
            inverse_operations.append(
                _inverse_operation(
                    operation, effective_path, before_exists, before_value, after_exists, after_value
                )
            )

        candidate_revisions = dict(snapshot.object_revisions)
        candidate_revisions[patch.target.object_id] = actual_target_revision + 1
        candidate = ProjectSnapshot(
            project_id=snapshot.project_id,
            revision=snapshot.revision + 1,
            objects=candidate_objects,
            object_revisions=candidate_revisions,
            relations=tuple(snapshot.relations),
        )

        validation_issues = self._validate_candidate(candidate)
        if validation_issues:
            return self._blocked_preview(patch, PatchStatus.INVALID, *validation_issues)

        affected = _affected_objects(snapshot, patch.target.object_id)
        base_digest = _snapshot_digest(snapshot)
        digest_payload = {
            "patchFingerprint": fingerprint,
            "baseSnapshotDigest": base_digest,
            "candidateSnapshotDigest": _snapshot_digest(candidate),
        }
        preview_digest = _hash_json(digest_payload)
        preview_id = "preview-" + preview_digest[:24]
        preview = PatchPreview(
            patch=patch,
            preview_id=preview_id,
            preview_digest=preview_digest,
            status=PatchStatus.READY,
            diff=tuple(diff_entries),
            affected_objects=affected,
            approval_required=True,
        )
        pending = _PendingPatch(
            patch=copy.deepcopy(patch),
            fingerprint=fingerprint,
            base_snapshot=copy.deepcopy(snapshot),
            base_digest=base_digest,
            candidate=copy.deepcopy(candidate),
            inverse_operations=copy.deepcopy(tuple(reversed(inverse_operations))),
            preview=copy.deepcopy(preview),
        )
        with self._lock:
            existing_pending = self._pending.get(preview_id)
            if existing_pending is not None and existing_pending.fingerprint != fingerprint:
                return self._blocked_preview(
                    patch,
                    PatchStatus.CONFLICT,
                    PatchIssue(
                        "preview_id_collision",
                        "The preview identifier is already bound to another patch.",
                        "Create a new patchId and request a fresh preview.",
                    ),
                )
            self._pending[preview_id] = pending
        return copy.deepcopy(preview)

    def approve(
        self,
        preview: PatchPreview,
        approved_by: str,
        approved: bool = True,
    ) -> PatchApproval:
        if not isinstance(preview, PatchPreview) or preview.status != PatchStatus.READY:
            raise ValueError("only a READY preview can be approved")
        if not isinstance(approved_by, str) or not approved_by.strip():
            raise ValueError("approved_by must identify the approving user")
        if not isinstance(approved, bool):
            raise ValueError("approved must be a boolean")
        with self._lock:
            pending = self._pending.get(preview.preview_id)
            if (
                pending is None
                or preview != pending.preview
                or _patch_fingerprint(preview.patch) != pending.fingerprint
            ):
                raise ValueError(
                    "preview is unknown, expired, or has been modified since it was generated"
                )
            approval = PatchApproval(
                approval_id="approval-" + uuid.uuid4().hex,
                preview_id=pending.preview.preview_id,
                preview_digest=pending.preview.preview_digest,
                approved=approved,
                approved_by=approved_by.strip(),
            )
            self._approvals[approval.approval_id] = approval
            return approval

    def apply(
        self,
        project: InMemoryProject,
        preview: PatchPreview,
        approval: Optional[PatchApproval] = None,
    ) -> PatchApplyResult:
        if not isinstance(project, InMemoryProject):
            raise TypeError("project must implement the InMemoryProject contract")
        if not isinstance(preview, PatchPreview):
            raise TypeError("preview must be a PatchPreview")

        supplied_patch = preview.patch
        key = (supplied_patch.project_id, supplied_patch.patch_id)
        try:
            supplied_fingerprint = _patch_fingerprint(supplied_patch)
        except (AttributeError, TypeError, ValueError):
            return self._failure_result(
                supplied_patch,
                project,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "preview_integrity_mismatch",
                    "The supplied patch payload is no longer valid JSON-compatible data.",
                    "Discard the modified preview and request a fresh preview; never mutate an approved preview.",
                ),
            )
        with self._lock:
            previous = self._applied.get(key)
            if previous is not None:
                if previous.fingerprint != supplied_fingerprint:
                    return self._failure_result(
                        supplied_patch,
                        project,
                        PatchStatus.CONFLICT,
                        PatchIssue(
                            "idempotency_key_reused",
                            "patchId has already been used for a different patch payload.",
                            "Use a new patchId; do not mutate a previously applied operation.",
                        ),
                    )
                return copy.deepcopy(replace(previous.result, replayed=True))

        if preview.status != PatchStatus.READY:
            if preview.status == PatchStatus.ALREADY_APPLIED and preview.applied_result is not None:
                return copy.deepcopy(replace(preview.applied_result, replayed=True))
            issue = preview.issues or (
                PatchIssue(
                    "preview_not_ready",
                    "Only a READY preview can be applied.",
                    "Resolve all preview conflicts and validation errors first.",
                ),
            )
            return self._failure_result(supplied_patch, project, preview.status, *issue)

        with self._lock:
            pending = self._pending.get(preview.preview_id)
            stored_approval = (
                self._approvals.get(approval.approval_id)
                if isinstance(approval, PatchApproval)
                else None
            )
        if (
            pending is None
            or preview != pending.preview
            or supplied_fingerprint != pending.fingerprint
        ):
            return self._failure_result(
                supplied_patch,
                project,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "preview_integrity_mismatch",
                    "The supplied preview does not exactly match the engine-owned preview.",
                    "Discard the altered preview and request a fresh preview; approval is valid only for the exact generated diff.",
                ),
            )

        # From here on, use only the engine-owned canonical payload.
        patch = pending.patch
        canonical_preview = pending.preview
        if approval is None:
            return self._failure_result(
                patch,
                project,
                PatchStatus.APPROVAL_REQUIRED,
                PatchIssue(
                    "approval_required",
                    "The patch has not received explicit approval.",
                    "Show the semantic diff and affected objects, then obtain explicit user approval.",
                ),
            )
        if (
            stored_approval != approval
            or not isinstance(approval, PatchApproval)
            or approval.preview_id != canonical_preview.preview_id
            or approval.preview_digest != canonical_preview.preview_digest
        ):
            return self._failure_result(
                patch,
                project,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "approval_mismatch",
                    "Approval is not bound to this exact preview.",
                    "Approve the latest preview; approval cannot be reused for a different patch or project state.",
                ),
            )
        if not approval.approved:
            return self._failure_result(
                patch,
                project,
                PatchStatus.REJECTED,
                PatchIssue(
                    "approval_rejected",
                    "The approving user rejected this patch.",
                    "No project state was changed. Revise the patch only if the user requests it.",
                ),
            )

        current = project.snapshot()
        if (
            current.revision != pending.base_snapshot.revision
            or _snapshot_digest(current) != pending.base_digest
        ):
            return self._failure_result(
                patch,
                project,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "project_changed_after_preview",
                    "The project changed after preview and before application.",
                    "Discard this approval, read the latest project, and generate a new preview for explicit approval.",
                ),
            )
        if not project._commit(
            pending.base_snapshot.revision,
            pending.base_digest,
            pending.candidate,
        ):
            return self._failure_result(
                patch,
                project,
                PatchStatus.CONFLICT,
                PatchIssue(
                    "concurrent_commit_conflict",
                    "The project changed during the atomic commit check.",
                    "Re-read the latest project revision and create a new patch preview.",
                ),
            )

        committed = project.snapshot()
        readback = tuple(
            PatchReadback(
                path=diff.path,
                exists=_path_exists(committed.objects[patch.target.object_id], diff.path),
                actual_value=_path_value_or_none(
                    committed.objects[patch.target.object_id], diff.path
                ),
            )
            for diff in canonical_preview.diff
        )
        rollback_available = self._retain_snapshots or self._retain_inverse_operations
        result = PatchApplyResult(
            status=PatchStatus.APPLIED,
            patch_id=patch.patch_id,
            project_id=patch.project_id,
            project_revision=committed.revision,
            target_revision=committed.object_revisions[patch.target.object_id],
            readback=readback,
            affected_objects=canonical_preview.affected_objects,
            rollback_available=rollback_available,
        )
        record = _AppliedPatch(
            fingerprint=pending.fingerprint,
            patch=patch,
            result=copy.deepcopy(result),
            preview_id=canonical_preview.preview_id,
            diff=copy.deepcopy(canonical_preview.diff),
            before_snapshot=pending.base_snapshot if self._retain_snapshots else None,
            inverse_operations=(
                pending.inverse_operations if self._retain_inverse_operations else None
            ),
        )
        with self._lock:
            self._applied[key] = record
        return copy.deepcopy(result)

    def preview_rollback(
        self,
        project: InMemoryProject,
        patch_id: str,
    ) -> RollbackPreviewResult:
        key = (project.project_id, patch_id)
        with self._lock:
            record = self._applied.get(key)
        if record is None:
            return RollbackPreviewResult(
                PatchStatus.ROLLBACK_UNAVAILABLE,
                issues=(
                    PatchIssue(
                        "patch_not_applied",
                        "No applied patch with this patchId is recorded by this engine.",
                        "Only patches applied and recorded by this engine can be rolled back.",
                    ),
                ),
            )
        if record.before_snapshot is None and record.inverse_operations is None:
            return RollbackPreviewResult(
                PatchStatus.ROLLBACK_UNAVAILABLE,
                issues=(
                    PatchIssue(
                        "rollback_material_unavailable",
                        "Neither an original snapshot nor explicit inverse operations were retained.",
                        "Enable snapshot retention or inverse-operation retention before applying future patches.",
                    ),
                ),
            )

        current = project.snapshot()
        target_id = record.patch.target.object_id
        if target_id is None or target_id not in current.objects:
            return RollbackPreviewResult(
                PatchStatus.CONFLICT,
                issues=(
                    PatchIssue(
                        "rollback_target_missing",
                        "The original target no longer exists.",
                        "Restore or explicitly resolve the target object before attempting rollback.",
                    ),
                ),
            )
        if (
            current.revision != record.result.project_revision
            or current.object_revisions[target_id] != record.result.target_revision
        ):
            return RollbackPreviewResult(
                PatchStatus.CONFLICT,
                issues=(
                    PatchIssue(
                        "rollback_revision_mismatch",
                        "The project or target changed after the original patch was applied.",
                        "Do not roll back over newer work. Review the current state and create a new corrective patch.",
                    ),
                ),
            )

        if record.inverse_operations is not None:
            rollback_operations = record.inverse_operations
        else:
            before_data = record.before_snapshot.objects[target_id]
            current_data = current.objects[target_id]
            rollback_operations = tuple(_diff_to_operations(current_data, before_data))
        if not rollback_operations:
            return RollbackPreviewResult(
                PatchStatus.ROLLBACK_UNAVAILABLE,
                issues=(
                    PatchIssue(
                        "rollback_has_no_inverse",
                        "The retained snapshot produces no reversible field operations.",
                        "No rollback is necessary because the target already matches its original values.",
                    ),
                ),
            )

        rollback_patch = ProjectPatch(
            patch_id="rollback-{}-r{}".format(patch_id, current.revision),
            project_id=current.project_id,
            base_project_revision=current.revision,
            target=PatchTarget(
                object_id=target_id,
                expected_revision=current.object_revisions[target_id],
            ),
            operations=tuple(rollback_operations),
            reason="Rollback of applied patch {}".format(patch_id),
        )
        preview = self.preview(project, rollback_patch)
        rollback_preview = replace(preview, rollback_of=patch_id)
        if rollback_preview.status == PatchStatus.READY:
            with self._lock:
                pending = self._pending.get(rollback_preview.preview_id)
                if pending is None or pending.preview != preview:
                    return RollbackPreviewResult(
                        PatchStatus.CONFLICT,
                        issues=(
                            PatchIssue(
                                "rollback_preview_missing",
                                "The rollback preview is not bound to the engine's pending preview.",
                                "Generate a fresh rollback preview and obtain approval for that exact result.",
                            ),
                        ),
                    )
                pending.preview = copy.deepcopy(rollback_preview)
        return RollbackPreviewResult(
            status=rollback_preview.status,
            preview=rollback_preview,
            issues=rollback_preview.issues,
        )

    def rollback_available(self, project_id: str, patch_id: str) -> bool:
        with self._lock:
            record = self._applied.get((project_id, patch_id))
            return bool(
                record is not None
                and (record.before_snapshot is not None or record.inverse_operations is not None)
            )

    def _validate_candidate(self, candidate: ProjectSnapshot) -> Tuple[PatchIssue, ...]:
        issues = []
        issues.extend(_default_schema_issues(candidate))
        issues.extend(_default_reference_issues(candidate))
        issues.extend(_default_dependency_issues(candidate))
        issues.extend(_run_validator("schema", self._schema_validator, candidate))
        issues.extend(_run_validator("reference", self._reference_validator, candidate))
        issues.extend(_run_validator("dependency", self._dependency_validator, candidate))
        return tuple(issues)

    def _blocked_preview(
        self,
        patch: ProjectPatch,
        status: PatchStatus,
        *issues: PatchIssue,
    ) -> PatchPreview:
        return PatchPreview(
            patch=patch,
            preview_id="",
            preview_digest="",
            status=status,
            issues=tuple(issues),
        )

    def _failure_result(
        self,
        patch: ProjectPatch,
        project: InMemoryProject,
        status: PatchStatus,
        *issues: PatchIssue,
    ) -> PatchApplyResult:
        snapshot = project.snapshot()
        return PatchApplyResult(
            status=status,
            patch_id=patch.patch_id,
            project_id=patch.project_id,
            project_revision=snapshot.revision,
            target_revision=snapshot.object_revisions.get(patch.target.object_id),
            issues=tuple(issues),
        )


def project_patch_to_dict(patch: ProjectPatch) -> dict:
    if not isinstance(patch, ProjectPatch):
        raise TypeError("patch must be a ProjectPatch")
    operations = []
    for operation in patch.operations:
        item = {"op": operation.op.value, "path": operation.path}
        if operation.op != PatchOperationType.REMOVE:
            item["value"] = copy.deepcopy(operation.value)
        if operation.expected_value_hash is not None:
            item["expectedValueHash"] = operation.expected_value_hash
        operations.append(item)
    return {
        "patchId": patch.patch_id,
        "projectId": patch.project_id,
        "baseProjectRevision": patch.base_project_revision,
        "target": {
            "objectId": patch.target.object_id,
            "expectedRevision": patch.target.expected_revision,
        },
        "operations": operations,
        "preconditions": list(patch.preconditions),
        "reason": patch.reason,
    }


def project_patch_from_dict(payload: Mapping[str, Any]) -> ProjectPatch:
    validate_project_patch(payload)
    target = payload["target"]
    operations = []
    for item in payload["operations"]:
        operations.append(
            PatchOperation(
                op=PatchOperationType(item["op"]),
                path=item["path"],
                value=item.get("value"),
                expected_value_hash=item.get("expectedValueHash"),
            )
        )
    return ProjectPatch(
        patch_id=payload["patchId"],
        project_id=payload["projectId"],
        base_project_revision=payload["baseProjectRevision"],
        target=PatchTarget(
            object_id=target["objectId"],
            expected_revision=target["expectedRevision"],
        ),
        operations=tuple(operations),
        preconditions=tuple(payload.get("preconditions", ())),
        reason=payload["reason"],
    )


def load_project_patch_schema() -> Mapping[str, Any]:
    path = resources.files("studio_kernel").joinpath(
        "schemas", "project_patch.schema.json"
    )
    return json.loads(path.read_text(encoding="utf-8"))


def validate_project_patch(value: Any) -> Mapping[str, Any]:
    from jsonschema import Draft202012Validator

    payload = project_patch_to_dict(value) if isinstance(value, ProjectPatch) else value
    if not isinstance(payload, Mapping):
        raise ProjectPatchValidationError("ProjectPatch payload must be an object")
    schema = load_project_patch_schema()
    errors = sorted(
        Draft202012Validator(schema).iter_errors(dict(payload)),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        messages = []
        for error in errors:
            path = "/" + "/".join(str(part) for part in error.absolute_path)
            messages.append("{}: {}".format(path, error.message))
        raise ProjectPatchValidationError("; ".join(messages))
    return dict(payload)


def _parse_pointer(path: str) -> Tuple[str, ...]:
    if not isinstance(path, str) or not path.startswith("/") or path == "":
        raise ValueError("path must be a non-root JSON Pointer beginning with '/'")
    tokens = []
    for raw in path[1:].split("/"):
        if re.search(r"~(?![01])", raw):
            raise ValueError("path contains an invalid JSON Pointer escape")
        tokens.append(raw.replace("~1", "/").replace("~0", "~"))
    return tuple(tokens)


def _assert_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("{} must not contain NaN or infinity".format(path))
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_json_value(item, "{}[{}]".format(path, index))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("{} contains a non-string object key".format(path))
            _assert_json_value(item, "{}/{}".format(path, key))
        return
    raise ValueError("{} contains a non-JSON value of type {}".format(path, type(value).__name__))


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _hash_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _snapshot_payload(snapshot: ProjectSnapshot) -> dict:
    return {
        "projectId": snapshot.project_id,
        "revision": snapshot.revision,
        "objects": copy.deepcopy(dict(snapshot.objects)),
        "objectRevisions": dict(snapshot.object_revisions),
        "relations": [
            {
                "sourceObjectId": item.source_object_id,
                "targetObjectId": item.target_object_id,
                "relationType": item.relation_type.value,
            }
            for item in snapshot.relations
        ],
    }


def _snapshot_digest(snapshot: ProjectSnapshot) -> str:
    return _hash_json(_snapshot_payload(snapshot))


def _patch_fingerprint(patch: ProjectPatch) -> str:
    return _hash_json(project_patch_to_dict(patch))


def _list_index(token: str, length: int, allow_end: bool = False) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]*", token):
        raise _PathConflict("array path segment {!r} is not a canonical non-negative index".format(token))
    index = int(token)
    upper = length if allow_end else length - 1
    if index < 0 or index > upper:
        raise _PathConflict("array index {} is outside the valid range".format(index))
    return index


def _resolve_parent(root: Any, tokens: Tuple[str, ...]) -> Tuple[Any, str]:
    current = root
    for token in tokens[:-1]:
        if isinstance(current, dict):
            if token not in current:
                raise _PathConflict("parent path segment {!r} does not exist".format(token))
            current = current[token]
        elif isinstance(current, list):
            current = current[_list_index(token, len(current))]
        else:
            raise _PathConflict("path traverses through a non-container value")
    if not isinstance(current, (dict, list)):
        raise _PathConflict("path parent is not an object or array")
    return current, tokens[-1]


def _read_path(root: Any, path: str) -> Tuple[bool, Any]:
    current = root
    for token in _parse_pointer(path):
        if isinstance(current, dict):
            if token not in current:
                return False, None
            current = current[token]
        elif isinstance(current, list):
            try:
                current = current[_list_index(token, len(current))]
            except _PathConflict:
                return False, None
        else:
            return False, None
    return True, copy.deepcopy(current)


def _path_exists(root: Any, path: str) -> bool:
    return _read_path(root, path)[0]


def _path_value_or_none(root: Any, path: str) -> Any:
    return _read_path(root, path)[1]


def _apply_operation(
    root: Dict[str, Any],
    operation: PatchOperation,
) -> Tuple[bool, Any, bool, Any, str]:
    tokens = _parse_pointer(operation.path)
    parent, final = _resolve_parent(root, tokens)
    effective_path = operation.path

    if isinstance(parent, dict):
        before_exists = final in parent
        before_value = copy.deepcopy(parent.get(final))
    elif operation.op == PatchOperationType.ADD:
        # JSON Patch add inserts into arrays. The '-' token means append.
        index = len(parent) if final == "-" else _list_index(
            final, len(parent), allow_end=True
        )
        before_exists = False
        before_value = None
        if final == "-":
            effective_path = operation.path[:-1] + str(index)
    else:
        index = _list_index(final, len(parent))
        before_exists = True
        before_value = copy.deepcopy(parent[index])

    if operation.expected_value_hash is not None:
        if not before_exists:
            raise _PathConflict("expectedValueHash was supplied but the target path does not exist")
        if _hash_json(before_value) != operation.expected_value_hash:
            raise _PathConflict("expectedValueHash does not match the current value")

    if operation.op == PatchOperationType.REPLACE:
        if not before_exists:
            raise _PathConflict("replace target path does not exist")
        if type(before_value) is not type(operation.value):
            raise _InvalidOperation(
                "replace value type {} does not match existing field type {}".format(
                    type(operation.value).__name__, type(before_value).__name__
                )
            )
        if isinstance(parent, dict):
            parent[final] = copy.deepcopy(operation.value)
        else:
            parent[_list_index(final, len(parent))] = copy.deepcopy(operation.value)

    elif operation.op == PatchOperationType.ADD:
        if isinstance(parent, dict):
            if before_exists:
                raise _PathConflict("add target path already exists; refusing to overwrite it")
            parent[final] = copy.deepcopy(operation.value)
        else:
            index = len(parent) if final == "-" else _list_index(final, len(parent), allow_end=True)
            parent.insert(index, copy.deepcopy(operation.value))

    elif operation.op == PatchOperationType.REMOVE:
        if not before_exists:
            raise _PathConflict("remove target path does not exist")
        if isinstance(parent, dict):
            del parent[final]
        else:
            del parent[_list_index(final, len(parent))]

    after_exists, after_value = _read_path(root, effective_path)
    return before_exists, before_value, after_exists, after_value, effective_path


def _inverse_operation(
    operation: PatchOperation,
    effective_path: str,
    before_exists: bool,
    before_value: Any,
    after_exists: bool,
    after_value: Any,
) -> PatchOperation:
    if operation.op == PatchOperationType.REPLACE:
        return PatchOperation(
            PatchOperationType.REPLACE,
            effective_path,
            before_value,
            expected_value_hash=_hash_json(after_value),
        )
    if operation.op == PatchOperationType.ADD:
        return PatchOperation(
            PatchOperationType.REMOVE,
            effective_path,
            expected_value_hash=_hash_json(after_value),
        )
    if not before_exists:
        raise _InvalidOperation("cannot derive a safe inverse for the remove operation")
    # For array removal, the same index may still exist because later elements
    # shift left. Adding the removed value at that index restores the array.
    return PatchOperation(PatchOperationType.ADD, effective_path, before_value)

def _default_schema_issues(snapshot: ProjectSnapshot) -> Tuple[PatchIssue, ...]:
    issues = []
    for object_id, value in snapshot.objects.items():
        if not isinstance(value, dict):
            issues.append(
                PatchIssue(
                    "schema_root_not_object",
                    "Object {} must remain a JSON object.".format(object_id),
                    "Restore the object root to a JSON object; domain-specific schemas are supplied by the host.",
                    "/objects/{}".format(object_id),
                )
            )
            continue
        try:
            _assert_json_value(value)
        except ValueError as exc:
            issues.append(
                PatchIssue(
                    "schema_non_json_value",
                    str(exc),
                    "Use JSON-compatible values only. Add domain-specific validation through schema_validator.",
                    "/objects/{}".format(object_id),
                )
            )
    return tuple(issues)


def _default_reference_issues(snapshot: ProjectSnapshot) -> Tuple[PatchIssue, ...]:
    issues = []
    for relation in snapshot.relations:
        if relation.source_object_id not in snapshot.objects:
            issues.append(
                PatchIssue(
                    "reference_source_missing",
                    "Relation source {} does not exist.".format(relation.source_object_id),
                    "Restore or remove the invalid relation explicitly.",
                )
            )
        if relation.target_object_id not in snapshot.objects:
            issues.append(
                PatchIssue(
                    "reference_target_missing",
                    "Relation target {} does not exist.".format(relation.target_object_id),
                    "Restore the referenced object or revise the relation; do not silently drop it.",
                )
            )
    return tuple(issues)


def _default_dependency_issues(snapshot: ProjectSnapshot) -> Tuple[PatchIssue, ...]:
    graph: Dict[str, list] = {}
    for relation in snapshot.relations:
        if relation.relation_type == ObjectRelationType.DEPENDS_ON:
            graph.setdefault(relation.source_object_id, []).append(relation.target_object_id)

    visiting = set()
    visited = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for dependency in graph.get(node, []):
            if visit(dependency):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    for node in sorted(graph):
        if visit(node):
            return (
                PatchIssue(
                    "dependency_cycle",
                    "Candidate project contains a depends_on cycle involving {}.".format(node),
                    "Break the dependency cycle and preview the patch again.",
                ),
            )
    return ()


def _run_validator(
    name: str,
    validator: Optional[ProjectValidator],
    snapshot: ProjectSnapshot,
) -> Tuple[PatchIssue, ...]:
    if validator is None:
        return ()
    try:
        result = validator(copy.deepcopy(snapshot))
        if result is None:
            return ()
        issues = tuple(result)
        if any(not isinstance(item, PatchIssue) for item in issues):
            return (
                PatchIssue(
                    "{}_validator_contract_error".format(name),
                    "{} validator must return PatchIssue values.".format(name),
                    "Fix the validator contract; validation failures must be explicit.",
                ),
            )
        return issues
    except Exception as exc:
        return (
            PatchIssue(
                "{}_validator_failed".format(name),
                "{} validator raised {}: {}".format(name, type(exc).__name__, exc),
                "Resolve the validator failure. A failed validator never authorizes a write.",
            ),
        )


def _affected_objects(snapshot: ProjectSnapshot, target_id: str) -> Tuple[str, ...]:
    affected = {target_id}
    for relation in snapshot.relations:
        if relation.source_object_id == target_id:
            affected.add(relation.target_object_id)
        if relation.target_object_id == target_id:
            affected.add(relation.source_object_id)
    return tuple(sorted(affected))


def _escape_pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _diff_to_operations(current: Any, desired: Any, path: str = "") -> Sequence[PatchOperation]:
    operations = []
    if current == desired:
        return operations
    if isinstance(current, dict) and isinstance(desired, dict):
        for key in sorted(set(current) - set(desired)):
            child_path = path + "/" + _escape_pointer_token(key)
            operations.append(
                PatchOperation(
                    PatchOperationType.REMOVE,
                    child_path,
                    expected_value_hash=_hash_json(current[key]),
                )
            )
        for key in sorted(set(desired) - set(current)):
            child_path = path + "/" + _escape_pointer_token(key)
            operations.append(
                PatchOperation(PatchOperationType.ADD, child_path, desired[key])
            )
        for key in sorted(set(current) & set(desired)):
            child_path = path + "/" + _escape_pointer_token(key)
            operations.extend(_diff_to_operations(current[key], desired[key], child_path))
        return operations
    if not path:
        raise ValueError("cannot replace a project object root with a non-object value")
    return [
        PatchOperation(
            PatchOperationType.REPLACE,
            path,
            desired,
            expected_value_hash=_hash_json(current),
        )
    ]
