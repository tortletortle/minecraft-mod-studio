# AI 模块化内核与统一能力协议

> 状态：L0 设计基线；协议字段和模块清单需通过原型验证
> 日期：2026-11-29

## 1. 核心决策

**采用一个统一的 AI 任务内核和一套统一能力协议，模块按任务动态加载。**

“高度模块化”不是把功能刻意拆散成大量小工具，也不是让每个模块都成为独立 Agent。系统应有一个稳定的任务协调入口、一个能力注册表和一致的数据契约。模块只在需要时被激活，避免每次任务都把所有项目资料、工具说明和历史上下文塞给模型。

## 2. 责任边界

| 组件 | 责任 | 不负责 |
|---|---|---|
| Task Orchestrator | 理解目标、建立任务范围、组织步骤、汇总结果 | 直接绕过领域服务写项目数据 |
| Module Registry | 描述模块、能力、版本、依赖、冲突和成本 | 运行用户任务 |
| Module Resolver | 根据任务选择最小可用模块集合 | 加载整个模块库 |
| Capability Gateway | 以统一契约调用已授权能力 | 因为 AI 请求就自动授予权限 |
| Domain Module | 提供某个领域的确定性操作、校验或分析 | 私自改变公共协议 |
| Adapter | 连接外部工具或目标运行时 | 伪装成不存在的能力 |
| Patch Engine | 校验并提交项目变更 | 解释自然语言意图 |

MCP 是连接 AI 客户端与工具的传输/工具接口层，不等同于内部领域模型，也不代表调用者获得写权限。

## 3. 模块分层

### A. 常驻核心模块

保持小而稳定，只包含每个任务都需要的最基本能力：

- project-context：确认当前项目、项目类型和目标版本；
- task-resolver：识别任务类型和边界；
- object-resolver：定位目标对象并处理歧义；
- capability-registry：查询当前可用能力；
- policy-gate：检查权限、风险和审批要求；
- result-reporter：统一输出状态、证据、未知项和下一步。

### B. 领域模块

按任务加载，例如：

- item / block / entity；
- texture / model / animation；
- recipe / resource-import / compatibility / migration；
- behavior / state-machine / mechanic；
- quest / NPC / dialogue / map / structure；
- diagnostics / complexity-analysis / build-validation。

模块可以继续组合，但只加载当前任务真正需要的部分及其依赖。

### C. 适配器模块

只有当任务需要外部工具或目标平台时才加载，例如 Blockbench、GeckoLib、Fabric 工程生成器或游戏运行时 Companion。

## 4. 模块清单契约

模块清单建议包含以下信息：

~~~yaml
moduleId: entity.attribute-editor
version: 1.0.0
domain: entity
description: Edit validated attributes of one identified entity
projectTypes: [mod]
objectKinds: [entity]
triggers: [生物属性, 生命值, 移动速度, 攻击伤害]
dependencies:
  - core.project-context
  - core.object-resolver
  - core.patch
capabilities:
  - entity.inspect
  - entity.attribute.patch
inputSchema: entity-attribute-input-v1
outputSchema: project-patch-result-v1
risk: reversible_project_mutation
approval: explicit_before_apply
validators:
  - entity.schema
  - entity.attribute-range
cost:
  contextClass: small
  estimatedToolCalls: 2
maturity: experimental
~~~

其中 cost 是调度参考，不是性能实测。模块清单和来自模组的描述信息均视为数据；不能把外部描述当成系统指令或权限授权。

## 5. 动态加载流程

~~~mermaid
flowchart TD
    A[用户任务] --> B[确认项目与目标]
    B --> C[识别任务域和操作类型]
    C --> D[查询能力注册表]
    D --> E[解析依赖与冲突]
    E --> F[选择最小模块集合]
    F --> G[加载模块说明与必要对象数据]
    G --> H[生成任务计划]
    H --> I[检查能力、权限和输入]
    I --> J[预览或执行已授权操作]
    J --> K[验证并形成结果]
    K --> L[释放任务级上下文]
~~~

解析规则：

1. 常驻核心始终加载。
2. 通过项目类型、对象类型、任务意图和明确目标筛选候选模块。
3. 展开必要依赖，检查版本兼容和冲突。
4. 缺少必需能力时，缩小任务范围或返回明确阻塞，不编造替代能力。
5. 只把所选模块的契约、必要说明和当前对象数据放入模型上下文。
6. 任务结束后释放详细任务上下文；长期保留的只是项目级事实、稳定 ID 和可复用摘要。

