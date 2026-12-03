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
from .domain_assets import DomainAssetStore, DOMAIN_KINDS
from .project_ir import ProjectIRStore, RELATION_TYPES
from .ai_templates import TemplateRegistry
from .runtime_tools import register_live_debugger_tools
from .god_mode_tools import register_god_mode_tools
from .plugins import PluginRegistry
from .structure_studio import StructureStudio
from .project_types import MultiProjectManager


SERVER_INSTRUCTIONS = (
    "Minecraft Mod Studio MCP provides the V0.1 Fabric creature pipeline, independent Resource Pack/Adventure/Modpack project lifecycles, "
    "a versioned 42-domain project registry, bilingual resource and AI workflow templates, Structure Studio, and a data-only Plugin SDK. "
    "Call studio_capabilities first and distinguish editable project data from implemented generation backends. "
    "Project paths are restricted to the configured workspace. Mutations, imports, exports, snapshots and builds require explicit confirm=true. "
    "ProjectPatch edits require preview, approval, SHA/revision checks and read-back. Gradle executes generated build scripts, so build only after explicit user authorization. "
    "Live Game Debugger and AI God Mode require a compatible authenticated Fabric Companion connection and matching advertised capabilities. "
    "There is no generic command execution tool; plugin code is not loaded or executed. "
    "Never claim a change succeeded unless the tool result confirms it. Legacy V2.5 HTML is read-only reference material."
)


