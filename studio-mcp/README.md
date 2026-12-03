# Minecraft Mod Studio MCP 0.2

这是一个面向当前维护主线 **V0.1 creature project compiler** 的本地 MCP 服务。它把仓库里已经存在的项目模型、Blockbench 桥接、校验器、编译器、生成器和 Studio Kernel ProjectPatch 接入 MCP，不再返回模拟成功或 `not_implemented`。

## 1. 当前能力边界

先说明一个关键事实：原型里的 49 个工具是按旧版 V2.5 功能看板预先设计的接口，并不代表当前产品有 49 种真实资产模型。

当前 main 已将 V0.1 定为唯一维护入口；V2.5 HTML 是只读历史参考。MCP 因此连接 V0.1，而不是重新把旧 HTML 当成后端。

| 能力 | 当前状态 | MCP 行为 |
|---|---|---|
| 项目 | 可用 | 列表、创建、打开、关闭、读取、校验、快照 |
| 生物 | 有限可用 | 每个 V0.1 项目一个 creature；读取和审批式修改 |
| 物品 | 派生能力 | 只能读取由 creature 自动生成的 Spawn Egg，不能独立 CRUD |
| Blockbench | 可用 | 模型检查、受支持的 .bbmodel 导入、导入后绑定、往返验证 |
| 行为图 / 状态机 | 有条件可用 | 通过 V0.1 Schema 校验和编译；不是完整游戏运行时动画 |
| 编译 / 导出 | 可用 | 内存编译、生成 Fabric Gradle 工程、文件差异检查 |
| Gradle 构建 | 可用 | 仅对仍与确定性编译结果一致的生成工程执行固定 build 任务 |
| ZIP / JAR | 只读分析 | 使用安全归档读取器检查，不解压、不执行 |
| 遥测 | 可用 | 调用次数、耗时、重复调用和错误分析；不记录原始参数值 |

**尚不可用的独立资产域：** 方块、独立物品、配方、任务书/成就、世界生成、GUI/Menu、音效、粒子、独立语言资源、Tag、Loot Table 和通用配置编辑。它们在当前 V0.1 Schema 和生成器里尚无完整数据模型与生成逻辑。MCP 不会用假工具或虚假成功掩盖这些缺口。

## 2. 安装

要求 Python 3.12+。仓库 V0.1 的依赖与 MCP SDK 分开管理：

```bash
python -m pip install -r v0.1/requirements.txt -r studio-mcp/requirements.txt
```

MCP SDK 固定为 `mcp==2.3.0`，与原型采用的 MCPServer API 保持一致。

## 3. 配置客户端

推荐先运行配置器。它会使用当前 Python 解释器的绝对路径，避免客户端工作目录、Windows/WSL 路径和工作区变量展开差异。

### Cursor（推荐）

```bash
python studio-mcp/configure.py --client cursor
```

生成本机专用 `.cursor/mcp.json`，不会覆盖其他 MCP Server；若原文件存在，会先生成 `.bak` 备份。该文件已加入 .gitignore，不会把本机绝对路径提交到仓库。

然后在 Cursor 中重载 MCP Server 或重启 Cursor。项目配置格式为：

```json
{
  "mcpServers": {
    "minecraft-mod-studio": {
      "command": "<当前 Python 解释器绝对路径>",
      "args": [
        "-B",
        "<仓库绝对路径>/studio-mcp/server.py",
        "--workspace-root",
        "<仓库绝对路径>"
      ],
      "env": {"PYTHONUTF8": "1"}
    }
  }
}
```

示例模板位于 `.cursor/mcp.example.json`。

### Codex CLI / Codex IDE

```bash
python studio-mcp/configure.py --client codex
codex mcp list
```

配置器会生成项目级 `.codex/config.toml`。Codex 只会在受信任项目中读取项目级配置；该文件包含本机绝对路径并已被忽略。示例见 `.codex/config.toml.example`。

也可以手动注册：

```bash
codex mcp add minecraft-mod-studio -- python -B /absolute/path/to/repository/studio-mcp/server.py --workspace-root /absolute/path/to/repository
```

### Claude Desktop

```bash
python studio-mcp/configure.py --client claude
```

配置器会合并用户配置中的 `mcpServers.minecraft-mod-studio`，保留其他服务器。也可以参考 `studio-mcp/configs/claude_desktop_config.example.json`。

## 4. 首次使用流程

MCP 服务默认把仓库根目录作为工作区。所有传入路径都必须解析到这个工作区内部。

建议按以下顺序操作：

