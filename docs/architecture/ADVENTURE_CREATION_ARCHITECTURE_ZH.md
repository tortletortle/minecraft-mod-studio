# 冒险内容与整合包创作架构

> 状态：L0 设计方向；领域模型和导出能力待原型验证
> 日期：2026-11-29

## 1. 为什么需要独立的 Adventure 域

任务书、剧情、NPC、地图和建筑不是普通物品或方块的附属字段。它们共同构成一段可游玩的体验，需要自己的对象关系、状态和验证规则。

因此建议增加 AdventureProject 作为一等项目类型，并允许 ModpackProject 组合 AdventureProject、ModProject、ResourceProject 和外部模组清单。

## 2. Adventure Project 的核心对象

| 对象 | 作用 |
|---|---|
| Quest | 一个任务或剧情节点，包含目标、状态和前后置关系 |
| Objective | 任务中的可验证目标，例如到达地点、取得物品、击败实体或与 NPC 对话 |
| NPC | 冒险中的角色定义、外观、属性和交互入口 |
| Dialogue | 对话节点、选项、条件和后续跳转 |
| JournalEntry | 任务书/日志中展示给玩家的内容 |
| Location | 地图中的地点、区域、坐标或结构引用 |
| Structure | 建筑、房间、地牢、关卡和可复用空间模板 |
| Trigger | 触发任务或机制的事件来源 |
| Condition | 判断任务是否可以开始、推进或完成的条件 |
| Reward | 任务完成后给予的物品、效果、权限或后续解锁 |
| NarrativeVariable | 剧情或任务状态中需要持久化的变量 |

这些对象通过稳定 ID 关联。任务文本可以自然语言编写，但任务推进条件必须转换成可验证的结构化条件。

## 3. 任务书与任务图

任务书是玩家侧的呈现入口，Quest Graph 是系统侧的逻辑结构。两者应分开：

- Quest Graph 保存任务节点、依赖、目标、条件、状态和奖励。
- JournalEntry 保存玩家看到的标题、描述、提示、地图标记和完成记录。
- Dialogue 决定 NPC 与玩家之间的叙事交互。
- Trigger / Condition 决定何时允许任务开始、更新或完成。
- Mechanic 模块负责具体玩法效果，例如开门、机关、战斗、物品使用或状态变化。

不要把所有任务规则写在一段提示词或一个 NPC 对话文件里。文本叙事和可执行逻辑应当分离，才能验证和调试。

## 4. 建议的数据关系

~~~mermaid
flowchart TD
    Q[Quest] --> O[Objectives]
    Q --> J[Journal Entries]
    Q --> D[Dialogue]
    Q --> T[Triggers]
    T --> C[Conditions]
    O --> L[Locations]
    O --> N[NPCs]
    O --> S[Structures]
    Q --> R[Rewards]
    O --> M[Mechanics]
    N --> D
    S --> L
~~~

一个 Quest 可以包含多个 Objective；Objective 可依赖 NPC、Location、Structure 或 Mechanic。Quest Graph 应检测循环依赖、不可达节点、缺少目标、无效引用和无法满足的条件。

## 5. NPC 与剧情设计

NPC 应由独立定义驱动，至少区分：

- 身份与显示信息；
- 外观、模型、纹理和动画引用；
- 交互入口；
- 对话图；
- 可触发的任务；
- 条件与状态；
- 关联机制。

同一 NPC 可以在多个任务中被引用，但不能把 NPC 的所有行为都塞进某一个任务的专属上下文。NPC 的实体实现与剧情数据也要分层：实体运行时负责存在、移动和交互，Dialogue / Quest 数据负责叙事内容和任务状态。

## 6. 地图、建筑与关卡

建筑和地图既是可视化创作对象，也是任务逻辑的空间依赖：

- Location 提供稳定的区域或地点标识；
- Structure 提供建筑/房间/地牢等空间资源；
- Quest Objective 引用 Location 或 Structure，而不是复制一份坐标文本；
- 结构生成、数据包导出和运行时验证由适配器提供；
- 地图标记、玩家提示和任务书展示引用同一个地点 ID。

应复用已有 Structure Studio、成熟建筑工具和 Minecraft 数据包机制。结构编辑器不应被迫重写成任务编辑器；任务系统通过稳定引用消费结构产物。

## 7. Modpack Project 的组合模型

ModpackProject 是发布和安装组合层，至少需要管理：

- 模组 ID、版本、来源和文件哈希；
- Minecraft / Loader / API 目标版本；
- 资源包、配置和数据包；
- 地图、结构与 AdventureProject；
- 依赖、冲突和兼容性诊断；
- 启动参数、安装说明和版本锁定。

整合包中的每个内容都应能追溯来源。缺失依赖、重复资源、版本冲突和不兼容配置必须在导出前报告。

## 8. 首个可验证纵向切片

不要一开始实现完整剧情编辑器。建议首个切片包含：

1. 创建一个 AdventureProject。
2. 创建一个 Quest 和两个 Objective。
3. 创建一个 NPC 与一段分支对话。
4. 关联一个 Location 或 Structure。
5. 设置一个 Trigger / Condition 和一个 Reward。
6. 在任务书预览中显示任务状态。
7. 运行确定性检查：引用完整、任务图无非法循环、条件可解析、奖励类型有效。
8. 导出到选定的 Minecraft 数据包/模组适配器。
9. 在一次性测试世界中验证任务触发和状态变化。

完成这一切片后，再增加复杂分支剧情、地牢、机关、多人任务和整合包发布。

## 9. 需要后续验证的关键问题

- 不同 Minecraft 版本和 Loader 对任务状态、数据包与实体交互的支持差异。
- 任务状态应存放在世界、玩家还是独立存档命名空间。
- 多人游戏中任务状态的归属和同步规则。
- NPC 对话、任务书 UI 和外部任务模组之间的兼容边界。
- 结构和地图导入的来源、许可、体积和安全限制。

以上均为待验证设计问题，不应提前标记为已实现。
