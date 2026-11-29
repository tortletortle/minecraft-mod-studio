# Studio Kernel — Core Registry & Resolver (0.1)

This package contains data contracts and deterministic, in-memory planning logic. It does not import or execute domain-module code.

## Always-resident core

```python
from studio_kernel import CoreKernel

kernel = CoreKernel()
print(kernel.resident_module_ids)
```

The six stable core identifiers are:

- `core.project-context`
- `core.task-resolver`
- `core.object-resolver`
- `core.capability-registry`
- `core.policy-gate`
- `core.result-reporter`

Project context and object resolution have small deterministic implementations. TaskResolver validates structured task intent; it does not infer capabilities from natural language. PolicyGate is deliberately fail-closed and never grants approval in this version.

## Register and resolve modules

```python
from studio_kernel import (
    CapabilityCost,
    ContextClass,
    ModuleDependency,
    ModuleManifest,
    ModuleRegistry,
    ModuleResolver,
    ProjectType,
    TaskRequest,
)

registry = ModuleRegistry()
registry.register(ModuleManifest(
    module_id="entity.attribute-editor",
    version="1.0.0",
    domain="entity",
    project_types=(ProjectType.MOD_PROJECT,),
    object_kinds=("entity",),
    capabilities=("entity.attribute.patch",),
    input_schema={"type": "object"},
    output_schema={"type": "object"},
    risk="reversible_project_mutation",
    approval="explicit_before_apply",
    validators=("entity.schema",),
    cost=CapabilityCost(ContextClass.SMALL, 2),
    triggers=("生命值", "生物属性"),
    dependencies=(ModuleDependency("entity.common", "1.0.0"),),
))

request = TaskRequest(
    intent="Adjust the selected entity's health",
    project_type=ProjectType.MOD_PROJECT,
    object_kind="entity",
    triggers=("生命值",),
    required_capabilities=("entity.attribute.patch",),
)
plan = ModuleResolver(registry).resolve(request)
```

`ModuleRegistry.query` filters by project type, object kind and trigger terms. Trigger matching is normalized exact-term matching; a manifest with no triggers is generic and remains eligible. The resolver selects providers for explicitly required capabilities, expands pinned transitive dependencies, checks declared conflicts and dependency cycles, and chooses the feasible closure with the fewest modules (then lowest declared context/tool cost).

Dependency versions are exact SemVer pins in 0.1. A missing module produces `missing_dependency`; a registered module with the wrong pinned version or incompatible version requirements produces `version_conflict`. Resident core dependencies must target version `0.1.0`.

A missing required capability returns `missing_required_capability` and an empty domain-module selection. The resolver never substitutes a similarly named capability.

## Scope boundary

`ResolutionResult` is a deterministic load plan. It exposes only the six resident core IDs and the selected dependency closure as task context. It does not dynamically import/activate modules. Domain behavior, external adapters, project-file access, policy authorization, ProjectPatch, and Minecraft runtime integration remain out of scope.
