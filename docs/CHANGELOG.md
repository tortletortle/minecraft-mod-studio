# Changelog

## V2.7 — Studio MCP 方向（当前主要开发版本）
- 新增面向 Mod Studio 功能域的 MCP 服务端 `runtime-companion/tools/studio_mcp.py`：49 个工具先设计后实现，内容工具为占位 stub（返回 `not_implemented`，无副作用）。
- 新增调用检测/分析引擎 `runtime-companion/tools/studio_telemetry.py`：JSONL 记录每次调用（参数/耗时/状态/参数哈希），提供统计与重复调用、热点工具、调用序列、未使用工具分析及优化建议。
- 规划文档：功能看板 `docs/feature-kanban.md`（交互版 `feature-kanban.html`）、物品管理与挂载设计 `docs/ITEM_MANAGEMENT.md`。
- 文档：`runtime-companion/tools/STUDIO_MCP.md`（工具目录 / 运行 / 接入 / 实现模式）。
- 测试：`runtime-companion/tests/test_studio_telemetry.py`（10 项通过，含服务端构建与调用记录）。
- **本方向（MCP 工具面 + 调用检测）定为当前主要开发版本。**

## V2.5 — 开发快照
- 静态 3D 模型工作台、模型元素编辑与撤销。
- 主程序及 V1.9–V2.5 原始测试报告快照同步至本仓库。
- 本地历史、测试脚本及 CI 尚未完整迁入；真实 Fabric 运行尚未验收。

## V2.4
- 关联资源递归迁移、命名空间重映射与冲突检查。

## V2.3
- 基于共享材料标签的跨模组配方适配分析。

## V2.2
- JAR/ZIP 资源管理库、来源追踪及非破坏式修改。

## V2.1
- Fabric 构建及服务端启动验收框架（本地编译环境受限）。

## V2.0
- 蓝图调试器、断点和单步执行。

## Unreleased（初始建仓）
- 建仓骨架（源码待迁入）。
