"""Typed data contracts for the Studio Kernel 0.1 baseline."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Optional, Tuple


_OBJECT_ID_RE = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


class ProjectType(str, Enum):
    MOD_PROJECT = "ModProject"
    RESOURCE_PROJECT = "ResourceProject"
    ADVENTURE_PROJECT = "AdventureProject"
    MODPACK_PROJECT = "ModpackProject"


class ObjectSourceType(str, Enum):
    BUILTIN = "builtin"
    USER_CREATED = "user_created"
    IMPORTED = "imported"
    EXTERNAL_ADAPTER = "external_adapter"


class ObjectRelationType(str, Enum):
    OWNS = "owns"
    REFERENCES = "references"
    DEPENDS_ON = "depends_on"
    DERIVED_FROM = "derived_from"
    OVERRIDES = "overrides"
    IMPLEMENTS = "implements"
    LOCATED_AT = "located_at"
    DROP_ITEM = "drop_item"
    RECIPE_INPUT = "recipe_input"
    RECIPE_OUTPUT = "recipe_output"
    QUEST_TARGET = "quest_target"
    QUEST_REWARD = "quest_reward"
    QUEST_OBJECTIVE = "quest_objective"
    NPC_DIALOGUE = "npc_dialogue"
    USES_MODEL = "uses_model"
    USES_TEXTURE = "uses_texture"
    USES_ANIMATION = "uses_animation"
    USES_SOUND = "uses_sound"
    USES_BEHAVIOR = "uses_behavior"
    USES_MECHANIC = "uses_mechanic"
    CONTAINS = "contains"
    ITEM_EFFECT_LINK = "item_effect_link"
    ITEM_RECIPE = "item_recipe"
    ITEM_GUI_LINK = "item_gui_link"


class CapabilityStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DENIED = "denied"
    INVALID_INPUT = "invalid_input"
    CONFLICT = "conflict"
    FAILED = "failed"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"


class ContextClass(str, Enum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


def validate_object_id(value: str, field_name: str = "objectId") -> str:
    """Require stable, lowercase kebab-case IDs (no paths or display names)."""
    if not isinstance(value, str) or not 2 <= len(value) <= 96 or not _OBJECT_ID_RE.fullmatch(value):
        raise ValueError(
            "{} must be a lowercase kebab-case identifier (for example, "
            "'entity-void-scout')".format(field_name)
        )
    return value


def validate_identifier(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
        raise ValueError("{} must be a lowercase identifier".format(field_name))


def validate_semver(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not _SEMVER_RE.fullmatch(value):
        raise ValueError("{} must be a semantic version".format(field_name))


@dataclass(frozen=True)
class ObjectSource:
    source_type: ObjectSourceType
    reference: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_type, ObjectSourceType):
            raise ValueError("source_type must be an ObjectSourceType")
        if self.reference is not None and (
            not isinstance(self.reference, str) or not self.reference.strip()
        ):
            raise ValueError("source reference must be a non-empty string when provided")


@dataclass(frozen=True)
class ProjectObject:
    object_id: str
    project_id: str
    kind: str
    schema_version: str
    object_revision: int
    source: ObjectSource
    localized_name: Mapping[str, str]
    properties: Mapping[str, Any] = field(default_factory=dict)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    def __post_init__(self) -> None:
        validate_object_id(self.object_id, "objectId")
        validate_object_id(self.project_id, "projectId")
        validate_identifier(self.kind, "kind")
        validate_semver(self.schema_version, "schemaVersion")
        if isinstance(self.object_revision, bool) or not isinstance(self.object_revision, int):
            raise ValueError("objectRevision must be an integer")
        if self.object_revision < 1:
            raise ValueError("objectRevision must be greater than or equal to 1")
        if not isinstance(self.source, ObjectSource):
            raise ValueError("source must be an ObjectSource")
        if not isinstance(self.localized_name, Mapping) or not self.localized_name:
            raise ValueError("localizedName must contain at least one locale")
        for locale, name in self.localized_name.items():
            if not isinstance(locale, str) or not _LOCALE_RE.fullmatch(locale):
                raise ValueError("localizedName keys must be valid locale tags")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("localizedName values must be non-empty strings")
        if not isinstance(self.properties, Mapping):
            raise ValueError("properties must be an object")
        try:
            json.dumps(dict(self.properties), ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("properties must contain JSON-compatible values") from exc
        for field_name, value in (("createdAt", self.created_at), ("updatedAt", self.updated_at)):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError("{} must be a non-empty string when provided".format(field_name))


@dataclass(frozen=True)
class ObjectRelation:
    source_object_id: str
    target_object_id: str
    relation_type: ObjectRelationType

    def __post_init__(self) -> None:
        validate_object_id(self.source_object_id, "sourceObjectId")
        validate_object_id(self.target_object_id, "targetObjectId")
        if not isinstance(self.relation_type, ObjectRelationType):
            raise ValueError("relation_type must be an ObjectRelationType")


@dataclass(frozen=True)
class ObjectRegistry:
    """A project's object index; IDs are unique within this project."""

    project_id: str
    objects: Tuple[ProjectObject, ...] = field(default_factory=tuple)
    relations: Tuple[ObjectRelation, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        validate_object_id(self.project_id, "projectId")
        object_ids = set()
        for obj in self.objects:
            if not isinstance(obj, ProjectObject):
                raise ValueError("objects must contain ProjectObject values")
            if obj.project_id != self.project_id:
                raise ValueError("all objects must belong to the registry project")
            if obj.object_id in object_ids:
                raise ValueError("duplicate objectId in project: {}".format(obj.object_id))
            object_ids.add(obj.object_id)
        for relation in self.relations:
            if not isinstance(relation, ObjectRelation):
                raise ValueError("relations must contain ObjectRelation values")
            if relation.source_object_id not in object_ids or relation.target_object_id not in object_ids:
                raise ValueError("relations must reference objects in the same project")


@dataclass(frozen=True)
class ProjectIR:
    """Typed, versioned project intermediate representation shared by every project type."""

    project_id: str
    project_type: ProjectType
    schema_version: str
    revision: int
    name: str
    target: Mapping[str, Any]
    object_registry: ObjectRegistry
    description: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        validate_object_id(self.project_id, "projectId")
        if not isinstance(self.project_type, ProjectType):
            raise ValueError("project_type must be a ProjectType")
        validate_semver(self.schema_version, "schemaVersion")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 0:
            raise ValueError("revision must be a non-negative integer")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("project name must be non-empty")
        if not isinstance(self.target, Mapping) or not isinstance(self.target.get("minecraftVersion"), str):
            raise ValueError("target.minecraftVersion is required")
        if not isinstance(self.object_registry, ObjectRegistry) or self.object_registry.project_id != self.project_id:
            raise ValueError("object_registry must belong to project_id")
        if not isinstance(self.description, str):
            raise ValueError("description must be a string")
        if not isinstance(self.metadata, Mapping):
            raise ValueError("metadata must be an object")


@dataclass(frozen=True)
class ObjectReference:
    object_id: str
    kind: str
    expected_revision: Optional[int] = None

    def __post_init__(self) -> None:
        validate_object_id(self.object_id, "objectId")
        validate_identifier(self.kind, "kind")
        if self.expected_revision is not None:
            if isinstance(self.expected_revision, bool) or not isinstance(self.expected_revision, int):
                raise ValueError("expectedRevision must be an integer")
            if self.expected_revision < 1:
                raise ValueError("expectedRevision must be greater than or equal to 1")


@dataclass(frozen=True)
class CapabilityCost:
    context_class: ContextClass
    estimated_tool_calls: int

    def __post_init__(self) -> None:
        if not isinstance(self.context_class, ContextClass):
            raise ValueError("context_class must be a ContextClass")
        if isinstance(self.estimated_tool_calls, bool) or not isinstance(self.estimated_tool_calls, int):
            raise ValueError("estimatedToolCalls must be an integer")
        if self.estimated_tool_calls < 0:
            raise ValueError("estimatedToolCalls cannot be negative")


@dataclass(frozen=True)
class CapabilityManifest:
    module_id: str
    version: str
    domain: str
    project_types: Tuple[ProjectType, ...]
    object_kinds: Tuple[str, ...]
    capabilities: Tuple[str, ...]
    input_schema: Mapping[str, Any]
    output_schema: Mapping[str, Any]
    risk: str
    approval: str
    validators: Tuple[str, ...]
    cost: CapabilityCost


@dataclass(frozen=True)
class CapabilityCall:
    protocol_version: str
    task_id: str
    project_id: str
    capability_id: str
    version: str
    target: ObjectReference
    input_data: Mapping[str, Any]
    preconditions: Tuple[str, ...]
    approval_context: Mapping[str, Any]


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    severity: str = "error"
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CapabilityResult:
    status: CapabilityStatus
    result_data: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: Tuple[Diagnostic, ...] = field(default_factory=tuple)
    affected_objects: Tuple[ObjectReference, ...] = field(default_factory=tuple)
    evidence: Tuple[str, ...] = field(default_factory=tuple)