def build_server(workspace: ProjectWorkspace, connection_file: Path | None = None) -> MCPServer:
    server = MCPServer("Minecraft Mod Studio", instructions=SERVER_INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
    mutating = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    build_action = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)
    tool_catalog: list[str] = []
    domain_store = DomainAssetStore(workspace)
    ai_templates = TemplateRegistry()
    plugins = PluginRegistry(workspace)
    structures = StructureStudio(domain_store)
    multi_projects = MultiProjectManager(workspace)

    def register(category: str, annotations: ToolAnnotations):
        def decorate(function):
            tool_catalog.append(function.__name__)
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
        """List implemented Studio MCP capabilities and distinguish data editing from runtime backend coverage."""
        return {
            "productLine": "Minecraft Mod Studio V0.1",
            "supported": {
                "project": ["list", "create V0.1 creature project", "open", "close", "inspect", "validate", "snapshot"],
                "project_types": ["Resource Pack project lifecycle", "Adventure project lifecycle", "Modpack project lifecycle", "42 domain collections", "typed relations", "template instantiation", "snapshot", "export planning", "Resource Pack file import and ZIP export"],
                "domain_assets": ["typed CRUD for 42 object collections", "stable object IDs", "object revisions", "24 typed relations", "dependency graph", "template instantiation"],
                "project_ir": ["canonical studio.project.json", "Studio Kernel ObjectRegistry validation", "legacy project.assets.json migration", "typed project metadata and target version"],
                "creature": ["list", "get", "approval_gated_patch"],
                "blockbench": ["inspect", "safe import and bind", "roundtrip verification"],
                "pipeline": ["in_memory_compile", "generate_fabric_project", "generated_file_diff", "verified_gradle_build"],
                "analysis": ["declared_dependency_graph", "generated_asset_manifest", "safe_archive_inspection", "telemetry"],
                "ai_workflows": ["7 bilingual workflow templates", "intent routing", "typed input preparation", "capability checks"],
                "runtime_plane": ["11 typed Live Game Debugger tools", "5 read-only AI God Mode discovery/planning tools"],
            },
            "runtime_generation_gaps": {
                "standalone_items": "Basic Item registration, item model/client-item JSON and English names are generated. Custom item subclasses, components, food, tools and behavior hooks remain unsupported.",
                "blocks": "Basic Block registration, BlockItem, blockstate/model/client-item JSON and English names are generated. Custom block classes, complex states, block entities and bespoke textures remain unsupported.",
                "multiple_entities": "The V0.1 creature compiler still supports one creature per generated project.",
                "recipes": "Native recipe JSON is emitted from properties.json/definition. Validation is structural; recipe-type-specific schema validation and automatic recipe synthesis remain unsupported.",
                "loot_tables": "Native loot-table JSON is emitted from properties.json/definition with basic type/pools checks; complete loot-table schema validation is not yet implemented.",
                "advancements": "Native advancement JSON is emitted with criteria/trigger checks. Custom criteria, quest progression runtime and persistence remain unsupported.",
                "worldgen_structures": "Structure Studio exports gzip-compressed Java structure NBT into a Data Pack for exact registered Minecraft versions. Worldgen feature/biome registration and custom structure generation remain unsupported.",
                "gui_menus": "GUI layout data can be stored; ScreenHandler and Screen runtime code is not wired.",
                "sounds_particles": "Sound and particle objects can be stored; asset registration/runtime event generation is not wired.",
                "language_tags_loot_config": "English item/block language entries and loot-table JSON are generated. General tags and configuration backends remain unsupported.",
                "runtime_animation_compilation": "Blockbench animation source is preserved; runtime animation compilation is not included.",
                "live_runtime": "Typed tools are registered; they require a compatible Fabric Companion connection.json and matching advertised capabilities.",
                "god_mode": "Command search, Brigadier inspection, syntax validation and preview-only risk planning are exposed; arbitrary command execution is disabled.",
            },
            "domainModel": domain_store.catalog(),
            "projectIR": {
                "manifest": "studio.project.json",
                "schema": "studio-mcp/schemas/project-ir-v1.schema.json",
                "objectKinds": len(DOMAIN_KINDS),
                "relationTypes": len(RELATION_TYPES),
                "typedKernelRegistry": "studio_kernel.ObjectRegistry",
                "legacyMigration": "project.assets.json -> studio.project.json with a retained migration snapshot",
            },
            "templateLibrary": {"path": "studio-mcp/catalog/mod-templates-v1.json", "templateCount": 21, "categories": ["items", "blocks", "mobs", "quests", "effects", "guis", "recipes", "worldgen"]},
            "aiTemplateLibrary": {"path": "studio-mcp/catalog/ai-templates-v1.json", "templateCount": ai_templates.count, "tools": ["studio_ai_template_list", "studio_ai_template_get", "studio_ai_task_route", "studio_ai_template_capabilities", "studio_ai_task_prepare"]},
            "runtimeTools": ["mms_game_status", "mms_list_nearby_entities", "mms_inspect_entity", "mms_inspect_block", "mms_read_entity_attributes", "mms_move_player", "mms_look_player", "mms_stop_player", "mms_set_entity_attribute", "mms_reset_entity_attributes", "mms_trigger_animation"],
            "godModeTools": ["mms_search_commands", "mms_plan_command_task", "mms_inspect_command", "mms_validate_command", "mms_plan_command_batch"],
            "projectOperatorTools": ["studio_project_search", "studio_resource_search", "studio_compatibility_analyze", "studio_resource_migration_preview", "studio_resource_migration_apply"],
            "pluginTools": ["studio_plugin_list", "studio_plugin_validate", "studio_plugin_install", "studio_plugin_enable", "studio_plugin_disable", "studio_plugin_capability_preview", "studio_plugin_uninstall"],
            "structureTools": ["studio_structure_create", "studio_structure_inspect", "studio_structure_place_block", "studio_structure_remove_block", "studio_structure_add_room", "studio_structure_connect_rooms", "studio_structure_validate", "studio_structure_room_graph", "studio_structure_export_plan", "studio_structure_export_datapack"],
            "pluginSdk": {"mode": "data_only", "executesPluginCode": False, "permissionGrant": "explicit_allowlisted"},
            "structureStudio": {"mode": "voxel_and_room_graph_data", "minecraftNbtExport": "native_gzip_nbt_for_registered_data_versions", "datapackExport": "pack_mcmeta_and_data_namespace_structure_file"},
            "multiProjectTools": ["studio_project_type_catalog", "studio_multi_project_list", "studio_multi_project_create", "studio_multi_project_open", "studio_multi_project_close", "studio_multi_project_info", "studio_multi_project_validate", "studio_multi_project_snapshot", "studio_multi_project_export_plan", "studio_multi_project_asset_list", "studio_multi_project_asset_get", "studio_multi_project_asset_create", "studio_multi_project_asset_update", "studio_multi_project_asset_delete", "studio_multi_project_relation_add", "studio_multi_project_relation_list", "studio_multi_project_dependency_graph", "studio_multi_project_template_instantiate", "studio_multi_project_asset_import_file", "studio_multi_project_resource_pack_export", "studio_multi_project_adventure_datapack_export", "studio_multi_project_modpack_entry_add", "studio_multi_project_modrinth_export", "studio_multi_project_curseforge_export", "studio_multi_project_pack_format_lookup"],
            "resourcePackFileRules": {"textures": "PNG", "models": "JSON", "item_models": "JSON", "block_states": "JSON", "sounds": "OGG", "sound_definitions": "sounds.json", "particles": "JSON", "languages": "JSON", "fonts": "JSON", "shaders": "FSH/VSH/GLSL", "atlases": "JSON"},
            "resourcePackFormatMetadata": {"auto": "exact local version registry lookup", "modern": ["min_format", "max_format"], "legacy": ["pack_format"]},
            "packFormatRegistry": "studio-mcp/catalog/minecraft-pack-formats-v1.json",
            "adventureDataPack": {"rawImportedFilesZipExport": "available", "customQuestNpcDialogueRuntime": "not_implemented"},
            "modpackExport": {"modrinthMrpack": "available_if_valid_mod_entries_and_loader_metadata", "curseforgeZip": "available_if_valid_provider_ids_and_supported_loader", "overrideFiles": ["overrides", "client-overrides", "server-overrides"]},
            "registeredToolCount": len(tool_catalog),
            "runtimeConnection": "Optional --connection-file points to the local authenticated Fabric Companion descriptor. Runtime tools return runtime_unavailable without it.",
            "runtimeGenerationBoundary": "The domain asset registry supports typed project data, relations and templates. Runtime generation remains available only where a backend explicitly implements it; the V0.1 compiler currently generates its creature pipeline.",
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

    runtime_tool_names = register_live_debugger_tools(server, connection_file)
    god_mode_tool_names = register_god_mode_tools(server, connection_file)
    tool_catalog.extend(runtime_tool_names)
    tool_catalog.extend(god_mode_tool_names)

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
        return workspace.telemetry.analyze(tuple(tool_catalog))


    # Multi-domain project model and template library.
    @register("platform", read_only)
    def studio_domain_catalog() -> dict[str, Any]:
        """Describe all project domains, supported project types and backend boundaries."""
        return domain_store.catalog()

    @register("platform", read_only)
    def studio_domain_asset_summary() -> dict[str, Any]:
        """Summarize the active project's multi-domain assets and relationships."""
        return domain_store.summary()

    @register("platform", read_only)
    def studio_project_ir_inspect(
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
    ) -> dict[str, Any]:
        """Inspect the canonical Project IR and its Studio Kernel typed object registry."""
        manifest = domain_store._load()
        project_ir = ProjectIRStore.to_ir(manifest)
        objects = list(project_ir.object_registry.objects)
        return {
            "status": "ok",
            "schemaVersion": project_ir.schema_version,
            "projectId": project_ir.project_id,
            "projectType": project_ir.project_type.value,
            "revision": project_ir.revision,
            "target": dict(project_ir.target),
            "objectCount": len(objects),
            "collectionCounts": {kind: len(rows) for kind, rows in manifest["assets"].items() if rows},
            "objects": [
                {
                    "objectId": item.object_id,
                    "kind": item.kind,
                    "objectRevision": item.object_revision,
                    "localizedName": dict(item.localized_name),
                    "source": item.source.source_type.value,
                    "properties": dict(item.properties),
                }
                for item in objects[:limit]
            ],
            "relations": [
                {
                    "sourceObjectId": item.source_object_id,
                    "targetObjectId": item.target_object_id,
                    "relationType": item.relation_type.value,
                }
                for item in project_ir.object_registry.relations
            ],
            "truncated": len(objects) > limit,
        }

    @register("assets", read_only)
    def studio_domain_asset_list(
        kind: str = "",
        query: str = "",
        limit: Annotated[int, Field(ge=1, le=1000)] = 200,
    ) -> dict[str, Any]:
        """List typed assets across the project, optionally filtered by domain kind and text."""
        return domain_store.list_assets(kind, query, limit)

    @register("assets", read_only)
    def studio_domain_asset_get(object_id: str) -> dict[str, Any]:
        """Read one project asset by its stable object ID."""
        return domain_store.get_asset(object_id)

    @register("assets", build_action)
    def studio_domain_asset_create(
        kind: str,
        object_id: str,
        name: str,
        properties: dict[str, Any],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Create a typed project asset. The operation requires explicit confirmation."""
        if confirm is not True:
            return {"status": "approval_required", "planned": {"kind": kind, "id": object_id, "name": name}}
        return domain_store.create_asset(kind, object_id, name, properties)

    @register("assets", build_action)
    def studio_domain_asset_update(
        object_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        name: str = "",
        properties: dict[str, Any] | None = None,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Update an asset using optimistic revision checking. The operation requires explicit confirmation."""
        if confirm is not True:
            return {"status": "approval_required", "objectId": object_id, "expectedRevision": expected_revision}
        return domain_store.update_asset(object_id, expected_revision, name, properties)

    @register("assets", build_action)
    def studio_domain_asset_delete(
        object_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Delete an asset only when its revision matches and no project relations reference it."""
        return domain_store.delete_asset(object_id, expected_revision, confirm)

    @register("assets", read_only)
    def studio_domain_relation_list(object_id: str = "") -> dict[str, Any]:
        """List project object relations, optionally scoped to one object."""
        return domain_store.list_relations(object_id)

    @register("assets", build_action)
    def studio_domain_relation_add(
        relation_type: str,
        source_id: str,
        target_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Add an explicit typed relation between two existing project objects."""
        return domain_store.add_relation(relation_type, source_id, target_id, confirm)

    @register("assets", read_only)
    def studio_domain_dependency_graph() -> dict[str, Any]:
        """Return the complete explicit project object graph and relations."""
        return domain_store.dependency_graph()

    @register("templates", read_only)
    def studio_template_list(
        category: str = "",
        query: str = "",
        support_level: str = "",
    ) -> dict[str, Any]:
        """Search the bilingual built-in library of 21 researched mod templates."""
        import json
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "mod-templates-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        needle = query.casefold().strip()
        rows = []
        for template in catalog["templates"]:
            if category and template["category"] != category:
                continue
            if support_level and template["supportLevel"] != support_level:
                continue
            searchable = json.dumps(template, ensure_ascii=False).casefold()
            if needle and needle not in searchable:
                continue
            rows.append({
                "id": template["id"], "version": template["version"],
                "name": template["name"], "category": template["category"],
                "description": template["description"], "difficulty": template["difficulty"],
                "supportLevel": template["supportLevel"],
                "resourceCount": len(template["resources"]),
                "limitations": template["limitations"],
            })
        return {"status": "ok", "libraryId": catalog["libraryId"], "count": len(rows), "templates": rows}

    @register("templates", read_only)
    def studio_template_get(template_id: str) -> dict[str, Any]:
        """Read a complete template definition, including resource defaults and relations."""
        import json
        catalog_path = Path(__file__).resolve().parents[1] / "catalog" / "mod-templates-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        template = next((item for item in catalog["templates"] if item["id"] == template_id), None)
        return {"status": "ok", "template": template} if template else {"status": "not_found", "templateId": template_id}

    @register("templates", build_action)
    def studio_template_instantiate(
        template_id: str,
        prefix: str = "",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Instantiate all resources and internal relations from a template as one project transaction."""
        return domain_store.instantiate_template(template_id, prefix, confirm)


    # Capability-aware AI workflow templates (separate from resource templates).
    @register("ai_templates", read_only)
    def studio_ai_template_list(
        category: str = "",
        mode: str = "",
        limit: Annotated[int, Field(ge=1, le=32)] = 20,
    ) -> dict[str, Any]:
        """List the seven AI workflow templates, distinct from mod resource templates."""
        rows = ai_templates.list_templates(category or None, mode or None, limit)
        return {"status": "ok", "count": ai_templates.count, "templates": rows}

    @register("ai_templates", read_only)
    def studio_ai_template_get(template_id: str) -> dict[str, Any]:
        """Read one complete AI workflow template and its prompt/result contract."""
        return {"status": "ok", "template": ai_templates.get_template(template_id)}

    @register("ai_templates", read_only)
    def studio_ai_task_route(
        goal: Annotated[str, Field(min_length=1, max_length=500)],
        max_results: Annotated[int, Field(ge=1, le=5)] = 3,
    ) -> dict[str, Any]:
        """Route a Chinese or English user goal to likely AI workflows without executing them."""
        return ai_templates.route_task(goal, max_results)

    @register("ai_templates", read_only)
    def studio_ai_template_capabilities(template_id: str) -> dict[str, Any]:
        """Check exact required and optional capabilities; discovery grants no permission."""
        return ai_templates.resolve_capabilities(
            template_id, bridge_capabilities=None, runtime_status="unavailable"
        )

    @register("ai_templates", read_only)
    def studio_ai_task_prepare(
        goal: Annotated[str, Field(min_length=1, max_length=500)],
        template_id: str = "",
        supplied_inputs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Route, bind declared typed inputs and check capabilities in one read-only operation."""
        if template_id:
            selected = ai_templates.get_template(template_id)
            route = {"status": "explicit_template", "selected": template_id}
        else:
            route = ai_templates.route_task(goal, 3)
            selected = route.get("selected_template")
            if not selected:
                return {"status": "clarification_required", "route": route, "execution_enabled": False}
            selected = ai_templates.get_template(selected["id"])
            template_id = selected["id"]
        prepared = ai_templates.prepare_template(template_id, goal, supplied_inputs or {})
        capabilities = ai_templates.resolve_capabilities(
            template_id, bridge_capabilities=None, runtime_status="unavailable"
        )
        return {
            "status": "prepared",
            "route": route,
            "template": {"id": selected["id"], "name": selected["name"], "mode": selected["mode"]},
            "prepared": prepared,
            "capabilityCheck": capabilities,
            "execution_enabled": False,
            "permissions_granted": [],
        }


    # AI Project Operator read/plan tools and reference migration.
    @register("project_operator", read_only)
    def studio_project_search(
        query: Annotated[str, Field(min_length=1, max_length=240)],
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> dict[str, Any]:
        """Search the active project metadata and all indexed domain assets."""
        info = workspace.project_info()
        assets = domain_store.list_assets(query=query, limit=limit)
        project_text = str(info.get("project", {})).casefold()
        return {
            "status": "ok",
            "projectMatch": query.casefold() in project_text,
            "project": info,
            "assetMatches": assets["assets"],
            "assetMatchCount": assets["total"],
        }

    @register("project_operator", read_only)
    def studio_resource_search(
        query: str = "",
        kind: str = "",
        limit: Annotated[int, Field(ge=1, le=1000)] = 200,
    ) -> dict[str, Any]:
        """Search project resources and typed domain objects without reading arbitrary files."""
        return domain_store.list_assets(kind=kind, query=query, limit=limit)

    @register("project_operator", read_only)
    def studio_compatibility_analyze(
        target_minecraft_version: str = "",
        target_loader: str = "",
    ) -> dict[str, Any]:
        """Analyze declared target compatibility and report which project domains lack runtime backends."""
        return domain_store.compatibility_report(target_minecraft_version, target_loader)

    @register("project_operator", read_only)
    def studio_resource_migration_preview(
        old_object_id: str,
        new_object_id: str,
    ) -> dict[str, Any]:
        """Preview explicit relation rewrites from one project resource ID to another."""
        return domain_store.migration_preview(old_object_id, new_object_id)

    @register("project_operator", build_action)
    def studio_resource_migration_apply(
        old_object_id: str,
        new_object_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Apply a previously reviewable reference migration; requires confirm=true."""
        return domain_store.migration_apply(old_object_id, new_object_id, confirm)


    # Data-only Plugin SDK: manifest validation and explicit permission management.
    @register("plugins", read_only)
    def studio_plugin_list() -> dict[str, Any]:
        """List installed data-only plugins and their enabled/granted-permission state."""
        return plugins.list_plugins()

    @register("plugins", read_only)
    def studio_plugin_validate(manifest: dict[str, Any]) -> dict[str, Any]:
        """Validate a plugin manifest without installing or executing it."""
        return {"status": "valid", "manifest": plugins.validate_manifest(manifest), "execution": "disabled_data_only"}

    @register("plugins", build_action)
    def studio_plugin_install(
        manifest: dict[str, Any],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Install a validated data-only plugin manifest; it remains disabled until permissions are granted."""
        return plugins.install(manifest, confirm)

    @register("plugins", build_action)
    def studio_plugin_enable(
        plugin_id: str,
        permissions: list[str],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Enable a plugin only for a subset of its declared, allowlisted permissions."""
        return plugins.set_enabled(plugin_id, True, permissions, confirm)

    @register("plugins", build_action)
    def studio_plugin_disable(
        plugin_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Disable a plugin and revoke all of its granted permissions."""
        return plugins.set_enabled(plugin_id, False, [], confirm)

    @register("plugins", read_only)
    def studio_plugin_capability_preview(plugin_id: str) -> dict[str, Any]:
        """Inspect plugin capabilities, requested permissions and effective grants."""
        return plugins.capability_preview(plugin_id)

    @register("plugins", build_action)
    def studio_plugin_uninstall(
        plugin_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Uninstall a plugin only when no installed plugin depends on it."""
        return plugins.uninstall(plugin_id, confirm)


    # Structure Studio: voxel data, room graphs and export planning.
    @register("structure_studio", build_action)
    def studio_structure_create(
        structure_id: str,
        name: str,
        size: dict[str, int],
        palette: list[str],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Create a bounded voxel structure asset with a block palette."""
        return structures.create(structure_id, name, size, palette, confirm)

    @register("structure_studio", read_only)
    def studio_structure_inspect(structure_id: str) -> dict[str, Any]:
        """Inspect voxel counts, palette size, room count and structure revision."""
        return structures.inspect(structure_id)

    @register("structure_studio", build_action)
    def studio_structure_place_block(
        structure_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        position: dict[str, int],
        block_id: str,
        state: dict[str, Any] | None = None,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Place or replace one block inside the structure bounds; requires confirmation."""
        return structures.place_block(structure_id, expected_revision, position, block_id, state, confirm)

    @register("structure_studio", build_action)
    def studio_structure_remove_block(
        structure_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        position: dict[str, int],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Remove one voxel from the structure; requires confirmation."""
        return structures.remove_block(structure_id, expected_revision, position, confirm)

    @register("structure_studio", build_action)
    def studio_structure_add_room(
        structure_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        room_id: str,
        name: str,
        bounds: dict[str, Any],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Add a named room node to a dungeon or multi-room structure graph."""
        return structures.add_room(structure_id, expected_revision, room_id, name, bounds, confirm)

    @register("structure_studio", build_action)
    def studio_structure_connect_rooms(
        structure_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        from_room: str,
        to_room: str,
        connection_type: str = "door",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Connect two existing rooms with a door, corridor, portal or other typed connection."""
        return structures.add_connection(structure_id, expected_revision, from_room, to_room, connection_type, confirm)

    @register("structure_studio", read_only)
    def studio_structure_validate(structure_id: str) -> dict[str, Any]:
        """Validate voxel bounds, palette membership, unique positions and room graph references."""
        return structures.validate(structure_id)

    @register("structure_studio", read_only)
    def studio_structure_room_graph(structure_id: str) -> dict[str, Any]:
        """Read the structure's room nodes and explicit connections."""
        return structures.room_graph(structure_id)

    @register("structure_studio", read_only)
    def studio_structure_export_plan(structure_id: str) -> dict[str, Any]:
        """Preview native structure NBT/Data Pack support for the active Minecraft target."""
        return structures.export_plan(structure_id)

    @register("structure_studio", build_action)
    def studio_structure_export_datapack(
        structure_id: str,
        description: str = "Generated by Minecraft Mod Studio",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Write a gzip-compressed Java structure NBT file and a Data Pack ZIP; requires confirmation."""
        return structures.export_datapack(structure_id, description, confirm)


    # Independent Resource Pack, Adventure and Modpack project lifecycles.
    @register("project_types", read_only)
    def studio_project_type_catalog() -> dict[str, Any]:
        """List project types and their intended domain collections and export targets."""
        return multi_projects.type_catalog()

    @register("project_types", read_only)
    def studio_multi_project_list(
        limit: Annotated[int, Field(ge=1, le=1000)] = 100,
    ) -> dict[str, Any]:
        """List Resource Pack, Adventure and Modpack projects in the configured workspace."""
        return multi_projects.list_projects(limit)

    @register("project_types", build_action)
    def studio_multi_project_create(
        project_type: str,
        project_id: str,
        name: str,
        minecraft_version: str,
        loader: str = "vanilla",
        loader_version: str = "",
        description: str = "",
        project_dir: str = "",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Create a versioned Resource Pack, Adventure or Modpack project; Modpack loader versions are explicit."""
        return multi_projects.create(project_type, project_id, name, minecraft_version, loader, loader_version, description, project_dir, confirm)

    @register("project_types", read_only)
    def studio_multi_project_open(project_id_or_path: str) -> dict[str, Any]:
        """Open an existing Resource Pack, Adventure or Modpack project by ID or manifest path."""
        return multi_projects.open(project_id_or_path)

    @register("project_types", mutating)
    def studio_multi_project_close() -> dict[str, Any]:
        """Close the active multi-domain project without deleting its files."""
        return multi_projects.close()

    @register("project_types", read_only)
    def studio_multi_project_info() -> dict[str, Any]:
        """Read the active multi-domain project metadata, revision, target and asset counts."""
        return multi_projects.info()

    @register("project_types", read_only)
    def studio_multi_project_validate() -> dict[str, Any]:
        """Validate the active multi-domain project schema, asset IDs, relation types and references."""
        return multi_projects.validate()

    @register("project_types", build_action)
    def studio_multi_project_snapshot(confirm: StrictBool = False) -> dict[str, Any]:
        """Create a timestamped snapshot of the active multi-domain project; requires confirmation."""
        return multi_projects.snapshot(confirm)

    @register("project_types", read_only)
    def studio_multi_project_export_plan() -> dict[str, Any]:
        """Build a validated export plan and report missing target-format adapters."""
        return multi_projects.export_plan()

    @register("project_types", read_only)
    def studio_multi_project_asset_list(
        kind: str = "",
        query: str = "",
        limit: Annotated[int, Field(ge=1, le=1000)] = 200,
    ) -> dict[str, Any]:
        """Search domain assets in the active Resource Pack, Adventure or Modpack project."""
        return multi_projects.list_assets(kind, query, limit)

    @register("project_types", read_only)
    def studio_multi_project_asset_get(object_id: str) -> dict[str, Any]:
        """Read one domain asset from the active multi-domain project."""
        return multi_projects.get_asset(object_id)

    @register("project_types", build_action)
    def studio_multi_project_asset_create(
        kind: str,
        object_id: str,
        name: str,
        properties: dict[str, Any],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Create one versioned domain asset in the active multi-domain project."""
        return multi_projects.create_asset(kind, object_id, name, properties, confirm)

    @register("project_types", build_action)
    def studio_multi_project_asset_update(
        object_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        name: str = "",
        properties: dict[str, Any] | None = None,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Update one domain asset using optimistic revision checks and explicit confirmation."""
        return multi_projects.update_asset(object_id, expected_revision, name, properties, confirm)

    @register("project_types", build_action)
    def studio_multi_project_asset_delete(
        object_id: str,
        expected_revision: Annotated[int, Field(ge=1)],
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Delete an unreferenced domain asset using optimistic revision checks."""
        return multi_projects.delete_asset(object_id, expected_revision, confirm)

    @register("project_types", build_action)
    def studio_multi_project_relation_add(
        relation_type: str,
        source_id: str,
        target_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Add a typed relation between two existing domain assets."""
        return multi_projects.add_relation(relation_type, source_id, target_id, confirm)

    @register("project_types", read_only)
    def studio_multi_project_relation_list(object_id: str = "") -> dict[str, Any]:
        """List project relations, optionally filtered to one asset ID."""
        return multi_projects.list_relations(object_id)

    @register("project_types", read_only)
    def studio_multi_project_dependency_graph() -> dict[str, Any]:
        """Read the active project's dependency graph and detect cycles."""
        return multi_projects.dependency_graph()



    @register("project_types", build_action)
    def studio_multi_project_asset_import_file(
        asset_kind: str,
        object_id: str,
        name: str,
        source_path: str,
        destination_relative_path: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Import an allowlisted workspace file into a Resource Pack or Adventure project and track its hash."""
        return multi_projects.import_asset_file(asset_kind, object_id, name, source_path, destination_relative_path, confirm)



    @register("project_types", read_only)
    def studio_multi_project_pack_format_lookup(minecraft_version: str = "") -> dict[str, Any]:
        """Look up exact Java resource/data pack formats for a version; unknown versions are never guessed."""
        return multi_projects.pack_format_lookup(minecraft_version)

    @register("project_types", build_action)
    def studio_multi_project_resource_pack_export(
        description: Annotated[str, Field(min_length=1, max_length=256)],
        format_mode: str = "auto",
        pack_format: Annotated[int, Field(ge=1, le=10000)] | None = None,
        min_format: list[int] | None = None,
        max_format: list[int] | None = None,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Build a real Resource Pack ZIP; modern 1.21.9+/26.x uses min_format/max_format, older versions use legacy pack_format."""
        return multi_projects.export_resource_pack(description, format_mode, pack_format, min_format, max_format, confirm)



    @register("project_types", build_action)
    def studio_multi_project_adventure_datapack_export(
        description: Annotated[str, Field(min_length=1, max_length=256)],
        format_mode: str = "modern",
        pack_format: Annotated[int, Field(ge=1, le=10000)] | None = None,
        min_format: list[int] | None = None,
        max_format: list[int] | None = None,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Build an Adventure Data Pack ZIP from imported vanilla resources; custom quest runtime is not generated."""
        return multi_projects.export_adventure_datapack(description, format_mode, pack_format, min_format, max_format, confirm)



    @register("project_types", build_action)
    def studio_multi_project_modpack_entry_add(
        object_id: str,
        name: str,
        provider: str,
        path: str = "",
        sha1: str = "",
        sha512: str = "",
        downloads: list[str] | None = None,
        file_size: Annotated[int, Field(ge=0)] = 0,
        curseforge_project_id: Annotated[int, Field(ge=1)] | None = None,
        curseforge_file_id: Annotated[int, Field(ge=1)] | None = None,
        required: StrictBool = True,
        client: str = "required",
        server: str = "required",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Add a Modrinth/CurseForge mod entry with required hashes, download URLs or provider IDs."""
        return multi_projects.add_modpack_entry(
            object_id, name, provider, path, sha1, sha512, downloads, file_size,
            curseforge_project_id, curseforge_file_id, required, client, server, confirm,
        )

    @register("project_types", build_action)
    def studio_multi_project_modrinth_export(
        version_id: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Export a Modrinth .mrpack using validated hashes, allowed HTTPS URLs and override files."""
        return multi_projects.export_modrinth_modpack(version_id, confirm)

    @register("project_types", build_action)
    def studio_multi_project_curseforge_export(
        version: str,
        author: str,
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Export a CurseForge manifest ZIP using project/file IDs and tracked overrides."""
        return multi_projects.export_curseforge_modpack(version, author, confirm)

    @register("project_types", build_action)
    def studio_multi_project_template_instantiate(
        template_id: str,
        prefix: str = "",
        confirm: StrictBool = False,
    ) -> dict[str, Any]:
        """Instantiate a researched Mod Resource Template inside the active multi-domain project."""
        return multi_projects.instantiate_template(template_id, prefix, confirm)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Minecraft Mod Studio V0.1 MCP server")
    parser.add_argument("--workspace-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--default-project", default="")
    parser.add_argument("--telemetry-dir", default="")
    parser.add_argument("--connection-file", type=Path, default=None)
    args = parser.parse_args(argv)

    workspace = ProjectWorkspace(args.workspace_root, args.telemetry_dir or None)
    if args.default_project:
        workspace.open_project(args.default_project)
    build_server(workspace, args.connection_file.expanduser() if args.connection_file else None).run(transport="stdio")


if __name__ == "__main__":
    main()