1. 调用 `studio_capabilities`，先确认当前版本实际支持什么。
2. 调用 `studio_workspace_list_projects` 查看现有 V0.1 项目。
3. 调用 `studio_project_open`，例如传入 `v0.1/examples/void_scout/creature.json`。
4. 调用 `studio_project_validate` 和 `studio_model_inspect` 检查项目与模型。
5. 修改前调用 `studio_project_patch_preview`，检查返回的差异。
6. 只有用户确认预览内容后，才调用 `studio_project_patch_apply` 并传入 `confirm=true`。
7. 调用 `studio_project_compile` 查看内存编译结果，再调用 `studio_project_generate` 生成 Gradle 工程。
8. 调用 `studio_project_export_diff` 验证生成文件与当前编译结果一致。
9. 用户明确授权后，调用 `studio_gradle_build` 构建 JAR。

创建新项目时调用 `studio_project_create`。它使用仓库内已验证的 Void Scout Blockbench 文件作为可编辑起始模型；创建操作必须传入 `confirm=true`。随后可用 Blockbench 编辑模型，再通过 `studio_resource_import` 导入并绑定新模型。

## 5. 写入、安全和回滚边界

- 所有项目文件和资源路径都限制在 `--workspace-root` 内；模型路径还必须留在项目目录内。
- 项目字段修改使用 Studio Kernel `ProjectPatchEngine`：预览、Schema 校验、显式批准、文件 SHA-256 并发检查、备份和写后读回。
- 可修改字段使用 allowlist；不能通过通用 JSON Pointer 改写 modId、creature ID、模型路径或 Minecraft/Loader 主版本。
- 每次应用 Patch 会在 `.studio-mcp/backups/` 留下原项目 JSON；手动快照位于 `.studio-mcp/snapshots/`。
- `studio_resource_import` 只接受 V0.1 支持的 Blockbench .bbmodel；导入前先解析验证，随后复制并更新模型引用。
- ZIP/JAR 分析使用现有有界安全归档读取器，不解压文件，不执行归档内容。
- Gradle 工具只执行固定的 `gradle --no-daemon --console=plain build`，不提供任意 shell 参数；且会先把生成源文件与当前编译输出逐一比对。Gradle 构建脚本仍然是可执行构建逻辑，因此必须显式确认。
- 遥测默认写入 `.studio-mcp/telemetry/calls.jsonl`，仅存工具名、参数名、参数哈希、状态和耗时，不保存参数原文。设置 `MMS_STUDIO_TELEMETRY=off` 可关闭。
- 不提供任意 Java、命令执行、任意文件读取/删除或游戏运行时控制。

## 6. 工具目录

| 工具 | 用途 | 写入 |
|---|---|---|
| `studio_capabilities` | 当前能力清单与缺口 | 否 |
| `studio_workspace_list_projects` | 项目发现 | 否 |
| `studio_project_create` | 创建 V0.1 生物项目 | 是，需确认 |
| `studio_project_open / close` | 选择当前项目 | 仅会话状态 |
| `studio_project_info / validate` | 项目元数据和校验 | 否 |
| `studio_entity_list / get` | 读取当前 creature | 否 |
| `studio_item_list / get` | 读取派生 Spawn Egg | 否 |
| `studio_project_patch_preview / apply` | 预览并应用项目修改 | apply 需确认 |
| `studio_project_snapshot` | 保存项目与模型快照 | 是，需确认 |
| `studio_model_inspect / roundtrip` | 模型检查和往返验证 | roundtrip 需确认 |
| `studio_resource_import / analyze` | 导入模型或分析资源 | import 需确认 |
| `studio_project_compile` | 内存编译与文件清单 | 否 |
| `studio_project_generate` | 生成 Fabric Gradle 工程 | 是，需确认 |
| `studio_project_export_diff` | 比较生成工程 | 否 |
| `studio_gradle_build` | 固定 Gradle build | 是，需确认 |
| `studio_dependency_graph / config_template / asset_manifest` | 依赖、目标配置和产物清单 | 否 |
| `studio_telemetry_summary / recent / analyze` | 工具使用分析 | 否 |

## 7. 本地测试

```bash
python -m pip install -r v0.1/requirements.txt -r studio-mcp/requirements.txt
PYTHONPATH=studio-mcp python -m unittest discover -s studio-mcp/tests -v
python -m compileall -q studio-mcp
```

现有 V0.1 Python、Fabric 编译与 Studio Kernel 测试仍是独立验收；MCP 测试不能替代真实 Minecraft 游戏内验收。
