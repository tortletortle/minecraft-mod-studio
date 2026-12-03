from __future__ import annotations

import argparse
import time
from functools import wraps
from pathlib import Path
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from . import REPO_ROOT
from .workspace import ProjectWorkspace


SERVER_INSTRUCTIONS = (
    "Minecraft Mod Studio MCP operates the maintained V0.1 creature-project pipeline only. "
    "Call studio_capabilities first. Project paths are restricted to the configured workspace. "
    "Project edits require preview then apply with confirm=true; file generation, model import, "
    "snapshots and Gradle builds also require confirm=true. Gradle executes the generated build "
    "script, so build only after explicit user authorization. Never claim a change succeeded "
    "unless the tool result confirms it. Legacy V2.5 HTML is read-only reference material."
)


def build_server(workspace: ProjectWorkspace) -> MCPServer:
    server = MCPServer("Minecraft Mod Studio", instructions=SERVER_INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
    mutating = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    build_action = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

    def register(category: str, annotations: ToolAnnotations):
        def decorate(function):
            @wraps(function)
            def tracked(*args, **kwargs):
                started = time.perf_counter()
                status = "ok"
                error_type = None
                try:
                    result = function(*args, **kwargs)
                    if isinstance(result, dict):
                        status = str(result.get("status", "ok"))
                    return result
                except Exception as exc:
                    status = "error"
                    error_type = type(exc).__name__
                    raise ToolError("{}: {}".format(function.__name__, exc)) from exc
                finally:
                    workspace.telemetry.record(
                        function.__name__,
                        category,
                        status,
                        (time.perf_counter() - started) * 1000.0,
                        kwargs if kwargs else {"positional_count": len(args)},
                        error_type,
                    )
            return server.tool(annotations=annotations)(tracked)
        return decorate

    @register("platform", read_only)
    def studio_capabilities() -> dict[str, Any]:
        """List implemented Studio MCP capabilities and explicitly unsupported asset domains."""
        return {
            "productLine": "Minecraft Mod Studio V0.1",
            "supported": {
                "project": ["list", "create", "open", "close", "inspect", "validate", "snapshot"],
                "creature": ["list", "get", "approval_gated_patch"],
                "items": ["list/get derived spawn egg only; no standalone item collection"],
                "blockbench": ["inspect", "safe import and bind", "roundtrip verification"],
                "pipeline": ["in_memory_compile", "generate_fabric_project", "generated_file_diff", "verified_gradle_build"],
                "analysis": ["declared_dependency_graph", "generated_asset_manifest", "safe_archive_inspection", "telemetry"],
            },
            "unsupported": {
                "standalone_items": "Not represented by the V0.1 project schema.",
                "blocks": "No V0.1 block model or generator.",
                "multiple_entities": "V0.1 supports one creature per project.",
                "recipes": "No V0.1 recipe model or generator.",
                "quests_advancements": "No V0.1 quest/advancement model or generator.",
                "worldgen": "No V0.1 world-generation model or generator.",
                "gui_menus": "No V0.1 GUI/menu model or generator.",
                "sound_particles": "No V0.1 audio/particle asset pipeline.",
                "language_tags_loot_config": "These are not independently editable V0.1 project assets.",
                "runtime_animation_compilation": "Blockbench animation source is preserved; runtime animation compilation is not included.",
            },
            "legacyPolicy": "V2.5 HTML is read-only reference material and is not used as a live backend.",
            "safety": {
                "workspacePathBoundary": str(workspace.root),
                "writesRequireConfirmation": True,
                "projectEditsRequirePreview": True,
                "rawArgumentsStoredInTelemetry": False,
                "arbitraryShellOrJavaExecution": False,
            },
        }

    @register("platform", read_only)
    def studio_workspace_list_projects(
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
    ) -> dict[str, Any]:
        """List V0.1 creature projects found inside the configured workspace."""
        return workspace.list_projects(limit)

    @register("platform", build_action)
    def studio_project_create(
        mod_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")],
        name: Annotated[str, Field(min_length=1, max_length=80)],
        creature_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,47}$")],
        display_name: Annotated[str, Field(min_length=1, max_length=80)],
        category: str = "MONSTER",
        project_dir: str = "",
        max_health: Annotated[float, Field(gt=0, le=2048)] = 28,
        attack_damage: Annotated[float, Field(ge=0, le=2048)] = 4,
        movement_speed: Annotated[float, Field(gt=0, le=10)] = 0.25,
        width: Annotated[float, Field(gt=0, le=16)] = 0.9,
        height: Annotated[float, Field(gt=0, le=16)] = 1.5,
        interaction_message: Annotated[str, Field(min_length=1, max_length=240)] = "Hello from my mod.",
        render_backend: str = "vanilla",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Create a starter V0.1 creature project from the repository's verified Blockbench fixture; requires confirm=true."""
        if confirm is not True:
            return {
                "status": "approval_required",
                "plannedPath": project_dir or "projects/" + mod_id,
                "message": "Set confirm=true to create the project and copy the starter Blockbench model.",
            }
        return workspace.create_project(
            project_dir=project_dir,
            mod_id=mod_id,
            name=name,
            creature_id=creature_id,
            display_name=display_name,
            category=category,
            max_health=max_health,
            attack_damage=attack_damage,
            movement_speed=movement_speed,
            width=width,
            height=height,
            interaction_message=interaction_message,
            render_backend=render_backend,
        )

    @register("platform", mutating)
    def studio_project_open(project_path: str) -> dict[str, Any]:
        """Open and validate a V0.1 creature project JSON inside the configured workspace."""
        return workspace.open_project(project_path)

    @register("platform", mutating)
    def studio_project_close() -> dict[str, Any]:
        """Close the active project in this MCP server process."""
        return workspace.close_project()

    @register("platform", read_only)
    def studio_project_info() -> dict[str, Any]:
        """Read the active project's metadata, source hashes and Blockbench summary."""
        return workspace.project_info()

    @register("validate", read_only)
    def studio_project_validate() -> dict[str, Any]:
        """Validate the active V0.1 project schema, Blockbench model and declared paths."""
        return workspace.validate_active()

    @register("entities", read_only)
    def studio_entity_list() -> dict[str, Any]:
        """List the creature represented by the active V0.1 project (one creature per project)."""
        return workspace.entity_list()

    @register("entities", read_only)
    def studio_entity_get(entity_id: str = "") -> dict[str, Any]:
        """Read the active project's creature by its exact registry ID."""
        return workspace.entity_get(entity_id)

    @register("items", read_only)
    def studio_item_list() -> dict[str, Any]:
        """List the spawn egg derived from the active creature; standalone items are not supported."""
        return workspace.item_list()

    @register("items", read_only)
    def studio_item_get(item_id: str) -> dict[str, Any]:
        """Read the generated creature spawn egg by its exact derived ID."""
        return workspace.item_get(item_id)

    @register("platform", mutating)
    def studio_project_patch_preview(
        operations: list[dict[str, Any]],
        reason: Annotated[str, Field(min_length=1, max_length=500)],
        patch_id: str = "",
    ) -> dict[str, Any]:
        """Preview a schema-checked JSON Pointer patch; no file is changed until apply is explicitly approved."""
        return workspace.preview_patch(operations, reason, patch_id)

    @register("platform", build_action)
    def studio_project_patch_apply(
        preview_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Apply the exact stored project patch preview, after explicit confirmation and a file-hash concurrency check."""
        return workspace.apply_patch(preview_id, confirm)

    @register("platform", build_action)
    def studio_project_snapshot(confirm: StrictBool = False) -> dict[str, Any]:
        """Create a local snapshot of the project JSON and referenced model; requires confirm=true."""
        if confirm is not True:
            return {"status": "approval_required", "message": "Set confirm=true to create a snapshot."}
        return workspace.snapshot()

    @register("blocks", read_only)
    def studio_model_inspect() -> dict[str, Any]:
        """Inspect the active Blockbench model's bone hierarchy, cubes, UV and texture metadata."""
        return workspace.inspect_model()

    @register("resource", build_action)
    def studio_resource_import(
        source_path: str,
        destination_relative_path: str = "models/creature.bbmodel",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Import a supported .bbmodel into the active project and bind it to the creature; requires confirm=true."""
        if confirm is not True:
            return {
                "status": "approval_required",
                "message": "Set confirm=true to copy the validated model and update creature.model.file.",
            }
        return workspace.resource_import(source_path, destination_relative_path)

    @register("resource", read_only)
    def studio_resource_analyze(resource_path: str) -> dict[str, Any]:
        """Analyze a supported .bbmodel or safely inspect a ZIP/JAR without extracting it."""
        return workspace.resource_analyze(resource_path)

    @register("blocks", build_action)
    def studio_model_roundtrip(
        output_path: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Export and re-import the active Blockbench model, verifying geometry, hierarchy, UV and texture; requires confirm=true."""
        if confirm is not True:
            return {"status": "approval_required", "plannedOutput": output_path}
        return workspace.model_roundtrip(output_path)

    @register("export", read_only)
    def studio_project_compile() -> dict[str, Any]:
        """Compile the active project in memory and return a deterministic file manifest without writing files."""
        return workspace.compile_project()

    @register("export", build_action)
    def studio_project_generate(
        output_path: str = "",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Generate the Fabric Gradle project inside the workspace; requires confirm=true and an empty output directory."""
        if confirm is not True:
            return {"status": "approval_required", "plannedOutput": output_path or "build/<modid>"}
        return workspace.generate_project(output_path)

    @register("export", read_only)
    def studio_project_export_diff(output_path: str) -> dict[str, Any]:
        """Compare a generated project directory with the current deterministic compiler output."""
        return workspace.export_diff(output_path)

    @register("export", build_action)
    def studio_gradle_build(
        output_path: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Run the fixed Gradle build task only when generated source files still match the compiler output; requires confirm=true."""
        if confirm is not True:
            return {"status": "approval_required", "message": "Gradle executes build logic; set confirm=true only after reviewing the target directory."}
        return workspace.gradle_build(output_path)

    @register("validate", read_only)
    def studio_dependency_graph() -> dict[str, Any]:
        """Return the declared project-to-creature-to-model dependency graph, not inferred dependencies."""
        return workspace.dependency_graph()

    @register("data", read_only)
    def studio_config_template() -> dict[str, Any]:
        """Read the active project's supported Fabric/Minecraft toolchain configuration."""
        return workspace.config_template()

    @register("validate", read_only)
    def studio_asset_manifest() -> dict[str, Any]:
        """Compile in memory and list every generated file with byte size and SHA-256."""
        return workspace.asset_manifest()

    @register("telemetry", read_only)
    def studio_telemetry_summary() -> dict[str, Any]:
        """Summarize local MCP tool calls without exposing raw argument values."""
        return workspace.telemetry.summary()

    @register("telemetry", read_only)
    def studio_telemetry_recent(
        limit: Annotated[int, Field(ge=0, le=100)] = 20,
    ) -> dict[str, Any]:
        """Return recent local tool-call metadata; argument values are never logged."""
        return workspace.telemetry.recent(limit)

    @register("telemetry", read_only)
    def studio_telemetry_analyze() -> dict[str, Any]:
        """Analyze repeated calls, hot tools, errors and unused registered tools."""
        names = (
            "studio_capabilities",
            "studio_workspace_list_projects",
            "studio_project_create",
            "studio_project_open",
            "studio_project_info",
            "studio_project_validate",
            "studio_project_patch_preview",
            "studio_project_patch_apply",
            "studio_model_inspect",
            "studio_project_compile",
            "studio_project_generate",
            "studio_gradle_build",
        )
        return workspace.telemetry.analyze(names)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Minecraft Mod Studio V0.1 MCP server")
    parser.add_argument("--workspace-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--default-project", default="")
    parser.add_argument("--telemetry-dir", default="")
    args = parser.parse_args(argv)

    workspace = ProjectWorkspace(args.workspace_root, args.telemetry_dir or None)
    if args.default_project:
        workspace.open_project(args.default_project)
    build_server(workspace).run(transport="stdio")


if __name__ == "__main__":
    main()
