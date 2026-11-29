"""Deterministic minimum-dependency-closure resolver."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .constants import CORE_MODULE_IDS, CORE_MODULE_VERSION
from .core import TaskRequest, TaskResolver
from .module_models import ModuleManifest
from .registry import ModuleRegistry


class ResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    BLOCKED = "blocked"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class ResolutionIssue:
    code: str
    message: str
    module_id: Optional[str] = None
    dependency_path: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ResolutionResult:
    status: ResolutionStatus
    core_modules: Tuple[str, ...]
    selected_modules: Tuple[ModuleManifest, ...] = ()
    blockers: Tuple[ResolutionIssue, ...] = ()

    @property
    def selected_module_ids(self) -> Tuple[str, ...]:
        return tuple(item.module_id for item in self.selected_modules)

    @property
    def context_module_ids(self) -> Tuple[str, ...]:
        """Only resident core IDs and modules in the chosen dependency closure."""
        return self.core_modules + self.selected_module_ids

    @property
    def is_resolved(self) -> bool:
        return self.status is ResolutionStatus.RESOLVED


@dataclass(frozen=True)
class _Closure:
    modules: Tuple[ModuleManifest, ...]
    issue: Optional[ResolutionIssue] = None
    conflict: bool = False


class ModuleResolver:
    """Builds a load plan; it does not import or activate Python module code."""

    def __init__(
        self,
        registry: ModuleRegistry,
        task_resolver: Optional[TaskResolver] = None,
    ) -> None:
        self.registry = registry
        self.task_resolver = task_resolver or TaskResolver()

    def resolve(self, request: TaskRequest) -> ResolutionResult:
        try:
            task = self.task_resolver.resolve(request)
        except (TypeError, ValueError) as exc:
            return self._blocked(
                ResolutionIssue("invalid_task_request", str(exc))
            )

        if not task.required_capabilities:
            return self._blocked(
                ResolutionIssue(
                    "missing_required_capabilities",
                    "No requiredCapabilities were supplied; the resolver will not guess a substitute.",
                )
            )

        candidates = self.registry.query(
            project_type=task.project_type,
            object_kind=task.object_kind,
            triggers=task.triggers,
        )
        providers_by_capability: Dict[str, Tuple[ModuleManifest, ...]] = {}
        for capability in task.required_capabilities:
            all_providers = self.registry.find_providers(capability)
            if not all_providers:
                return self._blocked(
                    ResolutionIssue(
                        "missing_required_capability",
                        "Required capability '{}' is not registered; no substitute will be invented.".format(
                            capability
                        ),
                    )
                )
            eligible = tuple(
                item for item in candidates if capability in item.capabilities
            )
            if not eligible:
                return self._blocked(
                    ResolutionIssue(
                        "no_eligible_provider",
                        "Capability '{}' exists, but no provider matches the task's projectType/objectKind/triggers.".format(
                            capability
                        ),
                    )
                )
            providers_by_capability[capability] = tuple(
                sorted(
                    eligible,
                    key=lambda item: (
                        item.module_id,
                        item.version,
                    ),
                    reverse=False,
                )
            )

        ordered_capabilities = tuple(
            sorted(
                task.required_capabilities,
                key=lambda capability: (
                    len(providers_by_capability[capability]),
                    capability,
                ),
            )
        )
        feasible: List[Tuple[tuple, Tuple[ModuleManifest, ...]]] = []
        failures: List[ResolutionIssue] = []

        def visit(index: int, selected: Dict[str, ModuleManifest]) -> None:
            if index >= len(ordered_capabilities):
                closure = self._expand_dependencies(tuple(selected.values()))
                if closure.issue is not None:
                    failures.append(closure.issue)
                    return
                modules = closure.modules
                score = self._closure_score(modules)
                feasible.append((score, modules))
                return

            capability = ordered_capabilities[index]
            if any(capability in item.capabilities for item in selected.values()):
                visit(index + 1, selected)
                return

            for provider in providers_by_capability[capability]:
                existing = selected.get(provider.module_id)
                if existing is not None:
                    if existing.version == provider.version:
                        visit(index + 1, selected)
                    else:
                        failures.append(
                            ResolutionIssue(
                                "version_conflict",
                                "Task requirements would select both {} and {} for module {}.".format(
                                    existing.version, provider.version, provider.module_id
                                ),
                                provider.module_id,
                            )
                        )
                    continue
                next_selected = dict(selected)
                next_selected[provider.module_id] = provider
                visit(index + 1, next_selected)

        visit(0, {})

        if feasible:
            _, chosen_modules = min(feasible, key=lambda item: item[0])
            return ResolutionResult(
                status=ResolutionStatus.RESOLVED,
                core_modules=CORE_MODULE_IDS,
                selected_modules=chosen_modules,
            )

        if failures:
            # Conflicts are more actionable than a missing dependency on another branch.
            chosen_issue = sorted(
                failures,
                key=lambda item: (
                    0 if item.code in {
                        "version_conflict",
                        "declared_conflict",
                        "dependency_cycle",
                    } else 1,
                    item.code,
                    item.module_id or "",
                    item.message,
                ),
            )[0]
            status = (
                ResolutionStatus.CONFLICT
                if chosen_issue.code in {
                    "version_conflict",
                    "declared_conflict",
                    "dependency_cycle",
                }
                else ResolutionStatus.BLOCKED
            )
            return ResolutionResult(
                status=status,
                core_modules=CORE_MODULE_IDS,
                blockers=(chosen_issue,),
            )

        return self._blocked(
            ResolutionIssue(
                "resolution_failed",
                "No feasible module set satisfies all required capabilities.",
            )
        )

    def _expand_dependencies(
        self, roots: Sequence[ModuleManifest]
    ) -> _Closure:
        selected: Dict[str, ModuleManifest] = {}
        queue = deque()
        graph: Dict[str, Set[str]] = {}

        for root in roots:
            existing = selected.get(root.module_id)
            if existing is not None and existing.version != root.version:
                return _Closure(
                    (),
                    ResolutionIssue(
                        "version_conflict",
                        "Selected roots require incompatible versions of {}.".format(
                            root.module_id
                        ),
                        root.module_id,
                    ),
                    True,
                )
            if existing is None:
                selected[root.module_id] = root
                queue.append(root)

        visited: Set[Tuple[str, str]] = set()
        requested_versions: Dict[str, str] = {
            module_id: manifest.version for module_id, manifest in selected.items()
        }

        while queue:
            manifest = queue.popleft()
            key = (manifest.module_id, manifest.version)
            if key in visited:
                continue
            visited.add(key)
            graph.setdefault(manifest.module_id, set())

            for dependency in manifest.dependencies:
                dependency_id = dependency.module_id
                dependency_version = dependency.version

                if dependency_id in CORE_MODULE_IDS:
                    if dependency_version != CORE_MODULE_VERSION:
                        return _Closure(
                            (),
                            ResolutionIssue(
                                "version_conflict",
                                "Dependency {} requires {}, but the resident core is {}.".format(
                                    dependency_id,
                                    dependency_version,
                                    CORE_MODULE_VERSION,
                                ),
                                dependency_id,
                                (manifest.module_id, dependency_id),
                            ),
                            True,
                        )
                    continue

                previous_version = requested_versions.get(dependency_id)
                if (
                    previous_version is not None
                    and previous_version != dependency_version
                ):
                    return _Closure(
                        (),
                        ResolutionIssue(
                            "version_conflict",
                            "Dependency closure requires both {} and {} of {}.".format(
                                previous_version, dependency_version, dependency_id
                            ),
                            dependency_id,
                            (manifest.module_id, dependency_id),
                        ),
                        True,
                    )
                requested_versions[dependency_id] = dependency_version

                available = self.registry.get(dependency_id, dependency_version)
                if available is None:
                    versions = self.registry.versions(dependency_id)
                    if not versions:
                        return _Closure(
                            (),
                            ResolutionIssue(
                                "missing_dependency",
                                "Module {}@{} is required by {}, but {} is not registered.".format(
                                    dependency_id,
                                    dependency_version,
                                    manifest.module_id,
                                    dependency_id,
                                ),
                                dependency_id,
                                (manifest.module_id, dependency_id),
                            ),
                            False,
                        )
                    return _Closure(
                        (),
                        ResolutionIssue(
                            "version_conflict",
                            "Module {} is registered, but required version {} is unavailable (registered: {}).".format(
                                dependency_id,
                                dependency_version,
                                ", ".join(item.version for item in versions),
                            ),
                            dependency_id,
                            (manifest.module_id, dependency_id),
                        ),
                        True,
                    )

                existing = selected.get(dependency_id)
                if existing is not None and existing.version != dependency_version:
                    return _Closure(
                        (),
                        ResolutionIssue(
                            "version_conflict",
                            "Module {} is selected at {}, but {} requires {}.".format(
                                dependency_id,
                                existing.version,
                                manifest.module_id,
                                dependency_version,
                            ),
                            dependency_id,
                            (manifest.module_id, dependency_id),
                        ),
                        True,
                    )
                graph[manifest.module_id].add(dependency_id)
                if existing is None:
                    selected[dependency_id] = available
                    queue.append(available)

        for manifest in selected.values():
            for conflict_id in manifest.conflicts:
                if conflict_id in selected or conflict_id in CORE_MODULE_IDS:
                    return _Closure(
                        (),
                        ResolutionIssue(
                            "declared_conflict",
                            "Module {} declares a conflict with selected module {}.".format(
                                manifest.module_id, conflict_id
                            ),
                            manifest.module_id,
                            (manifest.module_id, conflict_id),
                        ),
                        True,
                    )
                other = selected.get(conflict_id)
                if other is not None and manifest.module_id in other.conflicts:
                    return _Closure(
                        (),
                        ResolutionIssue(
                            "declared_conflict",
                            "Modules {} and {} declare an incompatibility.".format(
                                manifest.module_id, conflict_id
                            ),
                            manifest.module_id,
                            (manifest.module_id, conflict_id),
                        ),
                        True,
                    )

        load_order: List[ModuleManifest] = []
        visiting: Set[str] = set()
        visited_ids: Set[str] = set()

        def visit(module_id: str, path: Tuple[str, ...]) -> Optional[ResolutionIssue]:
            if module_id in visiting:
                return ResolutionIssue(
                    "dependency_cycle",
                    "Dependency cycle detected: {}.".format(
                        " -> ".join(path + (module_id,))
                    ),
                    module_id,
                    path + (module_id,),
                )
            if module_id in visited_ids:
                return None
            visiting.add(module_id)
            for dependency_id in sorted(graph.get(module_id, set())):
                issue = visit(dependency_id, path + (module_id,))
                if issue is not None:
                    return issue
            visiting.remove(module_id)
            visited_ids.add(module_id)
            load_order.append(selected[module_id])
            return None

        for module_id in sorted(selected):
            issue = visit(module_id, ())
            if issue is not None:
                return _Closure((), issue, True)

        return _Closure(tuple(load_order))

    @staticmethod
    def _closure_score(modules: Sequence[ModuleManifest]) -> tuple:
        context_weight = {"small": 1, "medium": 2, "large": 3}
        return (
            len(modules),
            sum(context_weight[item.cost.context_class.value] for item in modules),
            sum(item.cost.estimated_tool_calls for item in modules),
            tuple((item.module_id, item.version) for item in modules),
        )

    @staticmethod
    def _blocked(issue: ResolutionIssue) -> ResolutionResult:
        return ResolutionResult(
            status=ResolutionStatus.BLOCKED,
            core_modules=CORE_MODULE_IDS,
            blockers=(issue,),
        )
