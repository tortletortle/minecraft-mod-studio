# 执行摘要

本报告对Minecraft模组开发中涉及的各类**内容资产/设计资产**进行系统归纳，覆盖任务/成就、实体、方块与物品、配方与自动化、核心机制、世界生成、用户界面、音视频资源、文本本地化及技术配置等方面。针对每类资产，报告给出定义、用途、常见子类型、依赖关系，以及常被遗漏的重要字段，并提供可复制的JSON/YAML结构化模板示例。同时区分玩家可见资产、底层技术资产和项目文档，讨论不同模组类型（轻量扩展、科技、魔法、冒险/RPG、整合包）在资产组合上的侧重点与优先级。我们引用权威资料（Minecraft Wiki、Fabric/Forge文档、数据驱动规范、代表性模组案例等）说明不同Minecraft版本和加载器对资产格式的影响，标明哪些模板通用，哪些特定于版本或加载器。最后提供推荐的目录结构与命名规范、开发流程与验收清单，并以一个示例模组（含任务线、生物、方块、物品、进度、结构等）完整展示项目启动所需的资产清单。整个报告结构清晰、图表并用，提供表格和Mermaid流程图以助理解。

## 资产分类与定义

- **任务/任务线（Quest）**：在冒险/RPG或整合包中常见。定义一系列目标（任务节点）及其完成条件和奖励，用于引导玩家进度。代表性模组如FTB Quests、Better Questing采用JSON定义任务；原版使用“进度”系统（Advancements）。模板字段包括任务ID、标题、描述、图标、任务条件（一般为“任意完成(anyOf)”或“全部完成(allOf)”)和奖励。常见子类型有章节（Chapter）、任务节点(Task)、条件与奖励(rewards)、触发器(trigger，如击杀、收集、进入生物群系等)。**依赖关系**：任务常依赖方块、物品、实体等其它资产，并最终奖励经验、物品、解锁配方等。在策划中容易遗漏的字段：任务的**图标(icon)**、隐藏或显示标志（Advancement隐藏属性）、奖励运行的命令或函数等。  

  ```mermaid
  flowchart LR
    QuestBook[任务书/任务线] --> Chapter[章节]
    Chapter --> Task[任务节点]
    Task --> Condition[完成条件]
    Task --> Reward[奖励]
  ```
  *图：任务书/任务线的结构示意图*

  **模板示例（任务节点 JSON/YAML）：**  
  ```json
  {
    "id": "quest1",
    "name": "示例任务",
    "description": "完成某件事情",
    "icon": "minecraft:book",
    "tasks": {
      "allOf": {
        "01": {
          "type": "minecraft:inventory_changed",
          "items": [{"item": "minecraft:diamond", "count": 3}]
        }
      }
    },
    "rewards": [
      {"type": "minecraft:item", "item": "modid:reward_item", "count": 1},
      {"type": "minecraft:experience", "amount": 100}
    ]
  }
  ```  
  ```yaml
  id: "quest1"
  name: "示例任务"
  description: "完成某件事情"
  icon: "minecraft:book"
  tasks:
    allOf:
      "01":
        type: "minecraft:inventory_changed"
        items:
          - item: "minecraft:diamond"
            count: 3
  rewards:
    - type: "minecraft:item"
      item: "modid:reward_item"
      count: 1
    - type: "minecraft:experience"
      amount: 100
  ```
  其中`tasks`字段可以使用`anyOf`或`allOf`组合多个子任务，每个子任务指定`type`及其所需条件。FTB Quests的示例结构见。

