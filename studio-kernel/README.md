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

Project context and object resolution have small deterministic implementations. TaskResolver validates structured task intent; it does not infer capabilities from natural language. PolicyGate is deliberately fail-closed and never grants write approval in this version.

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

## V0.1 只读对象接入（任务卡 3）

`V01ProjectReader` 读取 V0.1 生成的 `creature-project.json`，将其中的生物映射为现有 Kernel `ProjectObject` / `ObjectRegistry` 契约；目标解析仍由常驻 `CoreKernel.object_resolver` 完成，不复制第二套对象身份规则。

`V01TaskRouter.route_file()` 将任务校验、能力依赖解析、目标解析和资源引用检索合并为一次入口。调用前需在常驻能力注册表中注册 `register_v01_readonly_adapter()`。当前只注册 `entity.inspect` 与 `asset.reference.search` 两项只读能力。

- 默认 `read_only`；`plan_only` 只返回计划状态，不执行写入。
- `write` 意图直接返回 `denied`；不调用文件写入接口，也不生成审批。
- 多个目标匹配时返回 `selection_required` 和候选 objectId，必须由用户明确选择。
- V0.1 文件没有对象 Revision 时，Kernel 使用导入快照 Revision 1，并在摘要中标记 `synthetic_import_snapshot`，不冒充源文件真实 Revision。
- 资源检索只返回项目声明的相对资源引用（当前 V0.1 样例为模型文件路径）；不扫描任意目录，也不读取模型二进制内容。

此接入不修改 V0.1 编译器/生成器，不写项目文件，不开放通用 shell、JavaScript 或命令执行能力。

## Scope boundary

`ResolutionResult` is a deterministic load plan. It exposes only the six resident core IDs and the selected dependency closure as task context. It does not dynamically import/activate modules. Domain behavior, external adapters, project-file access, policy authorization, and Minecraft runtime integration remain out of scope except for the explicitly scoped V0.1 read-only bridge above. ProjectPatch is implemented separately below as pure in-memory logic.

## ProjectPatch: preview → approval → apply → read-back → rollback

Project writes are represented as generic JSON Pointer operations. The kernel does not know domain-specific fields; a host application can inject schema, reference and dependency validators.

```python
from studio_kernel import (
    InMemoryProject,
    PatchOperation,
    PatchOperationType,
    PatchTarget,
    ProjectPatch,
    ProjectPatchEngine,
)

project = InMemoryProject(
    project_id="project-main",
    revision=7,
    objects={"entity-void-scout": {"attributes": {"max_health": 20}}},
    object_revisions={"entity-void-scout": 3},
)
patch = ProjectPatch(
    patch_id="patch-health-001",
    project_id="project-main",
    base_project_revision=7,
    target=PatchTarget("entity-void-scout", expected_revision=3),
    operations=(
        PatchOperation(PatchOperationType.REPLACE, "/attributes/max_health", 28),
    ),
    reason="User requested a balance adjustment",
)

engine = ProjectPatchEngine()
preview = engine.preview(project, patch)  # no project mutation
# Show preview.diff and preview.affected_objects to the user first.
approval = engine.approve(preview, approved_by="user:explicit-approval")
result = engine.apply(project, preview, approval)  # approval is mandatory
# result.readback contains the actual values read from the committed project.
```

**Write safety contract:** `preview()` never mutates project state. `apply()` without an explicit approval returns `approval_required`. Approval is bound to the exact preview digest. All six declared preconditions (target existence, project/target revision matches, schema, references, and dependencies) are mandatory and cannot be disabled by a caller. The engine rechecks project and target revisions plus the complete base snapshot before an atomic commit. Stale state, a reused idempotency key with different content, field-type mismatch, path conflict, or failed validator blocks the write; no silent overwrite is performed.

The generic engine validates JSON-compatible object shape, relation endpoints and `depends_on` cycles. Supply `schema_validator`, `reference_validator`, and `dependency_validator` callbacks for host/project-specific rules. A validator exception fails closed.

Rollback is itself a new patch: it is previewed, explicitly approved, revision-checked and applied through the same gate. It is offered only while an original snapshot or explicit inverse operations are retained. Rollback refuses to overwrite project changes made after the original patch.

This implementation is pure in-memory logic. It does not write files, use a database, authorize users, or implement domain-specific field rules.
