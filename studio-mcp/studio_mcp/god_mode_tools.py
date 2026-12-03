from __future__ import annotations

import threading
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StrictInt, StrictStr

from .live_debugger_client import BridgeClient, BridgeError
from .command_retrieval import rank_command_candidates
from .command_policy import build_command_plan, normalize_command


COMMAND_SEARCH_HINTS = {
    "fill": "区域填充 批量替换方块 大面积铺方块 清空区域 地形编辑 削平山地 削山 建造 建筑 fill area replace blocks terrain flatten",
    "setblock": "设置单个方块 放置一个方块 修改方块 place one block set block",
    "clone": "复制区域 复制建筑 克隆结构 建造 建筑 城堡 copy area building structure duplicate",
    "summon": "生成生物 召唤实体 村民 怪物 npc spawn entity mob villager",
    "place": "放置结构 生成结构 特征 建造 建筑 城堡 structure feature place",
    "tp": "传送 玩家位置 teleport move player coordinates",
    "teleport": "传送 玩家位置 tp move player coordinates",
    "execute": "以实体身份执行 在位置执行 命令组合 as at positioned run command chain",
    "time": "时间 白天 黑夜 黎明 黄昏 day night dawn sunset",
    "weather": "天气 下雨 雷暴 晴天 rain thunder clear storm",
    "gamerule": "游戏规则 世界设置 规则 mob griefing keep inventory",
    "effect": "药水效果 状态效果 potion status effect buff debuff",
    "locate": "寻找结构 寻找生物群系 定位结构 biome structure find",
    "give": "给予物品 发放物品 inventory item grant",
    "kill": "清除实体 杀死生物 删除实体 remove entity mob",
    "attribute": "属性 修改属性 entity attribute",
    "data": "实体数据 nbt 数据标签 查看数据 modify nbt",
    "function": "函数 数据包宏 批量命令 datapack macro sequence",
    "particle": "粒子 特效 visual effect particles",
    "playsound": "播放声音 音效 sound audio",
    "worldborder": "世界边界 border size",
    "difficulty": "难度 difficulty peaceful easy normal hard",
    "gamemode": "游戏模式 creative survival adventure spectator",
    "spawnpoint": "重生点 玩家出生点 spawn point",
    "setworldspawn": "世界出生点 设置出生点 world spawn",
    "experience": "经验等级 experience xp level",
    "enchant": "附魔 enchant item",
    "item": "物品栏 修改物品 替换物品 inventory item modify",
    "loot": "战利品 loot table drop",
    "worldedit": "区域编辑 选区 复制粘贴 schematic 建筑编辑 world edit",
    "we": "区域编辑 选区 复制粘贴 schematic 建筑编辑 world edit",
}