- **进度/成就（Advancement）**：类似任务系统但更轻量。Minecraft 1.12+实现了数据驱动的进度系统，可在`data/<modid>/advancements/`中定义JSON文件。进度JSON一般包含`display`（图标、标题、描述、框架类型等展示信息）、`criteria`（触发条件集合）、`requirements`（完成条件组）、`rewards`（完成后奖励）。例如，获取一个物品的进度示例：  

  ```json
  {
    "display": {
      "icon": {"item": "minecraft:dirt"},
      "title": "挖掘第一块泥土",
      "description": "获取一块泥土",
      "background": "minecraft:gui/advancements/backgrounds/adventure",
      "frame": "task",
      "show_toast": true,
      "announce_to_chat": true,
      "hidden": false
    },
    "criteria": {
      "got_dirt": {
        "trigger": "minecraft:inventory_changed",
        "conditions": {
          "items": [{"items": "minecraft:dirt"}]
        }
      }
    },
    "requirements": [["got_dirt"]],
    "rewards": {"experience": 10}
  }
  ```  
  ```yaml
  display:
    icon:
      item: "minecraft:dirt"
    title: "挖掘第一块泥土"
    description: "获取一块泥土"
    background: "minecraft:gui/advancements/backgrounds/adventure"
    frame: "task"
    show_toast: true
    announce_to_chat: true
    hidden: false
  criteria:
    got_dirt:
      trigger: "minecraft:inventory_changed"
      conditions:
        items:
          - items: "minecraft:dirt"
  requirements:
    - - "got_dirt"
  rewards:
    experience: 10
  ```  
  如上示例所示，进度使用触发器（`trigger`）和条件（`conditions`）定义解锁逻辑，完成后可授予经验、物品（通过战利品表）、新配方等。表格式的`requirements`支持组合条件（AND/OR），奖励可通过经验或调用函数、给定战利品表等方式实现。

- **生物与Boss（Entities/Mobs）**：包括普通生物、怪物和Boss。主要资产有实体类型注册（通常在代码中定义），**生成蛋（spawn egg）**资源、**生成规则**（代码或JSON）、**AI/行为逻辑**（代码）、**属性值**（代码或附加配置）。可定义实体的**掉落表（loot table）**，路径为`data/<modid>/loot_tables/entities/xxx.json`，指定击败后掉落物品。例如：  

  ```json
  {
    "type": "minecraft:entity",
    "pools": [
      {
        "rolls": 1,
        "entries": [
          {
            "type": "item",
            "name": "modid:custom_drop_item",
            "weight": 1,
            "functions": [{"function": "set_count", "count": {"min": 1, "max": 3}}]
          }
        ]
      }
    ]
  }
  ```  
  ```yaml
  type: "minecraft:entity"
  pools:
    - rolls: 1
      entries:
        - type: "item"
          name: "modid:custom_drop_item"
          weight: 1
          functions:
            - function: "set_count"
              count:
                min: 1
                max: 3
  ```  
  该示例定义一个实体掉落表，每次掉落1至3个`modid:custom_drop_item`。实体生成规则（自然生成在何处出现）通常在代码中实现，依赖于生物群系（biome）、罕见度和其他条件。**子类型**包括被动生物、敌对生物、Boss（自定义AI或更高血量）。**依赖关系**：生物纹理和模型文件、方块碰撞箱、音效等。常被忽略的字段如出生坐标、生成概率等。若使用数据包，也可在`data/<modid>/tags/worldgen/spawn_<type>.json`中定义生成标签。

- **方块 (Blocks)、方块状态 (BlockState) 与方块实体 (BlockEntity)**：方块是核心游戏元素。**定义**包括注册新Block类、材质、模型、方块状态属性和方块实体存储的数据。**用途**如矿石方块、机器方块、装饰方块等。**子类型**：普通方块、多方向方块、水平/垂直方向块（如日志）、可交互块（容器、工作台）、机械组块等。**依赖关系**：方块需要关联方块状态JSON（variants定义旋转、材质），方块模型JSON（定义几何和贴图），纹理贴图（PNG）。例如，简单方块的模型文件示例：

  ```json
  {
    "parent": "block/cube_all",
    "textures": {
      "all": "modid:block/example_block"
    }
  }
  ```  
  ```yaml
  parent: "block/cube_all"
  textures:
    all: "modid:block/example_block"
  ```  
  方块状态文件定义了属性值和对应模型。例如，一个具有可激活属性的方块状态示例：  
  ```json
  {
    "variants": {
      "activated=false": { "model": "modid:block/lamp_off" },
      "activated=true":  { "model": "modid:block/lamp_on" }
    }
  }
  ```  
  ```yaml
  variants:
    activated=false:
      model: "modid:block/lamp_off"
    activated=true:
      model: "modid:block/lamp_on"
  ```  
  方块实体(BlockEntity)用于存储可变数据（如容器物品、电量等），需要在代码中定义并注册相关**NBT结构**。**容易遗漏**：为方块模型和物品模型创建对应的texture图以及lang翻译、方块实体类型注册遗漏数据读写逻辑等。

