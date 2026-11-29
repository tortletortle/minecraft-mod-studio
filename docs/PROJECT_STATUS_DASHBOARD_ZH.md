# Minecraft Mod Studio 项目进度看板

> **最后核对：2026-11-30**  
> 仓库：[tortletortle/minecraft-mod-studio](https://github.com/tortletortle/minecraft-mod-studio) · 默认分支：main  
> 本次核对基线 main SHA：569f855204c44dd704a00b83ce6eb32784e955c0  
> 全项目研发总控：[Issue #30](https://github.com/tortletortle/minecraft-mod-studio/issues/30) · V2.5 工程基线与 Studio Kernel v0.1 基础内核均已进入 main

本看板汇总主分支、功能分支、Draft PR、研究分支和可复核测试记录。它描述的是**项目真实工程状态**，不是功能愿望清单。每个工作流都区分代码实现、自动化测试、Fabric 构建、Minecraft 实机验收和主线合并。

## 1. 项目总览

| 指标 | 当前状态 |
|---|---|
| 产品主线 | Minecraft Java Edition / Fabric |
| 主分支基线 | V2.5 产品快照与测试报告 + Studio Kernel v0.1 基础内核 |
| GitHub 分支 | 本轮未完成全量分页统计；以 GitHub 实时分支列表为准 |
| 当前开放 PR | 以 GitHub 实时列表为准；本次未重新统计全部开放 PR |
| 已关闭 PR | #49 已合并 Studio Kernel Task Cards 1/2/4；#50 已合并到集成分支；#47 关闭但未合并，其 Task Card 1 提交由 #49 纳入；#1/#35 已合并 |
| 产品阶段 | V2.5 工程基线与 Studio Kernel v0.1（对象模型、常驻内核/模块解析、ProjectPatch 纯逻辑引擎）已进入 main；AI Project Operator 尚未接入 ProjectPatch，Minecraft 26.2 实机验收仍未完成 |
| Rust/Horizon | 仅 H0 预研；不进入 Java 主线开发 |

**不提供一个看似精确的总完成百分比。** 当前工作分散在不同分支，测试证据等级差异很大；把本地单测、CI、Gradle 构建和游戏实机统一折算成一个百分比会误导判断。

### Studio Kernel v0.1 主线集成记录（2026-11-30）

- 统一集成 PR [#49](https://github.com/tortletortle/minecraft-mod-studio/pull/49) 已合并到 main，Merge Commit：`569f855204c44dd704a00b83ce6eb32784e955c0`。
- 三张任务卡保留为三个独立提交：Task Card 1 `c0ad5cf5b15a04c16cf06ce4b639f7bbf481112c`；Task Card 2 `bc06d0acd69d903f2b4cc5390affd58cdf5411cc`；Task Card 4 `2b52adaf581118cd2660dbef7aa344bff89d1e94`。
- 专项 PR [#50](https://github.com/tortletortle/minecraft-mod-studio/pull/50) 已 squash 合并到 integration 分支；集成 PR #49 保留三个任务提交并以 Merge Commit 进入 main。PR #47 关闭未合并，Task Card 1 的实现由 #49 的首个提交承接。
- 精确集成 HEAD `2b52adaf581118cd2660dbef7aa344bff89d1e94`：87 项 Studio Kernel 单元测试通过，`compileall` 通过；工作流安全策略 26 项断言通过；浏览器/源码导出无页面错误；生成 Fabric 工程构建结果为 `BUILD_VERIFIED`（JDK 25 / Gradle 9.5.1）。
- 合并后 main SHA `569f855204c44dd704a00b83ce6eb32784e955c0` 的 Studio Kernel Contract Tests 与 V2.5 Engineering Acceptance 均通过。Actions：[#46284711049](https://github.com/tortletortle/minecraft-mod-studio/actions/runs/46284711049)、[#46284711066](https://github.com/tortletortle/minecraft-mod-studio/actions/runs/46284711066)。
- **边界必须保留**：ProjectPatch 目前是纯内存逻辑；`approved_by` 只是审计标签，不是身份认证；审批记录/幂等账本未持久化；宿主认证、真实文件/数据库适配尚未完成。PolicyGate 仍 fail-closed。Minecraft 26.2 客户端实机验收为 `NOT_RUN`，不得标记为已通过。

### 本次复核与执行记录（2026-11-25）

- 已建立全项目总控 Issue [#30](https://github.com/tortletortle/minecraft-mod-studio/issues/30)，统一追踪 Wave 0–6 和最终 L6 发布门槛。
- PR [#1](https://github.com/tortletortle/minecraft-mod-studio/pull/1) 已合并至 main，Merge Commit 为 `1806488728306274cb16eab973fe9e8444fb60ab`。旧 SHA `6b8cbec13476045a5f1fd63ba6ed212564b8231d` 的三项工作流有真实 steps 且均 SUCCESS；旧 SHA 到合并前 HEAD `4a36d0a50e7b5942acacfe851648849f4b62837d` 仅 README、研发计划和看板三份文档发生变化。
- PR #1 合并后 main 已包含 V19 维护源码映射、ZIP 路径反斜杠拒绝逻辑、独立动画覆盖保护及对应测试。PR #12 的 Windows 失败记录仍需独立复验，不因 PR #1 合并而自动关闭。
- PR #12 仍有两项未闭环：MCP 写操作预算耗尽的调用方错误信息不明确；启动中断时 SDK 关闭宽限与 JVM/临时世界清理时序不匹配。PR #8–#10 增加了诊断、缓存生命周期和启动计时，但不能据此声称上述清理问题已经修复。
- PR #14 head 的四个工作流已通过。PR #16、#23、#24 的最新工作流曾失败，但对应 job 未提供可读取 steps/logs；已触发失败任务重跑，等待新证据，当前不归类为代码失败或通过。
- GitHub 集成对 main branch protection 查询返回 403（Resource not accessible by integration），无法由当前连接确认规则配置。PR #1 的 Merge API 已接受合并；这不证明 main 已启用 required checks，仓库管理员仍需在 GitHub Settings 核对 Rulesets / Branch protection。

### Main-first 主线集成更新（2026-11-25）

- 正式功能 PR 统一以 `main` 为 Base；旧堆叠分支保留原样，通过 `integration/*` 副本审计真实 merge-base、独有提交和依赖后再整理。
- PR #1 已合并，Merge Commit：`1806488728306274cb16eab973fe9e8444fb60ab`；合并后 `main` 与该 SHA 已核对为 identical。
- 合并采用 EQUIVALENT-EVIDENCE：旧 PASS SHA `6b8cbec13476045a5f1fd63ba6ed212564b8231d` 的三项工作流有完整 steps 且成功；与 PR #1 当前 HEAD 的差异只有 README、研发计划、看板三份文档。
- 当前 HEAD 三项 Actions 和 PR #32 最小 runner smoke 均在第一步前失败、没有可读取日志，归类为 `INFRA-UNEXECUTED`；当前 HEAD 和合并 SHA 均未取得新的 CI PASS。
- 详细规则见 [Main 主线集成与分支收敛规则](MAINLINE_INTEGRATION_POLICY_ZH.md)，已随 PR #35 合入 main（Merge Commit `74fddde4ea8aed83524a961441d97c3c1ceb73bc`）。PR #35 的文档验收工作流 run `45443770109` 在第一步前失败、无 steps 和日志，归类为 `INFRA-UNEXECUTED`；PR 内容为文档/计划/看板更新，没有产品源码或测试逻辑变化。

### 状态口径

- **主线已有**：代码或文件已在 main。
- **分支实现**：功能代码存在于独立分支，尚未合入 main。
- **本地验证**：有本地测试记录，但不代表 GitHub Actions 已通过。
- **CI 通过**：有对应提交的成功工作流记录。
- **实机通过**：在目标 Minecraft / Fabric 环境中实际运行并留下证据。
- **待验收**：代码或测试程序已准备，但关键验收尚未完成。
- **研究中**：只有研究、原型或候选方案，不视为产品功能。

## 2. 主分支基线与关键事实

### 当前 main 是什么

Studio Kernel v0.1 的产品代码集成提交为 `569f855204c44dd704a00b83ce6eb32784e955c0`，由 PR #49 合并产生；随后 PR #51 仅更新项目看板、变更日志和多智能体计划，以 docs-only Merge Commit `b300b42029f594135b2022910ee71c714590dd10` 合入 main。主线现已包含独立的 `studio-kernel/` Python 包：稳定项目对象/关系契约、六个常驻核心组件、模块注册与确定性解析，以及审批门控的 ProjectPatch 预览/应用/读回/回滚纯逻辑引擎。

- README 的运行入口仍指向 Minecraft_Mod_Studio_V19.html。
- V19 文件名是历史兼容名称，页面版本为 V2.5。
- PR [#1](https://github.com/tortletortle/minecraft-mod-studio/pull/1) 已将 `docs/PROJECT_SOURCE_MAP.md` 合入 main，明确 V19 是唯一维护入口，V23/V25 是只读历史快照。
- main 中的 V2.5 报告记录 895 项通过断言，**不是 895 个独立测试用例**。报告同时明确：主分支快照没有随仓库同步完整本地测试脚本、构建脚本和 CI；该报告本身也不是本轮重新执行的结果。
- V2.5 报告没有声称真实 Gradle/Fabric 构建和 Minecraft 游戏内运行已经完成。后续 PR 分支有更高等级的构建和实机证据，必须按对应提交查看，不能反向当作 main 已具备的能力。

### 主线集成现状

目前多个重要能力在独立分支或堆叠 PR 中。**PR 已打开不等于已经进入产品；Draft PR 不等于可发布；测试分支也不等于产品分支。**

## 3. 核心功能进度

| 工作流 | 当前实现与证据 | 状态 / 未完成门槛 |
|---|---|---|
| V2.5 可视化编辑器 | 蓝图逻辑、函数、行为编辑、调试器、Fabric 源码导出；V2.5 静态模型工作台支持传统 cuboid 模型预览、元素编辑、撤销和资源来源追踪。主分支报告记录 895 项通过断言。 | **主线已有原型**。V2.5 报告未证明完整 Minecraft 模型规范兼容，也未证明真实 Gradle 构建和游戏内运行。 |
| 资源库与跨模组适配 | V2.2 JAR/ZIP 资源库和来源追踪；V2.3 基于共享标签的配方适配分析；V2.4 关联资源迁移、命名空间重映射和冲突检查；V2.5 模型资源编辑。 | **主线已有基础能力**。复杂资源、第三方 loader、自定义模型和真实模组语料仍需逐项验收。 |
| V2.5 工程验收 / Fabric 构建 | PR #1 已合入 main（merge `1806488`）；Studio Kernel 批次合并 SHA `569f855` 的 V2.5 Engineering Acceptance run [#46284711066](https://github.com/tortletortle/minecraft-mod-studio/actions/runs/46284711066) 在 main push 后真实执行并成功。 | **合并 SHA 的浏览器/源码导出与生成 Fabric 工程构建已通过**；Windows 同提交复验和 Minecraft 26.2 客户端实机仍未运行。 |
| AI Debug Lab | PR #2–#10、#12–#13。独立试玩服务、MCP 诊断工具、Fabric runtime 缓存、启动阶段计时、缓存生命周期和游戏内聊天中继均有实现或测试。PR #1 的当前维护源码已包含归档路径与动画覆盖修复，并通过对应 CI。 | **部分能力已有真实服务端实测**。PR #12 的预算错误反馈与启动中断清理问题仍待最新候选复验；PR #8–#10 的诊断增强不能代替清理修复验收。 |
| Live Game Debugger V2.6 | PR #14：Fabric 客户端伴随模组和受限本地桥；PR #15：11 个类型化 MCP 工具；PR #16：场景快照、截图回传、移动后验证、短时授权和 Cursor 安装诊断。 | **代码与构建有分支证据，真实客户端验收未完成**。PR #16 最近一次工作流在 Runner 分配前失败，不能算测试通过。 |
| AI God Mode V2.7 | PR #18–#19、#22–#23：动态发现 Brigadier 命令树、模组命令清单、中文/英文检索、BM25 风格候选排序、批量命令风险预览，以及类型化方块预览/应用/回滚。 | **分支实现，未形成可发布闭环**。命令发现与语法校验不等于命令执行；V2.7.3 方块事务仍是严格受限的实验能力，CI、Fabric 构建和真实世界往返验收尚未取得完整通过证据。 |
| AI 工作流模板库 | PR #21：7 个 AI 任务模板，覆盖陌生模组理解、指令检索、修改规划、世界建造、实体调参、诊断和多步骤编排；提供 5 个只读 MCP 模板工具。 | **分支实现**。模板目录和 Schema 静态检查通过；16 个注册表单测、14 个 MCP 假桥集成测试方法、4 个 Cursor 安装/诊断测试已添加，但 CI 未观察到实际执行成功；尚无浏览器编辑器模板选择器。 |
| 模组资源模板库 | PR #24：21 个声明式模板、37 个资源定义、13 个资源关系、8 个分类；支持中英双语目录、搜索、预览和原子插入。21/21 模板通过项目数据实例化，12/12 个 source_generated 模板通过当前源码生成器导出。 | **分支本地验证通过，尚未完成产品验收**。9 个模板仍为 design_only；没有声称 Gradle/JAR 构建或游戏内测试通过；GitHub Actions 曾在 Runner 分配前失败。 |
| UI Workbench 重构 | PR #25：把纹理/模型/配方/行为改为互斥编辑标签，隐藏非当前面板，减少重复卡片，合并右侧 Inspector。20 个内联 JS 块语法解析通过。 | **首轮 UI 切片已实现**。还没有真实浏览器截图、鼠标/键盘交互验收；完整中英双语、本地化、统一嵌套对象属性编辑、自定义值输入和 HEX 直接编辑仍未完成。 |
| AI Project Operator | PR #26–#27：本地 MCP stdio 服务、浏览器配对与短期会话令牌、受限只读编辑器 API、项目/资源检索；增加兼容性分析和资源迁移计划分析。Studio Kernel v0.1 的 ProjectPatch 纯逻辑引擎已在 PR #49 合入 main。 | **只读纵向切片已实现，仍为 Draft**。ProjectPatch 尚未接入 Operator 的真实项目写入链路；宿主认证、持久化、Windows 浏览器和真实 Fabric JAR 对照验收仍待完成。 |
| Studio Kernel v0.1 基础内核 | PR #49：稳定 ProjectObject/ObjectRelation 与 Capability Manifest 契约；六个常驻核心组件、ModuleRegistry、依赖解析；ProjectPatch 预览、显式审批、原子内存提交、读回、幂等和回滚。主线 SHA `569f855`；87 项单测、compileall、主线后置 CI 和 V2.5 工程验收通过。 | **主线已有纯逻辑基础能力**。没有真实文件/数据库适配、宿主身份认证或 Minecraft 26.2 实机验收；AI Project Operator 尚未接通写入闭环。 |
| 插件 / Extension Engine | research/extension-engine：V0.1–V0.9，数据型 .mmse 包、依赖解析、安装/卸载、权限授予、持久化、回滚、垃圾回收和发布者签名/信任根研究；V0.8-B 已把管理器集成到独立 V25 HTML。 | **独立研究分支，未合入 main**。V0.8 的真实 Chromium 单标签安装/保存/卸载流程有两次 CI 通过证据；V0.9 的本地 V8 测试通过，但双标签 Chromium、崩溃恢复、配额和多浏览器验收未完成。当前 UI 只接受本地包，首个贡献适配器仅支持配方；不是远程插件市场，也不执行包内任意 JavaScript。 |
| Structure Studio 建筑工具 | feature/structure-studio-v0.1：程序化建筑、NBT/数据包导出、独立体素编辑器、地牢房间图、钥匙门、秘密门、红石陷阱和符文谜题。README 记录 17,224 项代码断言/检查及 Playwright 浏览器验收通过。 | **独立分支原型较完整**。尚未在 Minecraft Java 26.2 实际加载数据包并验证交互、战利品、红石、自然生成和多人状态；尚未集成主编辑器。 |
| 协议 / Schema 能力 | PR #17：独立 CodecUI / Schema Engine 实验，包含 primitive、list、map、record、either 五类 Codec fixture 和有界 Schema-to-JSON 投影。 | **实验分支**。工作流曾在 Runner 分配前失败；Fabric 构建和游戏内验收未验证。 |
| UMPD 模组静态协议扫描器 | PR #20：Java 21 无额外依赖扫描器，识别 Fabric/Forge/NeoForge 元数据、资源清单、字节码类/成员引用和直接调用点；有 42 个 Fabric 项目的候选抽样框及语料审计器。 | **研究分支原型**。本地 JDK 验证 11/11、语料审计器 5/5；真实模组语料尚未下载并人工审计，Windows PowerShell 尚未执行，CI 无 Runner 执行证据；没有接入生产编辑器。 |
| Rust / Horizon 适配 | research/horizon-adapter：H0 接口和资源迁移预研，包含行为对照、实验矩阵和候选兼容边界。 | **仅预研**。没有 Rust 编译后端或真实适配；严格遵守 Java/Fabric 优先，不启动 Rust 正式开发，不影响主线。 |

## 4. 关键分支与 PR 索引

### 主线、工程验收与 AI Debug Lab

| PR | 内容 | 状态 |
|---|---|---|
| [#1](https://github.com/tortletortle/minecraft-mod-studio/pull/1) | V2.5 工程验收、Fabric 构建、材质和资源库检查 | 已合并；见 merge `1806488` |
| [#2](https://github.com/tortletortle/minecraft-mod-studio/pull/2) | AI Debug Lab V0.1 只读诊断 | Open；Draft |
| [#3](https://github.com/tortletortle/minecraft-mod-studio/pull/3) / [#4](https://github.com/tortletortle/minecraft-mod-studio/pull/4) / [#5](https://github.com/tortletortle/minecraft-mod-studio/pull/5) | AI Debug Lab 多轮 Windows 实机测试报告 | Open；测试证据 PR |
| [#6](https://github.com/tortletortle/minecraft-mod-studio/pull/6)–[#10](https://github.com/tortletortle/minecraft-mod-studio/pull/10) | Fabric 缓存、启动诊断、生命周期和计时 | Open；多个堆叠分支 |
| [#12](https://github.com/tortletortle/minecraft-mod-studio/pull/12) | V2.5 与 AI Debug Lab Windows 全功能验收 | Open；非 Draft；包含已记录失败项 |
| [#13](https://github.com/tortletortle/minecraft-mod-studio/pull/13) | Minecraft 聊天与桌面 MCP 中继 | Open；Draft |

### Studio Kernel v0.1 基础内核（已合并）

| PR | 内容 | 状态 |
|---|---|---|
| [#47](https://github.com/tortletortle/minecraft-mod-studio/pull/47) | Task Card 1：对象模型与能力契约原始专项 PR | 已关闭未合并；提交由 #49 承接 |
| [#49](https://github.com/tortletortle/minecraft-mod-studio/pull/49) | Task Cards 1、2、4 统一集成批次 | **已合并 main**；Merge Commit `569f855` |
| [#50](https://github.com/tortletortle/minecraft-mod-studio/pull/50) | Task Card 4：ProjectPatch 专项实现 | **已合并到 integration 分支**；由 #49 集成进入 main |

### Live Game Debugger 与 AI God Mode

| PR | 内容 | 状态 |
|---|---|---|
| [#14](https://github.com/tortletortle/minecraft-mod-studio/pull/14) | V2.6 Live Game Debugger Fabric companion | Open；Draft |
| [#15](https://github.com/tortletortle/minecraft-mod-studio/pull/15) | 11 个类型化 MCP 调试工具 | Open；Draft |
| [#16](https://github.com/tortletortle/minecraft-mod-studio/pull/16) | Cursor 低摩擦操作体验 | Open；Draft；最新 CI 需重跑 |
| [#17](https://github.com/tortletortle/minecraft-mod-studio/pull/17) | CodecUI / Schema Engine 实验 | Open；Draft |
| [#18](https://github.com/tortletortle/minecraft-mod-studio/pull/18) / [#19](https://github.com/tortletortle/minecraft-mod-studio/pull/19) | AI God Mode 命令发现与模组命令清单 | Open；Draft |
| [#22](https://github.com/tortletortle/minecraft-mod-studio/pull/22) | 命令检索、任务规划与风险预览 | Open；Draft |
| [#23](https://github.com/tortletortle/minecraft-mod-studio/pull/23) | 类型化方块 patch 预览、应用与回滚 | Open；Draft；尚无完整构建/实机验收 |

### 模板、UI、项目操作和协议研究

| PR / 分支 | 内容 | 状态 |
|---|---|---|
| [#20](https://github.com/tortletortle/minecraft-mod-studio/pull/20) | UMPD 静态模组协议扫描器 | Open；Draft |
| [#21](https://github.com/tortletortle/minecraft-mod-studio/pull/21) | AI 工作流模板库 | Open；Draft |
| [#24](https://github.com/tortletortle/minecraft-mod-studio/pull/24) | 模组资源模板库 | Open；Draft |
| [#25](https://github.com/tortletortle/minecraft-mod-studio/pull/25) | UI Workbench 减少卡片、上下文编辑 | Open；Draft |
| [#26](https://github.com/tortletortle/minecraft-mod-studio/pull/26) / [#27](https://github.com/tortletortle/minecraft-mod-studio/pull/27) | AI Project Operator 只读桥与兼容性/迁移分析 | Open；Draft |
| [research/extension-engine](https://github.com/tortletortle/minecraft-mod-studio/tree/research/extension-engine) | 插件 / 扩展引擎 V0.9 | 独立研究分支；未合入 main |
| [feature/structure-studio-v0.1](https://github.com/tortletortle/minecraft-mod-studio/tree/feature/structure-studio-v0.1) | Structure Studio 建筑编辑器与数据包生成 | 独立功能分支；尚无对应合并 PR |
| [research/horizon-adapter](https://github.com/tortletortle/minecraft-mod-studio/tree/research/horizon-adapter) | Horizon / Rust 适配预研 | 独立研究分支；不进入 Java 主线 |
| [research/umpd-static-scanner](https://github.com/tortletortle/minecraft-mod-studio/tree/research/umpd-static-scanner) | UMPD 静态扫描器 | 由 PR #20 跟踪 |

PR [#11](https://github.com/tortletortle/minecraft-mod-studio/pull/11) 已关闭，但它只把 main 同步到 research/extension-engine，不是扩展引擎合入主线的证据。

## 5. 目前最重要的阻塞

1. **主分支与其他产品研发状态仍有差距。** Studio Kernel v0.1 已进入 main，但 Live Game Debugger、AI God Mode、UI Workbench、模板生态和插件引擎等仍处于分支或待验收状态。必须继续按依赖顺序集成，不能把本次内核合并扩大解释为整套 AI 写入产品已完成。
2. **Windows 全功能验收有明确失败项。** PR #12 记录资源归档路径检查失败、同输入下 ModelPart 动画姿态差异、MCP 预算耗尽错误不够明确，以及测试世界清理对关闭宽限时间敏感。
3. **若干工作流没有真正执行测试。** 多个 GitHub Actions 记录为 runner_id=0、无 runner、无 steps。此类结果只能标为基础设施未执行，既不是代码失败，也不是测试通过。
4. **Live Game Debugger 还缺真实客户端验收。** MCP 假桥测试和 Fabric Gradle 构建不能替代真实客户端的移动、截图、动画、属性同步和关闭清理测试。
5. **AI God Mode 的写操作边界尚未实机验证。** 方块事务的 fake-bridge 测试不能证明真实世界中的预览、确认、应用、读回和回滚正确。
6. **UI 改造还缺真实交互验收。** 目前不能把语法检查通过说成视觉效果、键盘操作和移动端体验通过；完整中英双语和自定义值输入仍未完成。
7. **插件引擎 V0.9 的持久化边界未完全验证。** 双标签冲突、IndexedDB 配额、事务中断、浏览器崩溃恢复和 Firefox/WebKit 尚未完成。
8. **结构工具、模板库和协议扫描器都需要更高等级的外部验收。** 数据结构测试、源码 ZIP 导出和 Playwright 不等于真实 Minecraft 运行；静态协议扫描也不等于未知模组行为已被理解。

## 6. 下一阶段建议顺序

| 优先级 | 工作 | 验收门槛 |
|---|---|---|
| P0 | 在 main 合并 SHA `1806488` 上补跑三项工程验收，并确认 branch protection / required checks | 精确 SHA 有真实 runner、steps、日志；Engineering、Material Fixture、Resource Library 全部通过 |
| P0 | 处理 PR #12 的归档路径和动画差异，并复核关闭清理 | 失败用例可复现、修复前后有对照证据、Windows 实机复测通过 |
| P1 | 将 Studio Kernel ProjectPatch 接入 AI Project Operator | 定义宿主 Project/Object 到生产 Adapter 的映射；接入真实身份认证、显式审批、持久化幂等账本、读回和安全回滚；保留 PolicyGate fail-closed 默认行为 |
| P1 | 完成 V2.6 Live Game Debugger 客户端验收 | 真实 Minecraft 26.2 / Java 25 / Fabric 中验证状态读取、移动、截图、动画、属性读回、授权和清理 |
| P1 | 完成 AI God Mode V2.7.3 真实世界事务验收 | 在一次性世界验证预览、显式确认、应用后读回、失败补偿和回滚；不开放通用命令执行 |
| P1 | 完成 UI Workbench 首轮浏览器验收 | 提供真实截图和交互记录；完成中英双语及 Preset + Custom 输入验收 |
| P2 | 完成 Extension Engine V0.9 浏览器和持久化验收 | 双标签、回滚窗口、配额、事务中断和恢复测试通过，再讨论合入 |
| P2 | 接通 AI 模板库与模组资源模板库 | 保持两个模板体系独立；完成编辑器入口、能力检查和缺失能力降级 |
| P2 | Structure Studio 真实游戏测试 | 在 26.2 一次性世界验证 NBT、交互实体、谜题、陷阱和自然生成 |
| P2 | UMPD 真实模组语料验证 | 下载并锁定授权/公开样本，记录版本与哈希，人工复核扫描命中和漏报 |
| P3 | Horizon/Rust 方向 | 只有 Java 主线核心功能和实机验收成熟后，再单独审批 H1 原型 |

## 7. 更新规则

每次功能更新都应在对应 PR 或报告中补齐：

- **实现位置**：分支名、PR、提交 SHA、维护源码路径。
- **验证类型**：静态检查、本地单测、GitHub Actions、Gradle/Fabric 构建、真实 Minecraft 实机。
- **测试条件**：Minecraft/Fabric/Java 版本、操作系统、测试世界类型、样本和命令。
- **结果**：通过、失败、跳过、未执行必须分开记录；失败用例不得从报告中删除。
- **证据**：工作流链接、日志、测试报告、截图、JAR 哈希或复现步骤。
- **集成状态**：未开始、分支实现、待评审、已合并、已发布分别标记。

只有代码进入 main 且对应验收门槛通过，才能将功能升级为“主线已完成”。研究成果、Draft PR、源码 ZIP 和本地测试都不能替代真实运行证据。

---

**当前判断：** Minecraft Mod Studio 已经不只是一个简单的可视化编辑器；main 现已包含 Studio Kernel v0.1 的对象契约、常驻内核/模块解析和 ProjectPatch 纯逻辑写入引擎。但它还不是完整 AI 项目写入闭环：宿主身份认证、持久化、真实文件/数据库 Adapter、AI Project Operator 接入和 Minecraft 26.2 实机验收仍未完成。当前风险依然是其他产品子系统分支较多、主线与研发状态不一致、验收等级不统一；下一步优先把内核安全边界接入真实宿主并持续收敛主线。