def register_god_mode_tools(server: MCPServer, connection_file: Path | None) -> list[str]:
    """Register read-only command discovery and preview-only planning. No command execution."""
    lock = threading.Lock()
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

    def request(command: str, **arguments: Any) -> dict[str, Any]:
        if connection_file is None or not connection_file.is_file():
            raise ToolError("RUNTIME_UNAVAILABLE: configure a compatible Fabric Companion connection.json.")
        with lock:
            try:
                with BridgeClient(connection_file) as bridge:
                    if command not in bridge.capabilities:
                        raise ToolError("CAPABILITY_UNAVAILABLE: " + command)
                    return bridge.request(command, **arguments)
            except ToolError:
                raise
            except (BridgeError, OSError, ValueError) as exc:
                raise ToolError("RUNTIME_UNAVAILABLE: " + str(exc)) from exc

    def read_catalog() -> tuple[list[dict[str, Any]], bool]:
        commands: list[dict[str, Any]] = []
        offset = 0
        total = None
        limit = 8
        while offset < 500:
            requested = min(limit, 500 - offset)
            page = request("command_catalog", offset=offset, limit=requested)
            entries = page.get("commands")
            if not isinstance(entries, list) or len(entries) > requested:
                raise ToolError("COMMAND_CATALOG_INVALID")
            if page.get("offset") != offset or page.get("limit") != requested:
                raise ToolError("COMMAND_CATALOG_INVALID: page coordinates mismatch")
            page_total = page.get("total")
            if isinstance(page_total, bool) or not isinstance(page_total, int) or page_total < 0:
                raise ToolError("COMMAND_CATALOG_INVALID: total is invalid")
            if total is None:
                total = page_total
            elif total != page_total:
                raise ToolError("COMMAND_CATALOG_CHANGED: retry the search")
            if offset == 0 and (
                page.get("operator_id") != "MMS_AI_OPERATOR"
                or page.get("operator_entity_bound") is not False
                or page.get("permission_view") != "ALL_PERMISSIONS"
                or page.get("execution_enabled") is not False
            ):
                raise ToolError("COMMAND_OPERATOR_INVALID")
            commands.extend(item for item in entries if isinstance(item, dict))
            offset += len(entries)
            if offset >= (total or 0) or not entries:
                break
        return commands, bool(total is not None and len(commands) < total)

    @server.tool(annotations=read_only)
    def mms_search_commands(
        query: Annotated[str, Field(min_length=1, max_length=160)],
        limit: Annotated[StrictInt, Field(ge=1, le=20)] = 10,
    ) -> dict[str, Any]:
        """Search live Brigadier command roots using explainable Chinese-English BM25F retrieval."""
        commands, truncated = read_catalog()
        results = rank_command_candidates(query, commands, COMMAND_SEARCH_HINTS, limit)
        return {
            "query": query, "total_indexed": len(commands), "catalog_truncated": truncated,
            "results": results, "result_count": len(results),
            "ranking_score_semantics": "relative_ranking_signal_not_probability",
            "manifest_metadata_untrusted": True, "execution_performed": False,
        }

    @server.tool(annotations=read_only)
    def mms_plan_command_task(
        goal: Annotated[str, Field(min_length=3, max_length=320)],
        candidate_limit: Annotated[StrictInt, Field(ge=1, le=3)] = 3,
    ) -> dict[str, Any]:
        """Rank command candidates and inspect Brigadier usage paths in one read-only planning call."""
        commands, truncated = read_catalog()
        candidates = rank_command_candidates(goal, commands, COMMAND_SEARCH_HINTS, candidate_limit)
        planned = []
        failures = 0
        for candidate in candidates:
            name = candidate["name"]
            try:
                inspected = request("command_inspect", name=name)
                if not isinstance(inspected, dict) or inspected.get("command") != name or inspected.get("execution_enabled") is not False:
                    raise ToolError("COMMAND_INSPECTION_INVALID")
                usages = inspected.get("usages", [])
                planned.append({
                    **candidate,
                    "inspection": {
                        "status": "available", "command": name,
                        "usages": usages[:4] if isinstance(usages, list) else [],
                        "smart_usage": inspected.get("smart_usage", [])[:4],
                        "children": inspected.get("children", [])[:4],
                        "execution_enabled": False,
                    },
                })
            except ToolError as exc:
                failures += 1
                planned.append({**candidate, "inspection": {"status": "unavailable", "reason": str(exc)[:160], "execution_enabled": False}})
        return {
            "goal": goal, "operator": "MMS_AI_OPERATOR", "candidates": planned,
            "catalog_truncated": truncated, "inspection_failures": failures,
            "execution_performed": False, "execution_allowed": False,
        }

    @server.tool(annotations=read_only)
    def mms_inspect_command(name: Annotated[str, Field(min_length=1, max_length=64)]) -> dict[str, Any]:
        """Inspect a live command root, Brigadier usage paths and child nodes; never executes."""
        return request("command_inspect", name=name)

    @server.tool(annotations=read_only)
    def mms_validate_command(command: Annotated[str, Field(min_length=1, max_length=512)]) -> dict[str, Any]:
        """Parse a command with live Brigadier and report syntax validity only; never executes."""
        return request("command_validate", command=command)

    @server.tool(annotations=read_only)
    def mms_plan_command_batch(
        commands: Annotated[list[StrictStr], Field(min_length=1, max_length=8)],
    ) -> dict[str, Any]:
        """Validate 1–8 complete commands and produce a conservative preview-only risk plan."""
        normalized = []
        for command in commands:
            try:
                normalized.append(normalize_command(command))
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
        validations = [request("command_validate", command=command) for command in normalized]
        try:
            plan = build_command_plan(normalized, validations)
        except ValueError as exc:
            raise ToolError("COMMAND_PLAN_INVALID: " + str(exc)) from exc
        plan["validated_against"] = "live_integrated_server_brigadier_dispatcher"
        plan["world_state_simulated"] = False
        plan["policy_is_semantic_proof"] = False
        plan["execution_performed"] = False
        return plan

    return ["mms_search_commands", "mms_plan_command_task", "mms_inspect_command", "mms_validate_command", "mms_plan_command_batch"]
