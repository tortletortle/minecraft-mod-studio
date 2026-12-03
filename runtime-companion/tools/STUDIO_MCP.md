# Studio MCP Server（设计先行 + 调用检测）

面向 Minecraft Mod Studio 的 MCP（Model Context Protocol）服务端。分两部分：

1. **工具面（design-first）**：把看板里的功能域封装成 49 个 MCP 工具，全部**预先定义好名称 / 描述 / 入参 Schema**，但内容工具的**执行逻辑是 stub**（返回 `status="not_implemented"`），后续按同一接口补实现即可，客户端现在就能对接联调。
2. **调用检测（interface detection）**：`studio_telemetry` 记录每一次工具调用（参数、耗时、状态、参数哈希），并提供统计与启发式分析（重复调用、热点工具、调用序列、未使用工具 + 优化建议），用于后期分析调用逻辑并优化。

## 文件

| 文件 | 作用 |
| --- | --- |
| `runtime-companion/tools/studio_mcp.py` | MCP 服务端：49 个工具 + 4 个 telemetry 元工具 |
| `runtime-companion/tools/studio_telemetry.py` | 调用记录 / 统计 / 分析引擎（仅标准库） |
| `runtime-companion/tests/test_studio_telemetry.py` | 10 项测试（telemetry + 服务端构建/stub） |

依赖：`mcp==2.3.0`（见 `requirements-mcp.txt`），telemetry 部分仅用标准库。

## 工具目录（49）

> 状态：`stub` = 已设计、逻辑待实现；`impl` = 已实现。

### 平台 / 工程（platform）
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_project_create` | stub | 创建工程：modid/加载器/MC 版本/模组类型 |
| `studio_project_open` | stub | 打开工程（JSON 路径或标识） |
| `studio_project_save` | stub | 保存工程（json/snapshot） |
| `studio_project_snapshot` | stub | 创建命名快照 |
| `studio_project_update_meta` | stub | 更新模组元数据 |

### 物品（items）
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_item_list` | stub | 列表 + 过滤（query/kind/tag/tab） |
| `studio_item_get` | stub | 按 uid/id 读取 |
| `studio_item_create` | stub | 按 spec 创建 |
| `studio_item_update` | stub | 局部更新（uid 不变） |
| `studio_item_delete` | stub | 删除并级联清理资源/lang |
| `studio_item_clone` | stub | 复制生成新 uid |
| `studio_item_bulk_generate` | stub | 矩阵批量生成（前缀×材质×类型） |
| `studio_item_mount_plan` | stub | 单个物品挂载计划（注册代码 + 资源清单） |

### 方块 / 生物 / 配方 / 任务
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_block_list` / `studio_block_create` / `studio_block_update` / `studio_block_delete` | stub | 方块 CRUD |
| `studio_entity_list` / `studio_entity_create` / `studio_entity_update` / `studio_entity_delete` | stub | 生物 CRUD |
| `studio_recipe_create` / `studio_recipe_list` / `studio_recipe_delete` | stub | 配方的增/查/删 |
| `studio_advancement_create` | stub | 进度(Advancement) |
| `studio_quest_create` | stub | 任务书任务节点 |

### 世界生成 / GUI / 视听 / 文本 / 数据
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_worldgen_create` | stub | dimension/biome/structure/feature |
| `studio_menu_create` / `studio_gui_layout_create` | stub | 容器 Menu / GUI 布局 |
| `studio_sound_create` / `studio_particle_create` / `studio_texture_set` | stub | 音效 / 粒子 / 贴图 |
| `studio_lang_set` / `studio_lang_check` | stub | 语言键写入 / 缺失检测 |
| `studio_tag_create` / `studio_loot_table_create` / `studio_config_template` | stub | 标签 / 战利品表 / 配置模板 |