- **物品 (Items)、工具、武器、装备、材料、消耗品**：通过注册Item类型定义。包括普通物品、食物、工具（Pickaxe、Axe 等）、盔甲、特殊物品。**用途**涵盖玩家可持有的所有物品。**子类型**：可用材质（木、石、铁等）、工具类、附魔类、核心物资（锭、粉末）等。**依赖关系**：每个物品需对应一个模型JSON和贴图。示例物品模型（`assets/<modid>/models/item/example_item.json`）常如下：  

  ```json
  {
    "parent": "item/generated",
    "textures": {
      "layer0": "modid:item/example_item"
    }
  }
  ```  
  ```yaml
  parent: "item/generated"
  textures:
    layer0: "modid:item/example_item"
  ```  
  如果是工具或武器，则一般继承`item/handheld`或`item/handheld_rod`。**备注**：物品模型用`item/`前缀查找PNG贴图。**遗漏字段**：忘记在`lang`文件添加物品名称、未提供物品组（creative_tab）等。物品可附带功能（例如使用行为、属性）通常在代码中实现，部分简单属性可以通过JSON数据驱动（例如可食用属性通过JSON配置）。

- **配方 (Recipes) 与机器/自动化**：配方定义合成或加工流程。放置在`data/<modid>/recipes/`下。**子类型**：工作台合成（shaped/shapeless）、熔炉熔炼（smelting/blasting）、高炉熔炼、烟熏炉、篝火料理、锻造台、锻造模板(1.20+)、等等。例如，有序配方示例：  

  ```json
  {
    "type": "minecraft:crafting_shaped",
    "pattern": [" # ", "###", " # "],
    "key": {
      "#": {"item": "minecraft:iron_ingot"},
      " ": {"item": "minecraft:stick"}
    },
    "result": {"item": "modid:iron_pickaxe", "count": 1}
  }
  ```  
  ```yaml
  type: "minecraft:crafting_shaped"
  pattern:
    - " # "
    - "###"
    - " # "
  key:
    "#":
      item: "minecraft:iron_ingot"
    " ":
      item: "minecraft:stick"
  result:
    item: "modid:iron_pickaxe"
    count: 1
  ```  
  熔炉熔炼等配方示例类似，只需修改`type`和相关字段（`ingredient`/`result`，可选`experience`和`cookingtime`）。**机器/自动化**资产通常包括机组Block/BlockEntity（多格结构、多级GUI、能量系统）、动力组件、传输装置等，这些是底层代码实现或通过数据驱动框架定义的系统，资源表现为纹理、模型、GUI画布。**依赖关系**：配方依赖已有物品/方块ID，机器依赖配方和属性，还需配合进度/科技树推进。常漏项：忘记同时添加Shapeless和Shaped版本，遗漏配方类别（未放在正确目录或命名错误）等。

- **核心机制、状态效果、能力、技能**：通常由代码实现，定义游戏玩法的新规则。**核心机制**如魔力/能量系统、科技进阶系统；**状态效果**（Potion Effects）则可在数据驱动或代码中定义，包括持续时间、颜色、效果属性（Fabric允许通过JSON注册新效果）；**能力/技能**（常见于RPG模组）可通过自定义数据包格式或事件系统实现。虽然缺乏统一JSON标准，策划时应设计必要的**数据字段**（如效果持续、消耗条件、冷却等），并备注依赖（比如是否需要属性、哪种触发器）。避免遗漏：未声明新机制与原游戏进度或物品的关联规则，或缺少对应的测试用例。

