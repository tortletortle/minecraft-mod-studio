# Minecraft Mod Studio 全功能面能力接入清单

> 开发基线：feature/studio-mcp-v0.2
> 产品主线：V0.1 / Java / Fabric / Minecraft 26.2
> 本文区分“可编辑项目数据”“实际后端生成”“运行时能力”，不把工具注册等同于产品验收。当前 MCP 注册 110 个工具接口（94 个主服务器工具、11 个 Live Debugger、5 个 God Mode）。

## 1. 当前实现的功能面

| 功能面 | 当前代码入口 | 当前覆盖 |
|---|---|---|
| 项目与内核 | studio-mcp/studio_mcp/workspace.py、studio-kernel/ | V0.1 项目创建/打开/关闭/校验/快照；ProjectPatch 预览、审批、应用、读回 |
| 多项目类型 | studio_mcp/project_types.py | Resource Pack、Adventure、Modpack 独立生命周期；统一 Project IR、42 类对象 CRUD、关系、依赖图、模板实例化和导出 |
| 多领域对象 | studio_mcp/domain_assets.py、studio_mcp/project_ir.py | 42 类对象集合进入统一 studio.project.json；Studio Kernel ObjectRegistry 校验、稳定 ID、对象 Revision、24 种关系、依赖图 |
| 模组资源模板 | catalog/mod-templates-v1.json | 从历史 PR #24 接入 21 个双语模板 |
| AI 工作流模板 | catalog/ai-templates-v1.json、studio_mcp/ai_templates.py | 从历史 PR #21 接入 7 个工作流模板、双语路由、类型化输入绑定、能力检查 |
| Blockbench | V0.1 Blockbench adapter | 模型检查、受支持 .bbmodel 导入/绑定、往返 |
| 构建 | V0.1 compiler/generator | 生物项目确定性编译、Fabric 工程生成、文件差异、受保护 Gradle build |
| 资源分析 | V0.1 archive reader | .bbmodel、ZIP/JAR 安全只读分析，不解压、不执行 |
| Live Game Debugger | studio_mcp/runtime_tools.py | 11 个类型化运行时工具；通过本地 connection.json 连接 Fabric Companion |
| AI God Mode | studio_mcp/god_mode_tools.py | 5 个只读命令检索/规划工具；Brigadier 检查、语法验证、风险预览；不执行命令 |
| Structure Studio | studio_mcp/structure_studio.py | 有界体素编辑、房间节点/连接、校验、通用导出计划；NBT/Data Pack 后端待接入 |
| Plugin SDK | studio_mcp/plugins.py | 数据型插件清单、依赖、权限校验、启停/卸载；不执行插件代码 |
| 配置 | studio-mcp/configure.py | Cursor、Codex、Claude Desktop；可选 Fabric Companion 连接文件 |

## 2. 多项目类型生命周期

Resource Pack、Adventure、Modpack 现有独立项目 manifest，不再要求伪装成 V0.1 creature 项目。项目文件位于 projects/<projectId>/studio.project.json，manifest 内保存 42 类领域对象集合、显式关系、项目 Revision 和目标版本；实际资源文件放在 assets/。支持项目创建、发现、打开、关闭、元信息、结构校验、快照、导出计划、资产 CRUD、关系维护、依赖图和 21 个资源模板实例化。

三个项目类型的职责：
- Resource Pack：纹理、模型、声音、粒子、标签和客户端资源。
- Adventure：任务、目标、NPC、对话、地点、日志、触发器、条件、奖励和叙事变量。
- Modpack：模组条目、版本/加载器配置、配置文件、资源包和数据包集合。

Resource Pack 已支持从工作区导入 PNG、JSON、OGG、GLSL、sounds.json、物品模型和方块状态等资源文件，并按显式格式元数据生成实际 ZIP：1.21.9+ / 26.x 使用 min_format/max_format，旧版本使用 pack_format；导出前会检查路径边界、文件存在性和 SHA-256。Adventure 项目支持导入原生函数、配方、战利品表、进度、标签、世界生成和结构文件，并生成 Data Pack ZIP；自定义任务/NPC/对话运行时代码仍未生成。Modpack 项目支持 Modrinth .mrpack 与 CurseForge manifest ZIP；Modrinth 条目要求 SHA-1、SHA-512、HTTPS 下载 URL 和文件大小，CurseForge 条目要求 project/file ID。两种格式均支持已跟踪的 override 文件。快照复制 manifest 与 assets/，不跟随符号链接。

