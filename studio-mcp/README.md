# Minecraft Mod Studio MCP — Full Feature Surface

当前分支将 MCP 从“V0.1 单生物工具桥”扩展为多领域项目工作台接口。产品主线仍是 Java / Fabric / Minecraft 26.2；旧 V2.5 HTML 仅作为历史参考。

## 已接入的功能面

| 功能 | 已提供的接口 |
|---|---|
| V0.1 项目管理 | Fabric 生物模组项目创建、发现、打开、关闭、读取、校验、快照 |
| 多项目类型 | Resource Pack、Adventure、Modpack 独立生命周期；各自的资产 CRUD、关系、依赖图、模板实例化、快照和导出计划 |
| ProjectPatch | 预览、显式审批、应用、Revision/SHA 冲突保护、读回 |
| 多领域项目对象 | 统一 Project IR 中的 42 类对象 CRUD、稳定 ID、Revision、24 种关系和依赖图 |
| 模组资源模板 | 21 个双语模板，搜索、详情、实例化 |
| AI 工作流模板 | 7 个模板，任务路由、输入绑定、能力检查、准备任务 |
| Blockbench | 模型检查、导入绑定、往返验证 |
| 构建管线 | 确定性编译、Fabric 工程生成、差异检查、固定 Gradle build |
| 资源分析 | .bbmodel、ZIP/JAR 安全只读分析 |
| Live Game Debugger | 11 个类型化工具 |
| AI God Mode | 5 个只读命令检索、语法检查和风险预览工具 |
| Structure Studio | 体素结构、房间图、校验、原生 gzip NBT 和 Data Pack ZIP 导出 |
| Plugin SDK | 数据型插件安装、权限、启停和依赖管理（不执行插件代码） |
| 遥测 | 工具调用、耗时、错误、重复调用分析；不保存原始参数值 |

当前注册 108 个工具接口（92 个主服务器工具 + 11 个 Live Debugger + 5 个 God Mode）。完整功能域和状态见 docs/MCP_FULL_FEATURE_SURFACE_ZH.md。

## 安装依赖

从仓库根目录：

    python -m pip install -r v0.1/requirements.txt -r studio-mcp/requirements.txt

需要 Python 3.12+。MCP SDK 固定版本见 studio-mcp/requirements.txt。

## Cursor 配置

不连接 Minecraft Companion（只用项目编辑、模板和构建工具）：

    python studio-mcp/configure.py --client cursor

同时启用 Live Game Debugger / AI God Mode：

    python studio-mcp/configure.py --client cursor --connection-file /absolute/path/to/connection.json

Codex：

    python studio-mcp/configure.py --client codex --connection-file /absolute/path/to/connection.json

Claude Desktop：

    python studio-mcp/configure.py --client claude --connection-file /absolute/path/to/connection.json

配置器会写入 Python 解释器和仓库的绝对路径；原配置存在时先备份。生成的本机配置文件不会提交到 Git。

## 首次使用

1. 调用 studio_capabilities，读取当前实际能力与后端缺口。
2. Fabric 生物模组项目使用 studio_workspace_list_projects 和 studio_project_open。
3. Resource Pack、Adventure、Modpack 使用 studio_multi_project_list / studio_multi_project_open。
4. 用 studio_project_validate / studio_model_inspect 检查项目。
5. 用 studio_domain_catalog 查看 42 类领域对象；用 studio_project_ir_inspect 检查统一 Project IR。
6. 用 studio_template_list 或 studio_ai_template_list 查找模板。
7. 写操作先预览；明确确认后再调用带 confirm=true 的工具。
8. 构建前检查生成文件差异，再明确授权 Gradle build。

## 多项目类型

现已提供独立的 Resource Pack、Adventure、Modpack 项目生命周期，不再把这些项目伪装成 V0.1 生物模组：

- studio_project_type_catalog：项目类型目录与适用领域。
- studio_multi_project_create/list/open/close/info/validate：项目生命周期。
- studio_multi_project_asset_*：42 类领域资产的创建、读取、更新、删除和搜索。
- studio_multi_project_relation_* / studio_multi_project_dependency_graph：关系与依赖分析。
- studio_multi_project_template_instantiate：将 21 个资源模板实例化到当前多领域项目。
- studio_multi_project_snapshot / studio_multi_project_export_plan：快照和导出计划。

项目存储在 projects/<projectId>/studio.project.json，资产数据与关系保存在版本化 manifest 中，实际二进制资源放在 assets/。快照会复制 manifest 与 assets/ 内容，并拒绝跟随符号链接。Resource Pack 已支持将 PNG 纹理、JSON 模型/物品模型/方块状态/语言/字体/粒子/图集和 sounds.json、OGG 声音和 GLSL 着色器从工作区导入，并按用户明确提供的 pack_format 生成 ZIP。Adventure Data Pack 与 Modpack 已支持基于完整 provider 元数据导出 Modrinth .mrpack 和 CurseForge manifest ZIP。

