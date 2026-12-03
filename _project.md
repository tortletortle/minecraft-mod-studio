# Minecraft 模组制作器

- 仓库：https://github.com/tortletortle/minecraft-mod-studio （Private）
- 路径：`01_Projects/minecraft-mod-studio`
- 进度：V2.5 主程序及 V1.9–V2.5 测试报告快照已同步。
- 当前主要开发方向（V2.7）：Studio MCP 工具面 + 调用检测（`runtime-companion/tools/studio_mcp.py`）。工具目录见 `runtime-companion/tools/STUDIO_MCP.md`，功能看板见 `docs/feature-kanban.md`，物品管理与挂载设计见 `docs/ITEM_MANAGEMENT.md`。
- 批次：第 1 批
- 下一步：先修 Live Debugger `connection.json` 的 `mod_version` 与 Python BridgeClient 字段校验不一致（实机 FAIL）；再补生成生物 JAR 后做属性/动画实机门闩。验收证据见 `07_Temp/mms-live-debugger-acceptance/evidence/V26_RUNTIME_ACCEPTANCE_REPORT.md`。