- **维度 (Dimension)、生物群系 (Biome)、结构 (Structure)、地牢、矿脉与世界生成**：描述世界生成的新内容。**维度**通过`data/<modid>/dimension/`下JSON定义（包括维度类型`type`和生成器`generator`等）；例如创建类地狱维度：  

  ```json
  {
    "type": "minecraft:overworld",
    "generator": {
      "type": "minecraft:noise",
      "settings": "minecraft:overworld",
      "biome_source": {"type": "minecraft:multi_noise", "preset": "nether"}
    }
  }
  ```  
  ```yaml
  type: "minecraft:overworld"
  generator:
    type: "minecraft:noise"
    settings: "minecraft:overworld"
    biome_source:
      type: "minecraft:multi_noise"
      preset: "nether"
  ```  
  **生物群系**通过`data/<modid>/worldgen/biome/`定义，自定义参数（地形、高度、地表块组）；**结构**（生成的建筑，如神殿、矿洞）通常以`.nbt`文件储存在`data/<modid>/structures/`并在`/worldgen/structure`中引用；**矿脉**、**地牢**可用`worldgen/configured_feature`和`feature`文件定义。**用途**：构建游戏新地形体验；**依赖关系**：方块、植被、实体、维度类型等资源共同作用。漏项：忘记在`DimensionType`关联新的生物群系列表或未在结构中指定合法方块等。

- **植物、农作物、树木、流体**：定义新的植被方块及其生长行为。植物/农作物一般是方块类（带有成长阶段状态）。**流体**（如自定义液体）在资源层次包括流体模型、流动贴图和方块定义（`flowing`与`still`状态）。**依赖关系**：植物依赖上层土壤类型（如farmland）、种子物品、灌溉机制等；流体需定义粘度、密度等属性。遗漏项：植物成长条件（最低光照、土壤类型）未在逻辑中处理；流体贴图缺失上下文模型。

- **GUI/HUD/容器与交互**：模组新增的界面元素，例如机器界面、物品栏、HUD提示等。主要资产是**屏幕布局定义**和**纹理图**。Fabric/Forge通常通过代码实现界面布局，而界面纹理在`assets/<modid>/textures/gui/`下。**依赖关系**：与容器（Container/Menu）配合，以同步物品槽、进度条。漏项：忘记在语言文件添加GUI标题；未注册屏幕处理类。

- **音效、粒子、动画、模型、贴图、图标**：视觉与听觉资源。**音效**在`assets/<modid>/sounds.json`中注册事件及文件路径；每个音效定义可指定音频文件名、音量、音调。**粒子**在`assets/<modid>/particles/`下JSON定义，如Fabric示例，简单粒子文件只需指定贴图数组。**动画**（如实体或方块的模型动画）依赖自定义`.mcmeta`或着色器脚本。**模型和贴图**：方块/物品模型前已述，**图标**在GUI中显示的纹理，可为独立PNG（通常放`textures/gui/`）。**依赖**：这些资源仅供客户端呈现，配置正确路径至关重要。遗漏：漏加音效到`sounds.json`，粒子贴图与注册名不一致，或语言键未翻译动画文本说明。

- **文本、本地化、书籍/图鉴/教程**：所有可见文本内容。包括语言文件、书籍内容、地图指引等。1.13+版本中语言文件为JSON格式（`assets/<modid>/lang/zh_cn.json`），键值对定义界面显示文本。例如：
  ```json
  {
    "item.modid.example_item": "示例物品",
    "advancement.modid.example_reward.title": "奖励解锁"
  }
  ```
  ```yaml
  "item.modid.example_item": "示例物品"
  "advancement.modid.example_reward.title": "奖励解锁"
  ```  
  图书/图鉴内容一般通过特殊物品与语言键或Datapack功能实现。**依赖**：语言键必须与代码或资源中的实际ID对应，否则显示键名。遗漏常见于漏写翻译键或使用错误格式（1.12.2以前使用`.lang`文件、1.13后使用`.json`）。

