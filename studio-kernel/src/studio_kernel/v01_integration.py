"""Read-only integration between V0.1 creature projects and Studio Kernel."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Optional, Tuple

from .core import CoreKernel, ObjectResolutionError, TaskRequest
from .models import (
    CapabilityCost,
    ContextClass,
    ObjectReference,
    ObjectRegistry,
    ObjectSource,
    ObjectSourceType,
    ProjectObject,
    ProjectType,
    validate_object_id,
)
from .module_models import ModuleManifest
from .registry import ModuleRegistry
from .resolver import ModuleResolver, ResolutionResult


class OperationMode(str, Enum):
    """Allowed task modes at this integration boundary."""

    READ_ONLY = "read_only"
    PLAN_ONLY = "plan_only"
    WRITE = "write"


class TaskRouteStatus(str, Enum):
    READY = "ready"
    PLAN_ONLY = "plan_only"
    DENIED = "denied"
    BLOCKED = "blocked"
    SELECTION_REQUIRED = "selection_required"


@dataclass(frozen=True)
class V01ProjectSnapshot:
    """A normalized, read-only view of one V0.1 generated project file."""

    object_registry: ObjectRegistry
    resource_references: Tuple[str, ...]
    source_reference: str
    revision_is_synthetic: bool


@dataclass(frozen=True)
class TaskRouteResult:
    """Result of one combined task-routing and capability-check operation."""

    status: TaskRouteStatus
    project_id: Optional[str] = None
    target: Optional[ProjectObject] = None
    candidate_objects: Tuple[ProjectObject, ...] = ()
    summary: Mapping[str, Any] = field(default_factory=dict)
    resource_references: Tuple[str, ...] = ()
    capability_resolution: Optional[ResolutionResult] = None
    reason_code: Optional[str] = None
    message: Optional[str] = None


def _stable_slug(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("{} must be a non-empty string".format(field_name))
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    if not slug or not slug[0].isalpha():
        raise ValueError("{} cannot be converted to a stable object identifier".format(field_name))
    return slug


def _safe_resource_reference(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("resource reference must be a non-empty relative path")
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        path.is_absolute()
        or path.as_posix() in {"", "."}
        or ".." in path.parts
        or ":" in path.parts[0]
    ):
        raise ValueError("resource reference must remain inside the project directory")
    return path.as_posix()


class V01ProjectReader:
    """Maps generated V0.1 creature-project.json data to existing kernel contracts."""

    def read_file(self, path: str | Path) -> V01ProjectSnapshot:
        project_path = Path(path)
        if project_path.name != "creature-project.json":
            raise ValueError("V0.1 reader only accepts creature-project.json")
        try:
            content = project_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError("cannot read creature-project.json: {}".format(exc)) from exc
        return self.read_text(content)

    def read_text(
        self,
        content: str | Mapping[str, Any],
        source_reference: str = "v0.1/creature-project.json",
    ) -> V01ProjectSnapshot:
        if isinstance(content, str):
            try:
                payload = json.loads(content)
            except json.JSONDecodeError as exc:
                raise ValueError("creature-project.json is not valid JSON") from exc
        elif isinstance(content, Mapping):
            payload = dict(content)
        else:
            raise TypeError("project content must be JSON text or a mapping")

        if not isinstance(payload, Mapping):
            raise ValueError("creature-project.json must contain a JSON object")
        project = payload.get("project")
        creature = payload.get("creature")
        if not isinstance(project, Mapping) or not isinstance(creature, Mapping):
            raise ValueError("V0.1 project and creature objects are required")

        mod_id = project.get("modId")
        creature_id = creature.get("id")
        display_name = creature.get("displayName")
        schema_version = payload.get("schemaVersion")
        if not isinstance(mod_id, str) or not isinstance(creature_id, str):
            raise ValueError("project.modId and creature.id are required")
        if not isinstance(display_name, str) or not display_name.strip():
            raise ValueError("creature.displayName is required")
        if not isinstance(schema_version, str) or not schema_version.strip():
            raise ValueError("schemaVersion is required")
        if not isinstance(source_reference, str) or not source_reference.strip():
            raise ValueError("source_reference must be a non-empty string")

        explicit_project_id = payload.get("projectId") or project.get("projectId")
        project_id = (
            validate_object_id(explicit_project_id, "projectId")
            if explicit_project_id
            else "project-" + _stable_slug(mod_id, "project.modId")
        )
        object_id = "entity-" + _stable_slug(creature_id, "creature.id")

        revision = creature.get("objectRevision", payload.get("objectRevision"))
        revision_is_synthetic = revision is None
        if revision is None:
            revision = 1

        localized_name = creature.get("localizedName")
        if localized_name is None:
            localized_name = {"en-US": display_name}
        if not isinstance(localized_name, Mapping):
            raise ValueError("creature.localizedName must be a locale-to-name mapping")

        model = creature.get("model")
        if not isinstance(model, Mapping):
            raise ValueError("creature.model is required")
        resource_references = ()
        model_file = model.get("file")
        if model_file is not None:
            resource_references = (_safe_resource_reference(model_file),)

        obj = ProjectObject(
            object_id=object_id,
            project_id=project_id,
            kind="entity",
            schema_version=schema_version,
            object_revision=revision,
            source=ObjectSource(
                ObjectSourceType.IMPORTED,
                reference=source_reference,
            ),
            localized_name=dict(localized_name),
        )
        registry = ObjectRegistry(project_id=project_id, objects=(obj,))
        return V01ProjectSnapshot(
            object_registry=registry,
            resource_references=tuple(dict.fromkeys(resource_references)),
            source_reference=source_reference,
            revision_is_synthetic=revision_is_synthetic,
        )

    @staticmethod
    def search_resources(
        snapshot: V01ProjectSnapshot, query: str = ""
    ) -> Tuple[str, ...]:
        if not isinstance(query, str):
            raise TypeError("resource query must be a string")
        needle = query.strip().casefold()
        if not needle:
            return snapshot.resource_references
        return tuple(
            item
            for item in snapshot.resource_references
            if needle in item.casefold()
        )


def register_v01_readonly_adapter(registry: ModuleRegistry) -> ModuleManifest:
    """Register only the V0.1 object-inspection and resource-reference capabilities."""
    return registry.register(
        ModuleManifest(
            module_id="adapter.v01-project-reader",
            version="0.1.0",
            domain="entity",
            project_types=(ProjectType.MOD_PROJECT,),
            object_kinds=("entity",),
            capabilities=("entity.inspect", "asset.reference.search"),
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            risk="read_only",
            approval="none",
            validators=("v01.creature-project",),
            cost=CapabilityCost(ContextClass.SMALL, 1),
            description="Read-only V0.1 creature summary and declared resource references.",
            triggers=(),
            dependencies=(),
            conflicts=(),
        )
    )


class V01TaskRouter:
    """Combines task validation, capability resolution and stable object resolution."""

    READ_ONLY_CAPABILITIES = frozenset(
        {"entity.inspect", "asset.reference.search"}
    )

    def __init__(
        self,
        kernel: Optional[CoreKernel] = None,
        reader: Optional[V01ProjectReader] = None,
    ) -> None:
        self.kernel = kernel or CoreKernel()
        self.reader = reader or V01ProjectReader()
        self.module_resolver = ModuleResolver(
            self.kernel.capability_registry,
            task_resolver=self.kernel.task_resolver,
        )

    def route_file(
        self,
        project_file: str | Path,
        task: TaskRequest,
        operation_mode: OperationMode = OperationMode.READ_ONLY,
        target: Optional[ObjectReference] = None,
        resource_query: str = "",
    ) -> TaskRouteResult:
        mode = self._coerce_mode(operation_mode)
        if mode is None:
            return self._denied("unknown_operation_mode", "Unknown operation mode is denied.")
        if mode is OperationMode.WRITE:
            return self._denied(
                "write_requires_project_patch",
                "Write intent is denied at this read-only adapter boundary; use the ProjectPatch workflow.",
            )
        try:
            snapshot = self.reader.read_file(project_file)
        except (OSError, TypeError, ValueError) as exc:
            return TaskRouteResult(
                status=TaskRouteStatus.BLOCKED,
                reason_code="project_read_failed",
                message=str(exc),
            )
        return self.route_and_check(
            snapshot,
            task,
            operation_mode=mode,
            target=target,
            resource_query=resource_query,
        )

    def route_and_check(
        self,
        snapshot: V01ProjectSnapshot,
        task: TaskRequest,
        operation_mode: OperationMode = OperationMode.READ_ONLY,
        target: Optional[ObjectReference] = None,
        resource_query: str = "",
    ) -> TaskRouteResult:
        mode = self._coerce_mode(operation_mode)
        if mode is None:
            return self._denied("unknown_operation_mode", "Unknown operation mode is denied.")
        if mode is OperationMode.WRITE:
            return self._denied(
                "write_requires_project_patch",
                "Write intent is denied at this read-only adapter boundary; use the ProjectPatch workflow.",
                project_id=snapshot.object_registry.project_id,
            )

        try:
            normalized_task = self.kernel.task_resolver.resolve(task)
        except (TypeError, ValueError) as exc:
            return TaskRouteResult(
                status=TaskRouteStatus.BLOCKED,
                project_id=snapshot.object_registry.project_id,
                reason_code="invalid_task_request",
                message=str(exc),
            )

        unsupported = tuple(
            item
            for item in normalized_task.required_capabilities
            if item not in self.READ_ONLY_CAPABILITIES
        )
        if unsupported:
            return self._denied(
                "non_read_only_capability",
                "Capabilities outside the V0.1 read-only allowlist are denied: {}.".format(
                    ", ".join(unsupported)
                ),
                project_id=snapshot.object_registry.project_id,
            )

        resolution = self.module_resolver.resolve(normalized_task)
        if not resolution.is_resolved:
            issue = resolution.blockers[0] if resolution.blockers else None
            return TaskRouteResult(
                status=TaskRouteStatus.BLOCKED,
                project_id=snapshot.object_registry.project_id,
                capability_resolution=resolution,
                reason_code=issue.code if issue else "capability_unavailable",
                message=issue.message if issue else "Required capability is unavailable.",
            )

        unsafe_modules = tuple(
            item.module_id
            for item in resolution.selected_modules
            if item.risk != "read_only" or item.approval != "none"
        )
        if unsafe_modules:
            return self._denied(
                "unsafe_capability_provider",
                "A selected provider is not declared read-only: {}.".format(
                    ", ".join(unsafe_modules)
                ),
                project_id=snapshot.object_registry.project_id,
                capability_resolution=resolution,
            )

        candidates = tuple(
            item
            for item in snapshot.object_registry.objects
            if normalized_task.object_kind is None
            or item.kind == normalized_task.object_kind
        )
        if target is None:
            if len(candidates) > 1:
                return TaskRouteResult(
                    status=TaskRouteStatus.SELECTION_REQUIRED,
                    project_id=snapshot.object_registry.project_id,
                    candidate_objects=candidates,
                    capability_resolution=resolution,
                    reason_code="ambiguous_target",
                    message="Multiple target objects match; the user must select an objectId.",
                )
            if not candidates:
                return TaskRouteResult(
                    status=TaskRouteStatus.BLOCKED,
                    project_id=snapshot.object_registry.project_id,
                    capability_resolution=resolution,
                    reason_code="target_not_found",
                    message="No object matches the requested object kind.",
                )
            selected = candidates[0]
            reference = ObjectReference(
                object_id=selected.object_id,
                kind=selected.kind,
                expected_revision=selected.object_revision,
            )
        else:
            if (
                normalized_task.object_kind is not None
                and target.kind != normalized_task.object_kind
            ):
                return TaskRouteResult(
                    status=TaskRouteStatus.BLOCKED,
                    project_id=snapshot.object_registry.project_id,
                    capability_resolution=resolution,
                    reason_code="object_kind_mismatch",
                    message="The selected target kind does not match the task object kind.",
                )
            reference = target

        try:
            selected = self.kernel.object_resolver.resolve(
                reference, snapshot.object_registry
            )
        except ObjectResolutionError as exc:
            return TaskRouteResult(
                status=TaskRouteStatus.BLOCKED,
                project_id=snapshot.object_registry.project_id,
                capability_resolution=resolution,
                reason_code=exc.code,
                message=str(exc),
            )

        summary = {
            "objectId": selected.object_id,
            "projectId": selected.project_id,
            "kind": selected.kind,
            "schemaVersion": selected.schema_version,
            "objectRevision": selected.object_revision,
            "revisionSource": (
                "synthetic_import_snapshot"
                if snapshot.revision_is_synthetic
                else "project_data"
            ),
            "localizedName": dict(selected.localized_name),
            "source": {
                "type": selected.source.source_type.value,
                "reference": selected.source.reference,
            },
        }
        resources = ()
        if "asset.reference.search" in normalized_task.required_capabilities:
            resources = self.reader.search_resources(snapshot, resource_query)

        return TaskRouteResult(
            status=(
                TaskRouteStatus.PLAN_ONLY
                if mode is OperationMode.PLAN_ONLY
                else TaskRouteStatus.READY
            ),
            project_id=snapshot.object_registry.project_id,
            target=selected,
            summary=summary,
            resource_references=resources,
            capability_resolution=resolution,
        )

    @staticmethod
    def _coerce_mode(value: Any) -> Optional[OperationMode]:
        try:
            return value if isinstance(value, OperationMode) else OperationMode(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _denied(
        reason_code: str,
        message: str,
        project_id: Optional[str] = None,
        capability_resolution: Optional[ResolutionResult] = None,
    ) -> TaskRouteResult:
        return TaskRouteResult(
            status=TaskRouteStatus.DENIED,
            project_id=project_id,
            capability_resolution=capability_resolution,
            reason_code=reason_code,
            message=message,
        )