## 多领域对象存储

所有项目类型的领域对象统一保存在 studio.project.json；Studio Kernel ObjectRegistry 对对象身份、属性和关系进行类型化校验。V0.1 旧 project.assets.json 会在首次读取时迁移，并在 snapshots/ 中保留迁移快照。统一 IR 包含：
- schemaVersion、projectId、projectType、Revision；
- 42 个对象集合；
- 稳定 object ID、对象 Revision、来源和时间戳；
- 显式对象关系和依赖图；
- 模板实例化来源。

快照会同时复制 V0.1 项目 JSON、Blockbench 模型和 studio.project.json。creature.json 仍是生物编译器权威输入；领域对象统一进入 Project IR，其中 Item、Block、Recipe、Loot Table、Advancement 已接入基础生成后端。

## Resource Pack、Adventure 与 Modpack 文件导入/导出

先用 studio_multi_project_asset_import_file 导入文件。Resource Pack 路径必须符合 assets/<namespace>/<folder>/<file>；sounds.json 使用 assets/<namespace>/sounds.json；Adventure Data Pack 路径必须符合 data/<namespace>/<folder>/<file>（tags 还需分类子目录），并与资源类型和扩展名匹配。导入文件会记录 SHA-256；导出前会校验文件存在性、路径边界和哈希。先用 studio_multi_project_pack_format_lookup 查询目标 Minecraft 版本的准确格式；当前 26.2 已登记。随后 Resource Pack 使用 studio_multi_project_resource_pack_export；Adventure 使用 studio_multi_project_adventure_datapack_export，默认 auto 模式会读取精确版本表。Modpack 使用 studio_multi_project_modpack_entry_add 添加 Modrinth 下载项（SHA-1、SHA-512、HTTPS URL、fileSize）或 CurseForge project/file ID，并通过 studio_multi_project_modrinth_export / studio_multi_project_curseforge_export 生成 .mrpack / manifest ZIP。覆盖文件可放入 overrides/、client-overrides/、server-overrides/；第三方 Mod JAR 不通过覆盖文件导入器打包。Minecraft 1.21.9+ / 26.x 提供 min_format/max_format，旧版本使用 pack_format。

## Structure Studio 与 Plugin SDK

Structure Studio 提供有界体素编辑、房间节点/连接、结构校验，以及 Minecraft 26.2 gzip Structure NBT + Data Pack ZIP 实际导出。调用 studio_structure_export_datapack 前先检查 studio_structure_export_plan；写入需要 confirm=true。

Plugin SDK 采用数据型 manifest：插件默认禁用，权限必须显式从 allowlist 中授予；禁用会撤销授权；卸载前检查依赖。当前不加载或执行插件代码。

## Live Game Debugger

需要 Minecraft 单人测试实例运行兼容的 Fabric Companion，并将其生成的 connection.json 传给配置器。MCP 每次调用使用短连接和认证令牌，按 Companion 声明的 capability 检查后才发送请求。

11 个工具覆盖玩家状态、附近实体、实体/方块检查、实体属性读取、限时移动、视角、急停、受限属性修改/恢复和动画触发。移动最多 40 tick；属性修改限制在指定属性和数值范围。使用可丢弃的创造模式测试世界。

## AI God Mode

提供命令目录检索、候选规划、Brigadier 命令检查、语法验证和 1–8 条命令的预览风险分析。当前没有通用命令执行工具；搜索与语法检查都不等于安全授权，也不代表世界状态已模拟。

## 重要的后端边界

- 42 类项目对象统一保存和维护；基础 Item、Block、Recipe、Loot Table、Advancement 生成已接入，其他领域仍以各自后端状态为准。
- 当前编译流程由 V0.1 creature compiler 与 Project IR domain generator 合并输出；已接入基础 Item / Block Java 注册、客户端模型资源、Recipe / Loot Table / Advancement 原生 JSON。其他领域仍需独立后端。
- 21 个模组模板保留原始 supportLevel；原模板标记 source_generated 不代表已迁入 V0.1 compiler。
- AI 模板的能力发现不授予权限。
- Live Debugger / God Mode 工具需要真实兼容的 Fabric Companion；没有连接时明确返回 runtime_unavailable。
- 旧版 49 工具清单不能当作已完成的 49 个后端。当前接口只声明真实实现、可编辑数据和明确的运行时缺口。

## 本地验证

最终本地集成测试由项目维护者在目标环境执行。本次扩展不以本地测试结果作为完成声明；代码和接口仍需按目标 Minecraft / Fabric / JDK 组合验收。
