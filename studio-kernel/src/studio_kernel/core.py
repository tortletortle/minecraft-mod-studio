"""Six always-resident core components: minimal deterministic logic or fail-closed stubs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple

from .constants import CORE_MODULE_IDS, CORE_MODULE_VERSION
from .models import ObjectReference, ObjectRegistry, ProjectObject, ProjectType, validate_identifier, validate_object_id
from .registry import CapabilityRegistry


@dataclass(frozen=True)
class ProjectContext:
    project_id: str
    project_type: ProjectType
    target_version: Optional[str] = None


class ProjectContextModule:
    """Validates an explicit project context; it does not read project files."""

    def confirm(self, context: ProjectContext) -> ProjectContext:
        if not isinstance(context, ProjectContext):
            raise TypeError("context must be a ProjectContext")
        validate_object_id(context.project_id, "projectId")
        if not isinstance(context.project_type, ProjectType):
            raise ValueError("project_type must be a ProjectType")
        if context.target_version is not None and (
            not isinstance(context.target_version, str) or not context.target_version.strip()
        ):
            raise ValueError("target_version must be a non-empty string when provided")
        return context


@dataclass(frozen=True)
class TaskRequest:
    """Structured task intent; natural-language interpretation is intentionally external."""

    intent: str
    project_type: ProjectType
    required_capabilities: Tuple[str, ...]
    object_kind: Optional[str] = None
    triggers: Tuple[str, ...] = ()


class TaskResolver:
    """Validates structured intent and refuses to invent capability requirements."""

    def resolve(self, request: TaskRequest) -> TaskRequest:
        if not isinstance(request, TaskRequest):
            raise TypeError("request must be a TaskRequest")
        if not isinstance(request.intent, str) or not request.intent.strip():
            raise ValueError("task intent must be a non-empty string")
        if not isinstance(request.project_type, ProjectType):
            raise ValueError("project_type must be a ProjectType")
        if request.object_kind is not None:
            validate_identifier(request.object_kind, "object_kind")
        if any(not isinstance(item, str) or not item.strip() for item in request.triggers):
            raise ValueError("triggers must contain non-empty strings")
        if any(not isinstance(item, str) for item in request.required_capabilities):
            raise ValueError("required_capabilities must contain strings")
        for capability in request.required_capabilities:
            validate_identifier(capability, "required_capabilities[]")
        return TaskRequest(
            intent=request.intent.strip(),
            project_type=request.project_type,
            required_capabilities=tuple(dict.fromkeys(request.required_capabilities)),
            object_kind=request.object_kind,
            triggers=tuple(dict.fromkeys(item.strip() for item in request.triggers)),
        )


class ObjectResolutionError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ObjectResolver:
    """Resolves only stable IDs; display-name guessing is deliberately absent."""

    def resolve(
        self, reference: ObjectReference, registry: ObjectRegistry
    ) -> ProjectObject:
        if not isinstance(reference, ObjectReference):
            raise TypeError("reference must be an ObjectReference")
        if not isinstance(registry, ObjectRegistry):
            raise TypeError("registry must be an ObjectRegistry")
        matches = [item for item in registry.objects if item.object_id == reference.object_id]
        if not matches:
            raise ObjectResolutionError(
                "object_not_found",
                "objectId {} does not exist in project {}".format(
                    reference.object_id, registry.project_id
                ),
            )
        obj = matches[0]
        if obj.kind != reference.kind:
            raise ObjectResolutionError(
                "object_kind_mismatch",
                "object {} has kind {}, not {}".format(
                    reference.object_id, obj.kind, reference.kind
                ),
            )
        if (
            reference.expected_revision is not None
            and obj.object_revision != reference.expected_revision
        ):
            raise ObjectResolutionError(
                "object_revision_mismatch",
                "object {} revision is {}, expected {}".format(
                    reference.object_id,
                    obj.object_revision,
                    reference.expected_revision,
                ),
            )
        return obj


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason_code: str
    message: str


class PolicyGate:
    """Fail-closed policy interface stub; this task never grants write approval."""

    def evaluate(self, action: str, context: Optional[Mapping[str, Any]] = None) -> PolicyDecision:
        if not isinstance(action, str) or not action.strip():
            return PolicyDecision(
                False, "invalid_action", "A non-empty action is required."
            )
        return PolicyDecision(
            False,
            "policy_not_implemented",
            "Policy evaluation is not implemented; no operation is authorized.",
        )


class ResultReporter:
    """Produces a compact report containing only the resolved module context."""

    def report(self, resolution: Any) -> Mapping[str, Any]:
        return {
            "status": resolution.status.value,
            "coreModules": list(resolution.core_modules),
            "selectedModules": [
                {"moduleId": item.module_id, "version": item.version}
                for item in resolution.selected_modules
            ],
            "blockers": [
                {
                    "code": item.code,
                    "message": item.message,
                    "moduleId": item.module_id,
                    "dependencyPath": list(item.dependency_path),
                }
                for item in resolution.blockers
            ],
        }


@dataclass
class CoreKernel:
    """The six components instantiated once and retained for each kernel process."""

    project_context: ProjectContextModule = field(default_factory=ProjectContextModule)
    task_resolver: TaskResolver = field(default_factory=TaskResolver)
    object_resolver: ObjectResolver = field(default_factory=ObjectResolver)
    capability_registry: CapabilityRegistry = field(default_factory=CapabilityRegistry)
    policy_gate: PolicyGate = field(default_factory=PolicyGate)
    result_reporter: ResultReporter = field(default_factory=ResultReporter)

    @property
    def resident_module_ids(self) -> Tuple[str, ...]:
        return CORE_MODULE_IDS

    @property
    def resident_module_version(self) -> str:
        return CORE_MODULE_VERSION