## 3. 42 类项目对象

items, blocks, entities, mobs, recipes, textures, models, animations, sounds, particles,
tags, loot_tables, advancements, effects, mechanics, behaviors, state_machines, guis,
worldgen, structures, quests, objectives, npcs, dialogues, locations, journal_entries,
triggers, conditions, rewards, narrative_variables, configs, functions, datapacks,
resource_packs, modpack_entries, languages, fonts, shaders, atlases, item_models,
block_states, sound_definitions

所有项目类型统一使用 studio.project.json 保存 42 类对象集合、对象属性、Revision、来源、时间戳和关系；Studio Kernel 的 ProjectObject / ObjectRegistry 对持久化数据执行类型化校验。V0.1 creature.json 仍是生物编译器的权威输入，但不再单独维护 project.assets.json；旧 project.assets.json 首次读取时迁移到统一 IR，并保留一次迁移快照。

## 4. 模板层

### 模组资源模板（21）

从 PR #24 的原始目录接入，保留 supportLevel：
- source_generated：原始模板声明可由旧模板源生成器导出；迁入新架构不代表已接入当前 V0.1 compiler。
- design_only：只创建设计数据，不声称运行时代码完整。

### AI 工作流模板（7）

从 PR #21 接入：
1. 陌生模组理解
2. 自然语言指令检索
3. 模组修改方案规划
4. 世界建造规划
5. 实体调参与验证
6. 故障诊断
7. 多步骤任务编排

AI 模板与资源模板是两个独立目录：前者规定任务工作流、能力要求和结果契约；后者创建项目资源对象。

## 5. Live Game Debugger 工具

当前 MCP 暴露 11 个类型化工具：

- mms_game_status
- mms_list_nearby_entities
- mms_inspect_entity
- mms_inspect_block
- mms_read_entity_attributes
- mms_move_player
- mms_look_player
- mms_stop_player
- mms_set_entity_attribute
- mms_reset_entity_attributes
- mms_trigger_animation

写操作有确认门；移动限制 1–40 tick；属性仅允许 max_health、attack_damage、movement_speed 且各有范围限制。连接文件不存在时返回 runtime_unavailable。必须由兼容的 Fabric Companion 提供对应能力；仅注册工具不代表游戏内验收通过。

## 6. AI God Mode 工具

- mms_search_commands：对实时命令目录进行可解释的中英文检索。
- mms_plan_command_task：检索候选并检查 Brigadier 用法。
- mms_inspect_command：读取命令语法树信息。
- mms_validate_command：只解析语法，不执行。
- mms_plan_command_batch：1–8 条命令的语法检查和保守风险分类。

没有通用命令执行工具。未知命令默认拒绝；模组 manifest 仅作为不可信描述数据；检索分数不是概率；语法检查不是副作用证明；计划不模拟世界状态。

## 7. 后端能力边界

| 领域 | 项目数据 | 当前 V0.1 Fabric 生成器 |
|---|---|---|
| Creature | 可用 | 有生成实现 |
| Blockbench model | 可用 | 生物模型支持范围内可生成 |
| Items / Blocks | 可编辑 | 基础 Item / Block 注册、BlockItem、模型/方块状态/客户端物品 JSON、英文语言生成已接入；自定义行为、复杂方块状态和自定义纹理流水线未完成 |
| Recipes / Loot / Advancements | 可编辑 | 从 properties.json / definition 输出原生 JSON；当前为结构级校验，尚无完整类型 Schema / 自动合成 |
| Effects / Mechanics / Behavior | 可编辑；部分纯逻辑模块已迁入 | 运行时接线不完整 |
| Animation | 源数据可保留 | GeckoLib 动画编译未接入 |
| Worldgen / Structures | 可编辑 | Structure Studio 可导出 26.2 原生 NBT + Data Pack；Worldgen 注册和自动结构生成未接入 |
| Quests / NPC / Dialogue / GUI | 可编辑 | 自定义任务/NPC/对话/GUI 运行时代码未接入 |
| Sounds / Particles / Configs | 可编辑 | 尚未接入完整资源/运行时后端 |
| Resource Pack | 独立项目可用 | 原生资源文件导入与 ZIP 打包已接入；资源内容仍需按 Minecraft 规范制作 |
| Modpack | 独立项目可用 | Modrinth .mrpack 与 CurseForge manifest ZIP 已接入；自动解析依赖、下载和启动器集成未接入 |