### 校验 / 导出 / 资源库
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_validate` / `studio_dependency_graph` / `studio_asset_manifest` | stub | 校验 / 依赖图 / 资产挂载总清单 |
| `studio_export` / `studio_export_diff` | stub | 导出（dry_run）/ 导出差异 |
| `studio_resource_import` / `studio_resource_bind` / `studio_resource_analyze` | stub | 资源导入 / 绑定 / 分析 |

### 调用检测（telemetry）— 已实现
| 工具 | 状态 | 说明 |
| --- | --- | --- |
| `studio_telemetry_summary` | impl | 调用统计：次数/分类/错误率/耗时 |
| `studio_telemetry_recent` | impl | 最近 N 次调用 |
| `studio_telemetry_analyze` | impl | 调用逻辑分析 + 优化建议 |
| `studio_telemetry_export` | impl | 导出原始调用日志为 JSON |

## 运行

作为 MCP 服务端（stdio）：

```bash
cd runtime-companion
python tools/studio_mcp.py
```

MCP 客户端配置示例（把路径换成你的绝对路径）：

```json
{
  "mcpServers": {
    "minecraft-mod-studio": {
      "command": "python",
      "args": ["C:/Workspace/01_Projects/minecraft-mod-studio/runtime-companion/tools/studio_mcp.py"]
    }
  }
}
```

## 调用检测与分析

每次工具调用（含 telemetry 元工具）都会追加一行到 JSONL：

- 默认位置：`runtime-companion/tools/telemetry/calls.jsonl`
- 可用环境变量覆盖：
  - `MMS_STUDIO_TELEMETRY_DIR`：日志目录
  - `MMS_STUDIO_TELEMETRY=off`：关闭记录

记录字段：`seq / ts / epoch / category / tool / status / duration_ms / args_hash / args / error`（参数已做截断/脱敏）。

### 分析方式

命令行（无需启动服务端）：

```bash
# 统计
python runtime-companion/tools/studio_telemetry.py --summary
# 分析（重复调用/热点/序列/未使用工具 + 建议）
python runtime-companion/tools/studio_telemetry.py --analyze
# 汇总 + 分析
python runtime-companion/tools/studio_mcp.py --report
```

或在 MCP 会话中直接调用元工具：`studio_telemetry_summary` / `studio_telemetry_recent` / `studio_telemetry_analyze` / `studio_telemetry_export`。

`analyze` 产出并给出建议，示例维度：

- **重复调用**：同 `tool` + 同 `args_hash` 多次 → 建议缓存/幂等去重
- **热点工具**：某工具占比 ≥25% → 建议批量化 / 聚合接口
- **调用序列**：统计相邻工具 bigram → 常见 `A → B` → 建议合并组合工具
- **未使用工具**：目录内从未调用 → 评估移除/合并
- **错误 / 慢调用**：优先排查项
- **占位占比**：`not_implemented` 比例，提示当前分析反映的是调用设计而非真实性能

## 后续实现一个 stub 的模式

保持工具签名不变，把 `return stub(...)` 换成真实逻辑，并沿用同一记录方式：

```python
@tool("items", read_only)
def studio_item_list(query: str = "", kind: str = "", tag: str = "", tab: str = "") -> ToolReply:
    """列出受管物品。"""
    return respond("items", locals(), lambda: _impl_item_list(query, kind, tag, tab))
```

- `stub()`：占位实现（记录 `not_implemented` 后返回）。
- `respond()`：已实现逻辑（记录 `ok`/`error` 与耗时）。
- 两者都通过 `sys._getframe(1)` 自动取工具名，无需重复传参。

## 设计约定

- 工具按 `category` 分组：platform / items / blocks / entities / recipes / quests / worldgen / gui / audio / text / data / validate / export / resource / telemetry。
- 注解语义：`read_only`（只读）/ `mutating`（会改状态）/ `destructive`（删除类，客户端应二次确认）。
- 复杂入参统一用 `dict[str, Any]` 的 `spec`/`patch`，具体字段在实现阶段按 `docs/ITEM_MANAGEMENT.md` 的 Schema 约定。
- 当前所有内容工具不产生副作用、不导出、不写盘。
