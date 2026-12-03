# 物品管理与挂载设计（Item Management & Mounting）

> 目标：把「做完一个物品」升级为「稳定管理 100+ 物品」——解决清单、分组、变体、批量、引用完整性、校验、以及**如何把每个物品挂载（注册 + 资源）到最终模组**。
> 本文基于当前源码 `Minecraft_Mod_Studio_V19.html`（V2.5 维护入口）中真实的 `project.items[]`、`source()`、`migrate()`、`validate()`、`edges()` 实现展开。

---

## 1. 问题定义

从「单物品原型」到「100 物品工程」中间缺的是**工程化**：

1. **清单化**：100 个物品在哪里、谁引用了谁、谁缺资源。
2. **批量**：武器/工具/材料往往是「同一模板 × 不同材质/等级」，不该手抄 100 遍。
3. **一致性**：命名、贴图、模型、lang、配方、创造栏必须成套，不能漏。
4. **可挂载**：每个物品要能被确定地生成为「注册代码 + 一组资源文件」，且导出可重入、可 diff。
5. **可演进**：改 `id` 不能让引用断掉；加字段不能破坏旧存档。

结论：物品应作为**受管的资产记录（Asset Record）**，由工程统一持有、索引、校验，最后由一条**生成流水线**挂载到模组里。

---

## 2. 现状数据模型（已实现）

- 顶层 `project` 文档：`{ schemaVersion, name, modId, target:{loader, minecraft}, items:[...], studio:{blocks:[], mobs:[], ...} }`
- `items` 是数组，每个元素即一个物品记录。
- `migrate(input)`：按 `schemaVersion` 做向后兼容迁移（旧档自动补 `studio` 等结构）。
- `source(p)`：遍历 `p.items`，逐条生成 `ResourceKey` + `Registry.register(BuiltInRegistries.ITEM, ...)`，并根据 `kind` / `graph` / `behavior` 选择 `Item` 子类。
- `javaPackage(id)`：由物品 `id` 派生稳定 Java 包名 `studio.generated.m_<hex>`。
- `validate(project)` → `{errors, warnings}`；`edges(p)` → 跨模块引用边。
- 存储：`load/commit/backup`（IndexedDB）+ Export JSON。

关键设计点已存在：**`uid`（稳定主键）与 `id`（注册名）分离**——重命名只改 `id`，引用靠 `uid` 不会断。

---

## 3. 物品记录 Schema（规范化）

```jsonc
{
  "uid": "itm_8f2a",              // 稳定主键，永不改（引用锚点）
  "id": "storm_sword",            // 注册名 (modId:id)，可改
  "name": "风暴之剑",              // 显示名
  "kind": "sword",                // item | sword | pickaxe | material | food | armor | custom
  "rarity": "rare",               // common/uncommon/rare/epic
  "stack": 1,                     // 最大堆叠
  "durability": 1561,             // 耐久（工具/武器）
  "damage": 8.0,                  // 攻击力
  "cooldown": 0.5,                // 冷却（秒）
  "texture": { "layers": ["storm_sword"], "size": 16 },  // 对应 pixels/贴图
  "model": "item/handheld",       // item/generated | item/handheld | card
  "recipe": { "type": "shaped", "pattern": [" X ", " X ", " S "], "key": {...} },
  "behavior": { "type": "lightning", "distance": 6 },
  "graph": { "entry": "n1", "nodes": [...], "edges": [...] },
  "tags": ["c:swords", "stormset"],
  "tab": "stormshard_tab",        // 创造模式物品栏
  "lang": { "zh_cn": "风暴之剑", "en_us": "Storm Sword" },
  "loot": null,                   // 可选掉落表（容器/方块用）
  "notes": "",
  "createdAt": "2026-...", "updatedAt": "2026-..."
}
```

> 现有字段（`id/name/kind/damage/durability/rarity/stack/cooldown/pixels/recipe/graph/behavior`）全部保留，新增 `uid/tags/tab/lang/loot/meta` 作为管理增强字段，`migrate` 时补齐默认值。