- **配置、数据包、标签、战利品表、脚本/API、兼容性与测试资产**：  
  - **配置文件**：如Forge的`*.toml`（通常位于`config/`）、Fabric常用`*.json`/`*.yml`（Cloth Config）。定义模组参数、难度、启用/禁用特性等。**依赖**：配置需要在代码中读取，一致性极其重要。  
  - **数据包**：模组可附带或要求的数据包，允许内容模块化加载，如自定义进度、世界生成、附加命令功能等。  
  - **标签 (Tags)**：在`data/<modid>/tags/`下定义项（方块、物品、实体、流体、地形等）的集合。例如`data/minecraft/tags/items/planks.json`可列出全部**原木木板**类型示例中使用了tag。结构：  
    ```json
    {
      "replace": false,
      "values": ["minecraft:oak_planks", "modid:custom_planks"]
    }
    ```  
  - **战利品表**：前文实体提及，其他如箱子、钓鱼、贸易可使用同格式。  
  - **脚本/API**：若模组支持命令或脚本定制，需要额外文档和模板（通常不公开格式）。  
  - **兼容性与测试资产**：测试用例、示例世界、质量保障文档等，用于集成测试和兼容性验证。**依赖**：特定加载器或其他模组时需兼容性标签、条件（如Fabric下的条件加载）。  
  **遗漏风险**：遗漏任何方面的测试，都可能导致模组崩溃或与其他模组冲突；例如Forge模组的配置遗漏，Fabric下的条件标签未处理等。

所有以上资产可分为：**玩家可见内容资产**（物品、方块、任务、GUI、图标、文本等）、**底层技术资产**（代码注册、配置、脚本、测试）、**项目管理/设计文档**（需求文档、任务书、路线图等）。在实际制作中，应明确标注这些分类并分工管理。

## 模组类型差异

不同类型模组在资产组合上偏重不同内容：

- **轻量内容扩展**：侧重少量新物品、方块和简单配方，极少或无新机制、世界生成或进度内容，资产量小。重点提供纹理、模型和简易配方，不需复杂代码。  
- **科技模组**：重点在多级**机械与配方**。通常包括新机器方块（多格结构）、能量系统（电力流）、大量材料/元件、现代GUI界面，以及配套的技术树或进度指引。会补充许多复杂的`BlockEntity`、图表/手册、测试案例。任务/故事部分相对较少，更多依赖代码和数据驱动（多使用数据生成工具生成配方、机GUI等）。  
- **魔法模组**：特色是**魔法机制**（咒语、魔法法阵、魔典）、可能加入新维度或生物群系。资产重点在魔法相关物品（魔杖、宝珠等）、对应效果状态、祭坛/结构方块、符文式配方和魔法进度线。常会配合模组内书籍/指南（图鉴）解释机制，也可能提供基于Advancement的魔法体系进度。  
- **冒险/RPG模组**：强调**任务线和故事**，例如NPC对话、任务触发器、遗迹/地下城结构、生物群系装饰等。资产多样：任务书（Quest Book）或进度、剧情文本、特殊生物/Boss、新维度或特殊地形、装备和物品（神器）、地图/指引。侧重内容丰富和剧情感，而非技术系统。  
- **整合包/任务包（Modpack）**：自身不一定有新机制，多依赖已整合的模组。额外资产通常是**任务书**和**自定义进度**（使用Quest模组或Advancement）、资源包定制、兼容性补丁、小型Lua/Mcfunction脚本。更关注整体平衡和引导，而非单一模组资产创建。  

不同类型优先级示例如下：