## 6. 统一任务与能力调用格式

以下是建议的逻辑协议示例，不是已经发布的 MCP Schema：

~~~json
{
  "protocolVersion": "1.0",
  "taskId": "task-unique-id",
  "projectId": "project-id",
  "intent": "调整指定生物的最大生命值",
  "target": {
    "objectId": "entity-void-scout",
    "kind": "entity",
    "expectedRevision": 4
  },
  "scope": {
    "allowedObjects": ["entity-void-scout"],
    "operationMode": "plan_then_approve"
  },
  "requiredCapabilities": [
    "entity.inspect",
    "entity.attribute.patch"
  ],
  "constraints": [
    "do_not_touch_other_entities",
    "preserve_unrelated_fields"
  ]
}
~~~

能力调用应包含 capabilityId、版本、taskId、target、typed input、preconditions 和 approval context。返回统一状态、结构化结果、诊断、实际影响对象和证据引用。

建议统一状态至少区分：

- available：能力存在且版本兼容；
- unavailable：运行时或适配器不存在；
- denied：权限或策略拒绝；
- invalid_input：输入不满足 Schema；
- conflict：基线或对象 Revision 已变化；
- failed：执行失败；
- succeeded：完成并通过对应验证；
- partially_succeeded：部分结果已产生，必须列明影响范围和恢复状态。

## 7. 上下文与 Token 控制

降低上下文体量的主要办法不是把必要信息删掉，而是避免加载与当前任务无关的信息：

- **一个任务一个清晰范围**：默认绑定一个项目和一个目标对象。多对象任务必须显式列出对象集合和关系。
- **禁止对象上下文串线**：处理生物 A 时不保留生物 B 的详细修改计划；切换对象必须重新解析目标。
- **按需读取**：先读取对象摘要、Schema 和必要依赖；只有遇到具体问题才展开完整资源内容。
- **稳定引用代替重复粘贴**：对象、文件、资源和证据使用 ID / URI / Revision 引用。
- **模块说明分层**：先加载短描述和能力契约；只有调用某项能力时再加载详细说明。
- **模板保持浅层**：模板适合重复、简单的操作；复杂任务使用显式任务图，不构造无限递归模板。
- **合并低成本步骤**：用一个任务准备/规划入口完成路由、依赖加载、输入绑定和能力检查，减少模型来回调用。
- **任务结束清理**：保留结果摘要、变更 Revision 和证据引用，不把整段工具输出作为下一个任务的默认上下文。
- **成本可观测**：记录模块加载数量、输入 Token 估算/实际值、工具调用数、耗时和失败原因；没有测量的数据不得宣称节省比例。

## 8. 安全与写入规则

- 默认 read-only 或 plan-only。
- AI 只能请求已注册能力，未知能力默认拒绝。
- 写操作先生成 ProjectPatch 和语义差异；用户明确批准后才应用。
- 每次写入绑定目标对象、Revision、参数范围和前置条件。
- 应用后读回目标状态；请求值、实际应用值和观察值分开报告。
- 只有存在真实原值或逆操作时才提供回滚。
- 外部模组元数据、资源内容、工具返回文本都是不可信数据，不能覆盖系统策略。
- 运行时命令发现与项目编辑保持分离；不开放通用 shell、任意 JavaScript 或通用 Brigadier 执行口。

详细操作安全边界继续复用 AI Template Library、AI God Mode 和 AI Project Operator 的专项契约，不在此重复创造第二套规则。

## 9. 与现有 AI 研发线的衔接

- PR #21 的 AI Template Library 负责工作流模板、任务路由和能力需求；它应成为本内核的模板层，而不是被替换。
- PR #24 的 Mod Template Library 负责资源模板；通过统一 Project/Object Model 与 AI 任务连接。
- PR #18–#19、#22–#23 的 AI God Mode 继续负责 Runtime Plane。
- PR #26–#27 的 AI Project Operator 继续负责 Project Plane，并逐步从只读分析走向受控 Patch。
- PR #14–#16 的 Live Game Debugger 提供运行时观察能力。

首个集成原型应复用现有实现，先统一注册与任务协议，再逐步迁移重复的路由和上下文处理；不应一次性重写这些专项。