---

## 4. 存储架构：单一真源 + 派生索引

- **单一真源**：整个工程仍是一个 `project` 文档（Export JSON 一份、IndexedDB 一份），保证可移植、可 diff、可回滚。
- **派生索引**（内存构建，不落盘，避免双写不一致）：
  - `byUid`：`uid → item`
  - `byId`：`modId:id → item`（用于唯一性/引用解析）
  - `byTag`：`tag → [item]`
  - `byTab`：`tab → [item]`
  - `byKind`：`kind → [item]`
- **超大规模（>1000）备选**：`items` 只存 `{uid}` 引用，明细拆分到 `item_index/*.json`，打开工程时懒加载；当前 100~500 规模无需分片。

---

## 5. 管理维度（100 物品怎么管）

### 5.1 标识与命名
- 三键分离：`uid`（内部引用）、`id`（注册名 `modId:path`）、`name`（展示）。
- 唯一性：`id` 全局唯一、小写+下划线；新增/改名时实时查 `byId`，冲突即报错。
- 改名安全：只改 `id`，所有引用走 `uid`，自动同步模型/贴图/lang 文件名映射。

### 5.2 分组（多入口同一份数据）
- 按 **创造栏(tab)**、**标签(tag)**、**类型(kind)**、**套装(set)**、**文件夹** 多维归类。
- 左树支持「按栏目 / 按标签 / 按类型」三种分组视图切换。

### 5.3 变体（Variant）
- 典型：`材质 × 工具类型`、`颜色`、`状态`。用**生成矩阵**产出一组子物品并共享 `variantGroup` 字段，避免手抄。

### 5.4 批量生成（关键）
- **矩阵生成器**：定义前缀、材质列表、类型列表、贴图来源 → 一次性生成 N 个物品记录（每个仍独立 `uid`）。
- **模板 / 预置(Prefab)**：材料、工具、食物等常用骨架一键套用。
- **复制派生**：克隆物品后改 `id/name/贴图`，`uid` 新建、引用关系可选复制。

### 5.5 检索 / 筛选 / 排序
- 搜索：`id / name / tag / kind` 模糊匹配。
- 过滤：按 `kind`、`tag`、`tab`、`稀有度`、`校验状态(有错/缺资源)`。
- 排序：A–Z、最近编辑、校验错误优先。

### 5.6 批量操作
- 多选（Ctrl/Shift）→ 批量改 `tab`/`tag`/`rarity`、批量生成配方、批量校验、批量删除、重排、导出子集。

### 5.7 引用完整性（复用 `edges()`）
- 物品节点连出边：`→ 模型`、`→ 贴图`、`→ 配方`、`→ lang 键`、`→ 创造栏`、`→ 掉落表`。
- 任一目标缺失 → `edges` 标记悬空，`validate` 升为 error。
- 删除物品前检查入边（是否有配方/任务/战利品引用），有则阻止或级联提示。

### 5.8 校验规则（`validate()` 落地清单）

| 规则 | 级别 |
| --- | --- |
| `id` 缺失/非小写/冲突 | error |
| 缺贴图 / 缺模型引用 | error |
| lang 缺少 `item.<modId>.<id>` | warning |
| `kind=tool/sword` 但无耐久 | warning |
| 空配方 / 配方含不存在物品 | error |
| 未分配创造栏 `tab` | warning |
| `graph` 有悬空节点/断边 | error |

---

## 6. 挂载 / 注册（Mounting）

「挂载」= 一个物品记录 → **注册代码 + 一组资源文件**。由生成流水线统一产出，保证可重入、可 diff。

### 6.1 代码侧（复用 `source(p)`）
每个物品生成：