| 模组类型   | 重点资产                                  | 示例                                                         |
|----------|---------------------------------------|------------------------------------------------------------|
| 轻量扩展   | 简单物品、方块、少量配方                           | 仅增加几种装饰方块或材料                                        |
| 科技      | 新机器方块、能源/液体系统、多级配方、进度              | 热力学类模组（Thermal）、Mekanism风格                              |
| 魔法      | 魔法物品、法阵结构、新维度/生物群系、图鉴、魔法任务      | Botania、Astral Sorcery、Ars Nouveau                              |
| 冒险/RPG | 任务书/剧情、Boss/NPC、生物群系装饰、新图腾新怪、装备     | Roguelike Adventures、RLCraft集成包                               |
| 整合包    | 任务书进度、数据包整合、脚本兼容、配置统一              | FTB任务包、Feed The Beast整合任务包                              |

## 目录结构与命名规范

模组资源通常组织在`src/main/resources`下，如下示例：  

```
src/main/resources/
├─ assets/<modid>/
│   ├─ blockstates/… （方块状态 JSON）
│   ├─ models/
│   │   ├─ block/… （方块模型 JSON）
│   │   └─ item/…  （物品模型 JSON）
│   ├─ textures/
│   │   ├─ block/… （方块贴图 PNG）
│   │   ├─ item/…  （物品贴图 PNG）
│   │   ├─ gui/…   （界面贴图）
│   │   └─ ... 
│   ├─ lang/zh_cn.json … （语言翻译文件）
│   └─ sounds.json … （音效注册）
├─ data/<modid>/
│   ├─ recipes/… （配方 JSON）
│   ├─ loot_tables/… （战利品表 JSON）
│   ├─ advancements/… （进度 JSON）
│   ├─ tags/
│   │   ├─ blocks/… （方块标签 JSON）
│   │   ├─ items/…  （物品标签）
│   │   └─ ... 
│   ├─ worldgen/
│   │   ├─ biome/… （生物群系 JSON）
│   │   ├─ configured_structure/… （结构）
│   │   └─ dimension/… （维度 JSON）
│   └─ ... 
└─ META-INF/
    └─ mods.toml / neoforge.mods.toml  （模组元数据）

```

Teacon指南指出，`assets`目录对应资源包资源（模型、纹理、语言等），`data`目录对应数据包资源（配方、进度、标签等），其中文件路径与资源标识符一一对应。例如资源路径`modid:item/compass`对应文件`assets/modid/models/item/compass.json`。**命名规范**上，命名空间（namespace）通常使用全小写字母和下划线构成的模组ID，资源ID也应小写并用下划线分隔（如`iron_ingot`）。路径中的文件名**建议使用内容ID**，保持简明。例如配方文件放`data/<modid>/recipes/`下，其文件名建议用成品ID。

## 资产制作流程与验收清单

**制作流程**一般包括：需求分析 → 设计文档/任务书撰写 → 资源创建（代码、模型、贴图、文本）→ 数据/代码注册 → 集成测试 → 优化、验收。推荐流程：  
1. **设计阶段**：明确模组类型和范围，撰写任务书及功能需求，列出资产清单（物品、方块、任务等），制作原型文档。  
2. **资源制作**：按清单创建模型/贴图、写配方和进度数据、编写代码实现核心机制、撰写语言本地化文本。  
3. **集成与测试**：将资源放入正确目录，使用游戏内功能或开发工具加载验证；编写自动化/手动测试（例如Forge Tester）覆盖主要功能；测试不同版本兼容性。  
4. **验收**：检查每项资产的完整性与合理性，确保没有遗漏或命名错误。   

**验收清单（示例）**：  

- 基础资产：所有物品/方块都有对应的模型和贴图文件；语言文件包含所有键值；配方和进度能在游戏中正确加载。  
- 功能验证：任务/进度触发正确；机器工作流程正常；实体掉落符合设计；世界生成符合预期。  
- 兼容性：检查与目标Minecraft版本和主要其他模组的交互，如互补配方、Tag兼容；根据加载器（Forge/Fabric）使用正确格式和配置。  
- 配置和文档：提供必要的配置示例；撰写README或Wiki解释模组机制和使用方法。  