“可编辑”表示可在统一 Project IR 中保存、查询和维护；“可生成”表示生成了目标 Java/JSON/NBT 文件；不等于已经在目标游戏版本中运行验收。

## 8. 当前待接入的主要工程模块

1. 为 42 类领域对象逐步补齐专用 JSON Schema、字段约束、跨对象引用校验和可迁移规则；当前统一 IR / Studio Kernel ObjectRegistry 已接通，旧 sidecar 已有迁移路径。
2. 扩展 Item / Block 行为、复杂方块状态、纹理绑定，以及 Recipe / Loot Table / Advancement 的目标版本 Schema 校验和自动化构造。
3. 为 Effect、GUI、Worldgen、Quest、NPC、Dialogue 等剩余领域增加独立 Fabric/Data Pack 后端。
4. 将 Live Game Debugger / God Mode 的 Fabric Companion 运行时代码接入维护主线，并对齐桥接协议版本。
5. 接入 AI Project Operator 的资源兼容性分析、迁移预览与事务化应用。
6. 扩展 Structure Studio 的实体、方块实体 NBT、结构模板导入和游戏内放置验证；当前已支持普通方块结构 NBT 与 Data Pack ZIP 导出。
7. 接入资源库、UI Workbench 和发布工作流；Resource Pack、Adventure、Modpack 的基础项目生命周期已建立。

## 9. Minecraft Pack Format 解析

studio_multi_project_pack_format_lookup 从版本注册表返回准确的 Java Resource/Data Pack 格式。当前登记 Minecraft 26.2：Resource Pack [88, 0]，Data Pack [107, 1]。导出默认使用 auto 精确匹配；未知版本不会猜测，必须从目标客户端 version.json 读取 resource_pack_version/resource_pack_version_minor 与 data_pack_version/data_pack_version_minor，或显式提供现代 min_format/max_format / 旧版 pack_format。

参考：Minecraft Wiki 的 [Pack version](https://minecraft.wiki/w/Pack_version) 与 [pack.mcmeta](https://minecraft.wiki/w/Pack.mcmeta)。

## 10. Modpack 导入与打包

Modpack 项目要求明确的 Minecraft 版本、加载器和加载器版本。Modrinth 条目包含实例内路径、SHA-1、SHA-512、HTTPS 下载地址、文件大小及可选客户端/服务端环境约束；下载地址只允许 Modrinth、GitHub、raw.githubusercontent.com 和 GitLab 的 HTTPS 主机。CurseForge 条目使用 project ID、file ID 和 required 标志。打包器只生成 manifest/index 和已跟踪 override 文件，不下载或重新分发第三方 Mod JAR。Modrinth 支持 overrides、client-overrides、server-overrides；CurseForge 仅接受 overrides。

## 11. Structure Studio 与 Plugin SDK

Structure Studio 支持最多 128×128×128 尺寸边界、256 项方块调色板、65,536 个体素、房间节点和连接关系；支持对象级 Revision 检查、结构校验、gzip 压缩的 Java Structure NBT 生成，以及 pack.mcmeta + data/<namespace>/structure/<id>.nbt Data Pack ZIP 导出。当前 DataVersion / Data Pack 格式精确登记 26.2（4903 / 107.1）；未知目标版本拒绝猜测。

Plugin SDK 当前是数据型扩展协议：插件 manifest 声明领域、能力、依赖和权限；安装后默认禁用；只有 allowlist 中的权限可被显式授予；禁用会清空授权；卸载前检查依赖。插件代码加载与执行明确关闭。

## 12. 开发与验证约定

GitHub Actions 负责 Python / Studio Kernel 合约测试和 Fabric Gradle 构建；目标 Minecraft 26.2 的实际启动、物品/方块注册、配方/战利品/成就加载、结构放置仍需本地游戏实例验收。代码中保留 available、runtime_unavailable、unsupported、not_implemented、not_tested 等明确状态；禁止把文件生成成功描述成游戏内验收成功。
