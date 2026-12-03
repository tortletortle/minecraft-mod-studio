#!/usr/bin/env python3
"""Expose the Minecraft Mod Studio feature surface to an MCP client over stdio.

DESIGN-FIRST SCAFFOLD
----------------------
Every content tool below is pre-designed with a stable name, description and
typed input schema, but its execution logic is intentionally left as a *stub*
(it returns ``status="not_implemented"``). Real behaviour will be filled in
later against the same interface, so MCP clients can already integrate.

CALL TELEMETRY / INTERFACE DETECTION
------------------------------------
Every tool call (including the telemetry meta-tools) is recorded by
``studio_telemetry`` to a JSONL log. The ``studio_telemetry_*`` tools expose
summary / recent / analysis views so the call logic can be reviewed and
optimized later (duplicate calls, hot tools, sequences, unused tools).

Run as a server:
    python studio_mcp.py
Inspect recorded calls (no server):
    python studio_mcp.py --report
    python studio_telemetry.py --analyze
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from studio_telemetry import Telemetry, sanitize
from studio_store import StudioStore


class ToolReply(BaseModel):
    result: dict[str, Any]


SERVER_INSTRUCTIONS = (
    "Minecraft Mod Studio content tools. Tools are grouped by domain: platform, "
    "items, blocks, entities, recipes, quests, worldgen, gui, audio, text, data, "
    "validate, export and resource. Most content tools are DESIGN-ONLY stubs: they "
    "validate their inputs and return status=\"not_implemented\" with the received "
    "arguments; they do not mutate or export anything yet. Do not claim a content "
    "change or export succeeded unless a tool result confirms it. Every call is "
    "recorded for later call-pattern analysis; use the studio_telemetry_* tools to "
    "inspect usage, duplicates, hot tools and unused tools."
)


def build_server(telemetry_path: Path | None = None) -> MCPServer:
    telemetry = Telemetry(telemetry_path)
    store = StudioStore()
    server = MCPServer("Minecraft Mod Studio Tools", instructions=SERVER_INSTRUCTIONS)

    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
    mutating = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    destructive = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

    catalog: list[dict[str, str]] = []

    def tool(category: str, annotations: ToolAnnotations):
        """Register a tool and remember it in the catalog for unused-tool analysis."""

        def decorator(fn):
            catalog.append(
                {
                    "name": fn.__name__,
                    "category": category,
                    "description": (fn.__doc__ or "").strip().splitlines()[0]
                    if fn.__doc__
                    else "",
                }
            )
            return server.tool(annotations=annotations)(fn)

        return decorator

    def stub(category: str, args: dict[str, Any]) -> ToolReply:
        """Execute a StudioStore operation and record its outcome."""
        name = sys._getframe(1).f_code.co_name
        safe = sanitize(dict(args))
        started = time.perf_counter()
        try:
            result = store.dispatch(category, name, safe)
        except Exception as exc:  # noqa: BLE001 - surfaced to MCP client
            telemetry.record(category, name, safe, status="error",
                             duration_ms=(time.perf_counter() - started) * 1000.0,
                             error=str(exc))
            raise ToolError(f"{name} failed: {exc}") from exc
        status = result.get("status", "ok") if isinstance(result, dict) else "ok"
        telemetry.record(category, name, safe, status=status,
                         duration_ms=(time.perf_counter() - started) * 1000.0)
        return ToolReply(result={"tool": name, "category": category, **result})

    def respond(category: str, args: dict[str, Any], compute) -> ToolReply:
        """Run an implemented meta-tool and record its call."""
        name = sys._getframe(1).f_code.co_name
        safe = sanitize(dict(args))
        started = time.perf_counter()
        try:
            result = compute()
        except Exception as exc:  # noqa: BLE001 - surfaced to MCP client
            telemetry.record(
                category,
                name,
                safe,
                status="error",
                duration_ms=(time.perf_counter() - started) * 1000.0,
                error=str(exc),
            )
            raise ToolError(f"{name} failed: {exc}") from exc
        telemetry.record(
            category,
            name,
            safe,
            status="ok",
            duration_ms=(time.perf_counter() - started) * 1000.0,
        )
        return ToolReply(result=result)

    # ------------------------------------------------------------------
    # Project / platform
    # ------------------------------------------------------------------
    @tool("platform", mutating)
    def studio_project_create(
        mod_id: str,
        name: str = "",
        loader: str = "fabric",
        minecraft_version: str = "",
        mod_type: str = "lightweight",
    ) -> ToolReply:
        """(planned) 创建工程：modid、显示名、加载器(Fabric/Forge/NeoForge)、MC 版本、模组类型。"""
        return stub("platform", locals())

    @tool("platform", read_only)
    def studio_project_open(source: str) -> ToolReply:
        """(planned) 打开工程：source 为本地 JSON 路径或工程标识。"""
        return stub("platform", locals())

    @tool("platform", mutating)
    def studio_project_save(fmt: str = "json") -> ToolReply:
        """(planned) 保存工程（json/snapshot）。"""
        return stub("platform", locals())

    @tool("platform", mutating)
    def studio_project_snapshot(label: str = "") -> ToolReply:
        """(planned) 为当前工程创建命名快照（版本历史）。"""
        return stub("platform", locals())

    @tool("platform", mutating)
    def studio_project_update_meta(mod_id: str = "", name: str = "", version: str = "") -> ToolReply:
        """(planned) 更新模组元数据。"""
        return stub("platform", locals())

    # ------------------------------------------------------------------
    # Items
    # ------------------------------------------------------------------
    @tool("items", read_only)
    def studio_item_list(query: str = "", kind: str = "", tag: str = "", tab: str = "") -> ToolReply:
        """(planned) 列出受管物品，支持 query/kind/tag/创造栏过滤。"""
        return stub("items", locals())

    @tool("items", read_only)
    def studio_item_get(ref: str) -> ToolReply:
        """(planned) 按 uid 或注册名 id 读取单个物品。"""
        return stub("items", locals())

    @tool("items", mutating)
    def studio_item_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 依据归一化 spec 创建物品（id/name/kind/属性/贴图/配方）。"""
        return stub("items", locals())

    @tool("items", mutating)
    def studio_item_update(ref: str, patch: dict[str, Any]) -> ToolReply:
        """(planned) 局部更新物品字段；uid 不变。"""
        return stub("items", locals())

    @tool("items", destructive)
    def studio_item_delete(ref: str) -> ToolReply:
        """(planned) 删除物品并级联清理其独占资源与语言键。"""
        return stub("items", locals())

    @tool("items", mutating)
    def studio_item_clone(ref: str, new_id: str, new_name: str = "") -> ToolReply:
        """(planned) 复制物品生成新 uid，可指定新 id/名称。"""
        return stub("items", locals())

    @tool("items", mutating)
    def studio_item_bulk_generate(
        prefix: str,
        materials: list[str],
        kinds: list[str],
        options: dict[str, Any] | None = None,
    ) -> ToolReply:
        """(planned) 矩阵批量生成（前缀×材质×类型），一次创建多个物品记录。"""
        return stub("items", locals())

    @tool("items", read_only)
    def studio_item_mount_plan(ref: str) -> ToolReply:
        """(planned) 返回单个物品的挂载计划：注册代码片段 + 资源文件路径清单。"""
        return stub("items", locals())

    # ------------------------------------------------------------------
    # Blocks
    # ------------------------------------------------------------------
    @tool("blocks", read_only)
    def studio_block_list(query: str = "") -> ToolReply:
        """(planned) 列出方块。"""
        return stub("blocks", locals())

    @tool("blocks", mutating)
    def studio_block_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建方块（属性/BlockState/模型/贴图）。"""
        return stub("blocks", locals())

    @tool("blocks", mutating)
    def studio_block_update(ref: str, patch: dict[str, Any]) -> ToolReply:
        """(planned) 更新方块字段。"""
        return stub("blocks", locals())

    @tool("blocks", destructive)
    def studio_block_delete(ref: str) -> ToolReply:
        """(planned) 删除方块并清理资源。"""
        return stub("blocks", locals())

    # ------------------------------------------------------------------
    # Entities
    # ------------------------------------------------------------------
    @tool("entities", read_only)
    def studio_entity_list(query: str = "") -> ToolReply:
        """(planned) 列出生物/实体。"""
        return stub("entities", locals())

    @tool("entities", mutating)
    def studio_entity_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建生物（Rig/动画/属性/生成规则/掉落）。"""
        return stub("entities", locals())

    @tool("entities", mutating)
    def studio_entity_update(ref: str, patch: dict[str, Any]) -> ToolReply:
        """(planned) 更新生物字段。"""
        return stub("entities", locals())

    @tool("entities", destructive)
    def studio_entity_delete(ref: str) -> ToolReply:
        """(planned) 删除生物并清理资源。"""
        return stub("entities", locals())

    # ------------------------------------------------------------------
    # Recipes
    # ------------------------------------------------------------------
    @tool("recipes", mutating)
    def studio_recipe_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建配方（shaped/shapeless/smelting/smithing/custom）。"""
        return stub("recipes", locals())

    @tool("recipes", read_only)
    def studio_recipe_list(item_ref: str = "") -> ToolReply:
        """(planned) 列出配方，可按产出物品过滤。"""
        return stub("recipes", locals())

    @tool("recipes", destructive)
    def studio_recipe_delete(ref: str) -> ToolReply:
        """(planned) 删除配方。"""
        return stub("recipes", locals())

    # ------------------------------------------------------------------
    # Quests / advancement
    # ------------------------------------------------------------------
    @tool("quests", mutating)
    def studio_advancement_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建进度(Advancement)：display/criteria/requirements/rewards。"""
        return stub("quests", locals())

    @tool("quests", mutating)
    def studio_quest_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建任务书任务节点（章节/条件/奖励）。"""
        return stub("quests", locals())

    # ------------------------------------------------------------------
    # Worldgen
    # ------------------------------------------------------------------
    @tool("worldgen", mutating)
    def studio_worldgen_create(kind: str, spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建世界生成内容；kind ∈ dimension|biome|structure|feature。"""
        return stub("worldgen", locals())

    # ------------------------------------------------------------------
    # GUI / containers
    # ------------------------------------------------------------------
    @tool("gui", mutating)
    def studio_menu_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建容器/Menu（槽位定义与物品同步）。"""
        return stub("gui", locals())

    @tool("gui", mutating)
    def studio_gui_layout_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建 GUI 屏幕布局（控件/纹理对齐）。"""
        return stub("gui", locals())

    # ------------------------------------------------------------------
    # Audio / visual / textures
    # ------------------------------------------------------------------
    @tool("audio", mutating)
    def studio_sound_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 注册音效事件到 sounds.json（event/file/volume/pitch）。"""
        return stub("audio", locals())

    @tool("audio", mutating)
    def studio_particle_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建粒子定义（JSON + 贴图数组）。"""
        return stub("audio", locals())

    @tool("audio", mutating)
    def studio_texture_set(ref: str, png_base64: str) -> ToolReply:
        """(planned) 设置物品/方块/生物贴图（base64 PNG）。"""
        return stub("audio", locals())

    # ------------------------------------------------------------------
    # Text / localization
    # ------------------------------------------------------------------
    @tool("text", mutating)
    def studio_lang_set(locale: str, key: str, value: str) -> ToolReply:
        """(planned) 写入语言键值（如 item.<modid>.<id>）。"""
        return stub("text", locals())

    @tool("text", read_only)
    def studio_lang_check(locale: str = "") -> ToolReply:
        """(planned) 检测缺失/错误翻译键。"""
        return stub("text", locals())

    # ------------------------------------------------------------------
    # Data / tags / loot / config
    # ------------------------------------------------------------------
    @tool("data", mutating)
    def studio_tag_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建/扩展标签(blocks/items/entities/fluids)。"""
        return stub("data", locals())

    @tool("data", mutating)
    def studio_loot_table_create(spec: dict[str, Any]) -> ToolReply:
        """(planned) 创建战利品表（pools/rolls/entries/functions）。"""
        return stub("data", locals())

    @tool("data", read_only)
    def studio_config_template(loader: str = "fabric") -> ToolReply:
        """(planned) 生成配置模板（Forge .toml / Fabric json+yaml）。"""
        return stub("data", locals())

    # ------------------------------------------------------------------
    # Validation / analysis
    # ------------------------------------------------------------------
    @tool("validate", read_only)
    def studio_validate(scope: str = "all") -> ToolReply:
        """(planned) 校验资产完整性/命名/引用；scope ∈ all|items|blocks|entities|recipes|quests。"""
        return stub("validate", locals())

    @tool("validate", read_only)
    def studio_dependency_graph(scope: str = "all") -> ToolReply:
        """(planned) 返回跨模块引用依赖图（edge/悬空引用）。"""
        return stub("validate", locals())

    @tool("validate", read_only)
    def studio_asset_manifest() -> ToolReply:
        """(planned) 汇总所有资产将产出的文件清单（挂载总计划）。"""
        return stub("validate", locals())

    # ------------------------------------------------------------------
    # Export / build
    # ------------------------------------------------------------------
    @tool("export", mutating)
    def studio_export(loader: str = "", target_dir: str = "", dry_run: bool = True) -> ToolReply:
        """(planned) 导出 Gradle 工程/JAR；dry_run 只返回计划不落盘。"""
        return stub("export", locals())

    @tool("export", read_only)
    def studio_export_diff(target_dir: str) -> ToolReply:
        """(planned) 对比目标目录与当前工程，列出将变更/新增/删除的文件。"""
        return stub("export", locals())

    # ------------------------------------------------------------------
    # Resource library
    # ------------------------------------------------------------------
    @tool("resource", mutating)
    def studio_resource_import(path: str) -> ToolReply:
        """(planned) 导入 JAR/ZIP 静态资源。"""
        return stub("resource", locals())

    @tool("resource", mutating)
    def studio_resource_bind(resource_ref: str, target_ref: str) -> ToolReply:
        """(planned) 将资源绑定到目标资产（贴图/模型等）。"""
        return stub("resource", locals())

    @tool("resource", read_only)
    def studio_resource_analyze(resource_ref: str) -> ToolReply:
        """(planned) 分析资源来源/许可证/命名冲突。"""
        return stub("resource", locals())

    # ------------------------------------------------------------------
    # Telemetry / call detection (implemented)
    # ------------------------------------------------------------------
    @tool("telemetry", read_only)
    def studio_telemetry_summary() -> ToolReply:
        """(implemented) 返回调用统计：次数/分类/错误率/耗时。"""
        return respond("telemetry", locals(), telemetry.summary)

    @tool("telemetry", read_only)
    def studio_telemetry_recent(limit: int = 20) -> ToolReply:
        """(implemented) 返回最近若干次工具调用记录。"""
        return respond("telemetry", locals(), lambda: telemetry.recent(limit))

    @tool("telemetry", read_only)
    def studio_telemetry_analyze() -> ToolReply:
        """(implemented) 分析调用逻辑：重复调用/热点/序列/未用工具并给出优化建议。"""
        return respond(
            "telemetry",
            locals(),
            lambda: telemetry.analyze([entry["name"] for entry in catalog]),
        )

    @tool("telemetry", mutating)
    def studio_telemetry_export(path: str) -> ToolReply:
        """(implemented) 导出原始调用日志为 JSON。"""
        return respond("telemetry", locals(), lambda: telemetry.export(Path(path)))

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--telemetry-dir",
        type=Path,
        default=None,
        help="Override telemetry directory (default: tools/telemetry or MMS_STUDIO_TELEMETRY_DIR)",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print recorded call summary and analysis as JSON, then exit (no server).",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Print recorded call summary as JSON, then exit (no server).",
    )
    args = parser.parse_args(argv)

    telemetry_path = (args.telemetry_dir / "calls.jsonl") if args.telemetry_dir else None

    if args.report or args.summary:
        telemetry = Telemetry(telemetry_path)
        if args.summary and not args.report:
            payload: dict[str, Any] = telemetry.summary()
        else:
            payload = {"summary": telemetry.summary(), "analysis": telemetry.analyze()}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    build_server(telemetry_path).run(transport="stdio")


if __name__ == "__main__":
    main()