```java
var key0 = ResourceKey.create(Registries.ITEM,
    Identifier.fromNamespaceAndPath(MOD_ID, "storm_sword"));
var item0 = new Item(new Item.Properties()
    .sword(...).rarity(Rarity.RARE).setId(key0));   // 按 kind/graph/behavior 选子类
Registry.register(BuiltInRegistries.ITEM, key0, item0);
```

- `kind` → 基类选择（`Item` / `SwordItem` / 工具 / 食物）。
- `graph` / `behavior` → `GraphItem` / `LightningItem` 等行为子类。
- 每个物品独立 `javaPackage`，互不干扰。

### 6.2 资源侧文件映射

| 资产 | 输出路径 |
| --- | --- |
| 物品模型 | `assets/<modid>/models/item/<id>.json` |
| 物品贴图 | `assets/<modid>/textures/item/<id>.png` |
| 物品名 | `assets/<modid>/lang/<locale>.json` 键 `item.<modid>.<id>` |
| 配方 | `data/<modid>/recipes/<id>.json` |
| 标签 | `data/<modid>/tags/item/<tag>.json`（追加） |
| 创造栏 | 注册 `CreativeModeTab` 并在 `displayItems` 加入物品 |
| 掉落表(可选) | `data/<modid>/loot_tables/items/<id>.json` |

### 6.3 创造栏 / 分组注册
- 生成时按 `tab` 聚合：每个 tab 生成一个 `CreativeModeTab`，`displayItems` 里放入该 tab 全部物品（顺序按工程排序）。

### 6.4 多加载器差异
- **Fabric**：`Registry.register` + `ResourceKey`（现状）。
- **Forge/NeoForge**：`DeferredRegister<Item>` + `register(...)`，资源路径一致但注册 API 不同；由 `target.loader` 切换生成模板。

### 6.5 导出流水线（可重入）

```
validate(project) ──► 有 error 阻断
        │
        ├─ 代码生成：source(items, blocks, mobs, tabs)
        ├─ 资源生成：模型/贴图/lang/配方/标签/战利品
        ├─ 元数据：fabric.mod.json / mods.toml
        ├─ diff 对比上次导出（只写变更文件）
        └─ 打包 JAR + 完整性检查(X-07)
```

### 6.6 幂等与稳定性
- 每个 `uid` 映射固定文件名与包名 → 反复导出不产生「孤儿文件/重名」。
- 删除物品时，导出阶段清理其独占资源（模型/贴图/配方），并回收 `lang` 键。

---

## 7. 规模与性能（100+）

- 列表**虚拟滚动**，只渲染可视项。
- 贴图/模型预览**懒加载 + 缓存**（按 `uid` 缓存缩略图）。
- `validate` 与 `edges` **增量计算**（只重算被编辑污染的节点）。
- 持久化**去抖**（编辑停止后写 IndexedDB，避免每帧写）。
- 导出**按 diff** 写盘，大工程不全量重写。

---

## 8. 迁移与版本

- 所有新增字段在 `migrate` 里补默认值，保证旧 Export JSON 可打开。
- 提升 `schemaVersion` 时写一次性迁移函数，测试覆盖「旧档 → 新档」。
- `uid` 缺失的旧档在迁移时按 `id` 补发 `uid`。

---

## 9. 与看板卡的对应

| 本文能力 | 看板卡 |
| --- | --- |
| 物品 Schema/基础属性/模型/贴图/lang | I-01、I-02、I-03、I-07 |
| 批量生成 / 模板 / 变体 | 新增建议卡（I-08 矩阵生成、I-09 模板库） |
| 检索筛选 / 批量操作 | 新增建议卡（I-10 物品列表管理） |
| 引用完整性 / 校验 | P-05、V-01、V-03 |
| 挂载与导出 | X-01、X-02、X-03、X-04、X-06、X-07 |
| 二创导入物品 | L-01、L-03、L-05 |

> 建议在看板中补三张物品管理专属卡：**I-08 矩阵批量生成、I-09 物品模板库、I-10 物品列表（检索/分组/批量操作）**，把「100 物品管理」显式排期。