## 示例模组：**神秘洞窟**资产清单

假设一个小型冒险模组“神秘洞窟”（MysticCavern），包括任务线、洞穴生物、神秘方块和物品、成就、结构等。示例资产清单如下：

- **任务书/进度**：  
  - 文件：`data/mysticcavern/advancements/start.json` ——进度“进入神秘洞窟”  
  - `data/mysticcavern/advancements/find_treasure.json` ——进度“找到宝藏”  
- **任务节点**：使用FTB Quests示例：  
  - `config/ftbquests/quests/mystic_chapter.json` 包含章节和任务  
  - 任务定义包括收集宝石、击败Boss等  
- **生物/Boss**：  
  - 注册新实体“MysticSpider”（代码中），  
  - 掉落表：`data/mysticcavern/loot_tables/entities/mystic_spider.json`  
  - 生物蛋资源：`assets/mysticcavern/textures/item/mystic_spider_spawn.png`，`models/item/mystic_spider_spawn.json`  
- **方块**：  
  - `assets/mysticcavern/blockstates/mystic_ore.json` & 模型`models/block/mystic_ore.json` （自定义矿石）  
  - `assets/mysticcavern/blockstates/magic_altar.json` & `models/block/magic_altar.json`（神秘祭坛方块）  
- **物品**：  
  - 模型`assets/mysticcavern/models/item/mystic_gem.json`；纹理`textures/item/mystic_gem.png`（神秘宝石）  
  - `assets/mysticcavern/models/item/mystic_sword.json`（魔法剑）  
- **配方**：  
  - `data/mysticcavern/recipes/mystic_sword.json`（神秘宝石合成魔法剑）  
  - `data/mysticcavern/recipes/mystic_pickaxe.json`（矿石合成镐）  
- **机器/自动化**：  
  - **无**（示例模组不包含现代机器系统）  
- **核心机制**：  
  - 新状态效果`MysticAura`（1秒钟内附近实体发光），描述放在`lang`中  
  - 在玩家戴宝石时触发Buff（代码实现）  
- **成就/进度**：见上任务书/进度  
- **维度/生物群系**：  
  - 无新维度；  
  - `data/mysticcavern/worldgen/biome/mystic_cave.json` 定义一个“神秘洞窟”生物群系；  
  - `data/mysticcavern/worldgen/configured_structure/mystic_temple.json`（结构配置，关联NBT结构）。  
- **植物/流体**：  
  - 无（可以加入发光蘑菇等）  
- **GUI/HUD**：  
  - 无特殊GUI，仅使用进度和物品描述  
- **音效/粒子**：  
  - `assets/mysticcavern/sounds.json`定义Boss嘶吼声；`sounds/mystic_boss.ogg`  
  - `assets/mysticcavern/particles/glow.json` （发光粒子，纹理`textures/particle/glow.png`）  
- **文本/本地化**：  
  - `assets/mysticcavern/lang/zh_cn.json` 包含物品名、成就文本、Boss名字等；  
  - `lang/en_us.json`（英文版）。  
- **配置/API/测试**：  
  - 无特殊配置；  
  - 提供模组介绍文档；  
  - 单元测试检查关键配方与注册。  

以上目录与文件构成示例模组的完整资产列表，可复制为新项目模板进行扩展。

## 参考资料

- MinecraftWiki（数据包、进度、配方等内容）  
- Fabric与Forge官方文档（块状态、进度生成、音效、粒子等）  
- 代表性模组设计（FTB Quests任务格式等）  
- 规范指南与案例（TeaCon模组开发指南、MC百科）  

以上报告归纳了Minecraft模组开发所需的全套资产类型，并提供结构化模板与流程建议，旨在为模组策划与制作提供全面参考。

