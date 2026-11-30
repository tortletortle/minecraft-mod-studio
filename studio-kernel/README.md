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


## V0.1 Fabric 外部适配器（任务卡 5）

\`V01FabricExternalAdapter\` 只暴露注册能力 \`fabric.source.export\`。注册入口为 \`register_v01_fabric_adapter(kernel.capability_registry)\`；未注册、未知或越权能力会在访问项目状态前被拒绝。

导出入口接收 Kernel 的 \`ProjectPatch\`、与该 Patch 精确绑定的 \`PatchPreview\`、显式 \`PatchApproval\`、\`InMemoryProject\` 和 Blockbench 源文件字节。适配器先调用现有 \`ProjectPatchEngine.apply()\`，核对实际读回值，再使用 V0.1 的 \`import_bbmodel()\` 与纯内存 \`compile_project()\` 生成文件映射，并解析读回 \`build.gradle\`、\`fabric.mod.json\`、\`creature-project.json\`、构建清单和 Java 源码。

- 不复制或重写 V0.1 编译器；不调用会写入目录的 \`generator.generate()\`。
- 输出仅为受路径约束的相对文件名与文本/二进制内容，不写项目目录。
- Patch 预览必须由同一个 ProjectPatchEngine 创建，审批必须绑定该预览；缺少审批、预览不匹配或 Patch 冲突时不导出。
- 当前只注册 \`fabric.source.export\`，不提供 shell、任意命令、任意 JavaScript 或动态模块执行接口。
- \`fabricBuild\` 与 \`minecraftRuntime\` 在本任务中均明确标记 \`NOT_RUN\`；没有执行 Minecraft 启动或 Fabric 构建。

本适配器的能力成熟度仅为针对 V0.1 样例的确定性源码导出与结构读回测试（roundtrip_tested）；不代表 Fabric 构建通过、游戏内运行通过或生产级版本兼容。
