from __future__ import annotations

import asyncio
import gzip
import io
import struct
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio-mcp"))

from studio_mcp.domain_assets import DomainAssetStore
from studio_mcp.plugins import PluginRegistry
from studio_mcp.project_ir import DOMAIN_KINDS, ProjectIRStore
from studio_mcp.project_types import MultiProjectManager
from studio_mcp.server import build_server
from studio_mcp.structure_studio import StructureStudio
from studio_mcp.workspace import ProjectWorkspace


class ExtendedFeatureFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = ProjectWorkspace(self.root)
        fixture = ROOT / "v0.1" / "examples" / "void_scout" / "void_scout.bbmodel"
        shutil.copyfile(fixture, self.root / "incoming.bbmodel")
        self.workspace.create_project(
            project_dir="projects/testmod",
            mod_id="testmod",
            name="Test Mod",
            creature_id="test_creature",
            display_name="Test Creature",
            category="MONSTER",
            max_health=28,
            attack_damage=4,
            movement_speed=0.25,
            width=0.9,
            height=1.5,
            interaction_message="Test interaction.",
            render_backend="vanilla",
        )
        self.assets = DomainAssetStore(self.workspace)

    def tearDown(self) -> None:
        self.temp.cleanup()


class DomainAssetTests(ExtendedFeatureFixture):
    def test_asset_revision_and_explicit_relation_migration(self) -> None:
        first = self.assets.create_asset("items", "iron_key", "Iron Key", {"rarity": "common"})
        second = self.assets.create_asset("items", "brass_key", "Brass Key", {"rarity": "rare"})
        self.assertEqual("created", first["status"])
        self.assertEqual("created", second["status"])
        relation = self.assets.add_relation("item_effect_link", "iron_key", "brass_key", confirm=True)
        self.assertEqual("created", relation["status"])

        preview = self.assets.migration_preview("iron_key", "brass_key")
        self.assertEqual("ready", preview["status"])
        self.assertEqual(1, preview["affectedRelationCount"])
        blocked = self.assets.migration_apply("iron_key", "brass_key", confirm=False)
        self.assertEqual("approval_required", blocked["status"])

        applied = self.assets.migration_apply("iron_key", "brass_key", confirm=True)
        self.assertEqual("migrated", applied["status"])
        self.assertEqual([], self.assets.list_relations("iron_key")["relations"])

        manifest_path = self.root / "projects" / "testmod" / "studio.project.json"
        self.assertTrue(manifest_path.is_file())
        self.assertFalse((manifest_path.parent / "project.assets.json").exists())
        manifest = ProjectIRStore.load_manifest(manifest_path, self.root)
        ir = ProjectIRStore.to_ir(manifest)
        self.assertEqual("testmod", ir.project_id)
        self.assertEqual("ModProject", ir.project_type.value)
        self.assertEqual(2, len(ir.object_registry.objects))
        self.assertEqual(1, len(ir.object_registry.relations))
        self.assertEqual("brass_key", ir.object_registry.relations[0].source_object_id)
        self.assertEqual("brass_key", ir.object_registry.relations[0].target_object_id)

    def test_snapshot_and_reopen_all_domain_kinds(self) -> None:
        for kind in DOMAIN_KINDS:
            self.assets.create_asset(kind, kind, kind, {"marker": kind})
        self.assets.add_relation("depends_on", "recipes", "items", confirm=True)
        snapshot = self.workspace.snapshot()
        self.workspace.close_project()
        reopened = ProjectWorkspace(self.root)
        reopened.open_project(snapshot["project"])
        assets = DomainAssetStore(reopened)
        self.assertEqual("items", reopened.item_get("items")["item"]["id"])
        self.assertEqual(42, len(DOMAIN_KINDS))
        rows = assets.list_assets()["assets"]
        self.assertEqual({kind: {"marker": kind} for kind in DOMAIN_KINDS},
                         {row["kind"]: row["properties"] for row in rows})
        self.assertEqual("items", assets.list_relations("recipes")["relations"][0]["to"])

    def test_template_instantiation_is_confirmation_gated(self) -> None:
        catalog_path = ROOT / "studio-mcp" / "catalog" / "mod-templates-v1.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(catalog["templates"]), 1)
        template_id = catalog["templates"][0]["id"]
        preview = self.assets.instantiate_template(template_id, prefix="test", confirm=False)
        self.assertEqual("approval_required", preview["status"])
        result = self.assets.instantiate_template(template_id, prefix="test", confirm=True)
        self.assertEqual("instantiated", result["status"])
        self.assertTrue(result["createdAssets"])
        self.assertEqual("not_claimed", result["runtimeGeneration"])


    def test_legacy_sidecar_is_migrated_to_canonical_project_ir(self) -> None:
        legacy = self.assets._empty()
        legacy.pop("name")
        legacy.pop("description")
        legacy.pop("target")
        legacy["sourceProject"] = "projects/testmod/creature.json"
        legacy["revision"] = 4
        legacy_path = self.root / "projects" / "testmod" / "project.assets.json"
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")

        loaded = self.assets._load()
        self.assertEqual("mod", loaded["projectType"])
        self.assertEqual(5, loaded["revision"])
        self.assertTrue((legacy_path.parent / "studio.project.json").is_file())
        self.assertFalse(legacy_path.exists())
        migration_snapshot = legacy_path.parent / "snapshots" / "project.assets.v1.migrated.json"
        self.assertTrue(migration_snapshot.is_file())
        self.assertEqual("testmod", ProjectIRStore.to_ir(loaded).project_id)



class FabricDomainGenerationTests(ExtendedFeatureFixture):
    def test_supported_domains_generate_java_and_native_datapack_resources(self) -> None:
        self.assets.create_asset("items", "copper_token", "Copper Token", {
            "maxStackSize": 16,
            "creativeTab": "ingredients",
            "texture": "minecraft:item/copper_ingot",
        })
        self.assets.create_asset("blocks", "marble_block", "Marble Block", {
            "hardness": 2.0,
            "resistance": 6.0,
            "requiresCorrectToolForDrops": True,
        })
        self.assets.create_asset("recipes", "copper_token_recipe", "Copper Token Recipe", {
            "json": {
                "type": "minecraft:crafting_shapeless",
                "ingredients": ["minecraft:copper_ingot"],
                "result": {"id": "testmod:copper_token", "count": 1},
            }
        })
        self.assets.create_asset("loot_tables", "marble_block_drops", "Marble Block Drops", {
            "path": "blocks/marble_block",
            "json": {
                "type": "minecraft:block",
                "pools": [{
                    "rolls": 1,
                    "entries": [{"type": "minecraft:item", "name": "testmod:marble_block"}],
                }],
            },
        })
        self.assets.create_asset("advancements", "obtain_copper_token", "Obtain Copper Token", {
            "json": {
                "criteria": {
                    "has_copper_token": {"trigger": "minecraft:inventory_changed"},
                },
            },
        })
        self.assets.create_asset("quests", "intro_quest", "Intro Quest", {"steps": []})

        project, compilation, manifest = self.workspace._compilation()
        paths = {item["path"] for item in manifest}
        self.assertIn("src/main/java/com/example/testmod/ModDomainContent.java", paths)
        self.assertIn("src/main/resources/assets/testmod/models/item/copper_token.json", paths)
        self.assertIn("src/main/resources/assets/testmod/blockstates/marble_block.json", paths)
        self.assertIn("src/main/resources/data/testmod/recipe/copper_token_recipe.json", paths)
        self.assertIn("src/main/resources/data/testmod/loot_table/blocks/marble_block.json", paths)
        self.assertIn("src/main/resources/data/testmod/advancement/obtain_copper_token.json", paths)

        java_source = compilation.files["src/main/java/com/example/testmod/ModDomainContent.java"]
        self.assertIn("registerItem", java_source)
        self.assertIn("registerBlock", java_source)
        main_source = compilation.files["src/main/java/com/example/testmod/ModMain.java"]
        self.assertIn("ModDomainContent.initialize();", main_source)
        language = json.loads(compilation.files["src/main/resources/assets/testmod/lang/en_us.json"])
        self.assertEqual("Copper Token", language["item.testmod.copper_token"])
        self.assertEqual("Marble Block", language["block.testmod.marble_block"])

        generation = compilation.report["domainGeneration"]
        self.assertEqual(1, generation["generatedAssets"]["items"])
        self.assertEqual(1, generation["generatedAssets"]["blocks"])
        self.assertEqual(1, generation["generatedAssets"]["recipes"])
        self.assertEqual(1, generation["generatedAssets"]["loot_tables"])
        self.assertEqual(1, generation["generatedAssets"]["advancements"])
        self.assertEqual(1, generation["unsupportedAssetCounts"]["quests"])
        build_manifest = json.loads(compilation.files["studio-build-manifest.json"])
        self.assertIn("src/main/java/com/example/testmod/ModDomainContent.java", build_manifest["files"])

        server = build_server(self.workspace)
        result = asyncio.run(server.call_tool("studio_project_generate", {"output_path": "build/domain-generated", "confirm": True}))
        self.assertFalse(getattr(result, "isError", False))
        output = self.root / "build" / "domain-generated"
        self.assertTrue((output / "src/main/java/com/example/testmod/ModDomainContent.java").is_file())
        self.assertTrue((output / "src/main/resources/data/testmod/recipe/copper_token_recipe.json").is_file())
        self.assertTrue((output / "src/main/resources/data/testmod/loot_table/blocks/marble_block.json").is_file())
        self.assertTrue((output / "src/main/resources/data/testmod/advancement/obtain_copper_token.json").is_file())
        self.assertTrue((output / "studio-build-manifest.json").is_file())

        for relative, content in compilation.files.items():
            expected = content if isinstance(content, bytes) else content.encode("utf-8")
            self.assertEqual(expected, (output / relative).read_bytes(), relative)
        recipe = json.loads((output / "src/main/resources/data/testmod/recipe/copper_token_recipe.json").read_bytes())
        self.assertEqual(["minecraft:copper_ingot"], recipe["ingredients"])
        self.assertEqual({"id": "testmod:copper_token", "count": 1}, recipe["result"])

    def test_shapeless_legacy_ingredient_blocks_generation(self) -> None:
        self.assets.create_asset("recipes", "legacy_recipe", "Legacy recipe", {
            "json": {"type": "minecraft:crafting_shapeless", "ingredients": [{"item": "minecraft:stone"}],
                     "result": {"id": "minecraft:stone"}}
        })
        with self.assertRaisesRegex(ValueError, "legacy item/tag objects"):
            self.workspace.generate_project("build/legacy")
        self.assertFalse((self.root / "build/legacy").exists())

    def test_invalid_item_properties_block_generation(self) -> None:
        self.assets.create_asset("items", "broken_token", "Broken Token", {"maxStackSize": 200})
        with self.assertRaises(ValueError):
            self.workspace._compilation()


    def test_duplicate_native_resource_paths_block_generation(self) -> None:
        definition = {
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["minecraft:stone"],
            "result": {"id": "minecraft:stone", "count": 1},
        }
        self.assets.create_asset("recipes", "first_recipe", "First Recipe", {"path": "shared/recipe", "json": definition})
        self.assets.create_asset("recipes", "second_recipe", "Second Recipe", {"path": "shared/recipe", "json": definition})
        with self.assertRaisesRegex(ValueError, "duplicate generated path"):
            self.workspace._compilation()


class PluginRegistryTests(ExtendedFeatureFixture):
    def setUp(self) -> None:
        super().setUp()
        self.plugins = PluginRegistry(self.workspace)

    @staticmethod
    def manifest(plugin_id: str, dependencies: list[dict] | None = None) -> dict:
        return {
            "pluginId": plugin_id,
            "version": "1.0.0",
            "name": plugin_id,
            "domains": ["items"],
            "capabilities": ["item.metadata"],
            "permissions": ["asset.read"],
            "dependencies": dependencies or [],
        }

    def test_plugin_install_is_disabled_until_explicit_permission_grant(self) -> None:
        manifest = self.manifest("example.items")
        preview = self.plugins.install(manifest, confirm=False)
        self.assertEqual("approval_required", preview["status"])
        installed = self.plugins.install(manifest, confirm=True)
        self.assertEqual("installed_disabled", installed["status"])

        denied = self.plugins.set_enabled("example.items", True, ["runtime.control"], confirm=True)
        self.assertEqual("denied", denied["status"])
        enabled = self.plugins.set_enabled("example.items", True, ["asset.read"], confirm=True)
        self.assertEqual("enabled", enabled["status"])
        self.assertEqual(["asset.read"], enabled["plugin"]["grantedPermissions"])

        disabled = self.plugins.set_enabled("example.items", False, [], confirm=True)
        self.assertEqual("disabled", disabled["status"])
        self.assertEqual([], disabled["plugin"]["grantedPermissions"])

    def test_plugin_rejects_executable_manifest_fields(self) -> None:
        manifest = self.manifest("example.exec")
        manifest["script"] = "print('unsafe')"
        with self.assertRaises(ValueError):
            self.plugins.validate_manifest(manifest)
        manifest.pop("script")
        manifest["unrecognizedField"] = "silently ignored fields are not allowed"
        with self.assertRaises(ValueError):
            self.plugins.validate_manifest(manifest)

    def test_enabled_dependency_cannot_be_disabled_while_dependent_is_enabled(self) -> None:
        self.plugins.install(self.manifest("example.core"), confirm=True)
        self.plugins.set_enabled("example.core", True, ["asset.read"], confirm=True)
        dependent = self.manifest("example.dependent", [{"pluginId": "example.core", "version": "1.0.0"}])
        self.plugins.install(dependent, confirm=True)
        self.plugins.set_enabled("example.dependent", True, ["asset.read"], confirm=True)

        blocked = self.plugins.set_enabled("example.core", False, [], confirm=True)
        self.assertEqual("blocked", blocked["status"])
        self.assertEqual(["example.dependent"], blocked["dependents"])


class StructureStudioTests(ExtendedFeatureFixture):
    def setUp(self) -> None:
        super().setUp()
        self.structures = StructureStudio(self.assets)
        created = self.structures.create(
            "test_dungeon",
            "Test Dungeon",
            {"x": 16, "y": 8, "z": 16},
            ["minecraft:stone", "minecraft:oak_door"],
            confirm=True,
        )
        self.assertEqual("created", created["status"])

    def test_voxel_edit_and_revision_guard(self) -> None:
        placed = self.structures.place_block(
            "test_dungeon", 1, {"x": 1, "y": 0, "z": 1},
            "minecraft:stone", confirm=True,
        )
        self.assertEqual("updated", placed["status"])
        stale = self.structures.place_block(
            "test_dungeon", 1, {"x": 2, "y": 0, "z": 1},
            "minecraft:stone", confirm=True,
        )
        self.assertEqual("conflict", stale["status"])
        self.assertEqual("valid", self.structures.validate("test_dungeon")["status"])

    def test_invalid_room_is_rejected_without_persisting(self) -> None:
        before = self.structures.inspect("test_dungeon")["structure"]["revision"]
        with self.assertRaises(ValueError):
            self.structures.add_room(
                "test_dungeon", before, "room_a", "Room A",
                {"min": {"x": 5, "y": 0, "z": 0}, "max": {"x": 2, "y": 3, "z": 3}},
                confirm=True,
            )
        after = self.structures.inspect("test_dungeon")["structure"]["revision"]
        self.assertEqual(before, after)


    def test_native_structure_export_writes_nbt_and_datapack(self) -> None:
        placed = self.structures.place_block(
            "test_dungeon", 1, {"x": 1, "y": 0, "z": 1},
            "minecraft:oak_door",
            {"facing": "north", "half": "lower", "hinge": "left", "open": False, "powered": False},
            confirm=True,
        )
        self.assertEqual("updated", placed["status"])
        preview = self.structures.export_datapack("test_dungeon", confirm=False)
        self.assertEqual("approval_required", preview["status"])

        exported = self.structures.export_datapack("test_dungeon", confirm=True)
        self.assertEqual("exported", exported["status"])
        self.assertEqual(4903, exported["dataVersion"])
        nbt_path = self.root / exported["structureFile"]
        archive_path = self.root / exported["outputPath"]
        self.assertTrue(nbt_path.is_file())
        self.assertTrue(archive_path.is_file())
        self.assertEqual("data/testmod/structure/test_dungeon.nbt", exported["datapackEntry"])
        raw_nbt = gzip.decompress(nbt_path.read_bytes())
        self.assertTrue(raw_nbt.startswith(b"\x0a\x00\x00"))
        # Independently decode the subset of Java NBT used by this ASCII fixture.
        stream = io.BytesIO(raw_nbt)

        def read_string():
            length, = struct.unpack(">H", stream.read(2))
            return stream.read(length).decode("ascii")

        def payload(tag):
            if tag == 3:
                return struct.unpack(">i", stream.read(4))[0]
            if tag == 8:
                return read_string()
            if tag == 9:
                element, count = struct.unpack(">Bi", stream.read(5))
                return [payload(element) for _ in range(count)]
            if tag == 10:
                compound = {}
                while (child := stream.read(1)[0]) != 0:
                    name = read_string()
                    compound[name] = payload(child)
                return compound
            self.fail(f"unexpected NBT tag {tag}")

        self.assertEqual(10, stream.read(1)[0])
        self.assertEqual("", read_string())
        root = payload(10)
        self.assertEqual(b"", stream.read())
        self.assertEqual(4903, root["DataVersion"])
        self.assertEqual([16, 8, 16], root["size"])
        self.assertEqual([], root["entities"])
        block, = root["blocks"]
        self.assertEqual([1, 0, 1], block["pos"])
        state = root["palette"][block["state"]]
        self.assertEqual("minecraft:oak_door", state["Name"])
        self.assertEqual("false", state["Properties"]["open"])
        with zipfile.ZipFile(archive_path) as archive:
            self.assertEqual(nbt_path.read_bytes(), archive.read(exported["datapackEntry"]))
            names = set(archive.namelist())
            self.assertIn("pack.mcmeta", names)
            self.assertIn(exported["datapackEntry"], names)
            metadata = json.loads(archive.read("pack.mcmeta"))
            self.assertEqual([107, 1], metadata["pack"]["min_format"])

    def test_structure_uses_java_modified_utf(self) -> None:
        # DataOutput.writeUTF encodes a NUL and a supplementary code point in eight bytes.
        self.structures.place_block("test_dungeon", 1, {"x": 0, "y": 0, "z": 0},
                                    "minecraft:stone", {"label": "\0😀"}, confirm=True)
        exported = self.structures.export_datapack("test_dungeon", confirm=True)
        raw = gzip.decompress((self.root / exported["structureFile"]).read_bytes())
        self.assertIn(bytes.fromhex("0800056c6162656c0008c080eda0bdedb880"), raw)

    def test_room_graph_and_export_plan(self) -> None:
        first = self.structures.add_room(
            "test_dungeon", 1, "entrance", "Entrance",
            {"min": {"x": 0, "y": 0, "z": 0}, "max": {"x": 3, "y": 3, "z": 3}},
            confirm=True,
        )
        self.assertEqual("updated", first["status"])
        second = self.structures.add_room(
            "test_dungeon", 2, "vault", "Vault",
            {"min": {"x": 4, "y": 0, "z": 0}, "max": {"x": 8, "y": 3, "z": 3}},
            confirm=True,
        )
        self.assertEqual("updated", second["status"])
        connected = self.structures.add_connection(
            "test_dungeon", 3, "entrance", "vault", "door", confirm=True,
        )
        self.assertEqual("updated", connected["status"])
        graph = self.structures.room_graph("test_dungeon")
        self.assertEqual(2, len(graph["rooms"]))
        self.assertEqual(1, len(graph["connections"]))
        plan = self.structures.export_plan("test_dungeon")
        self.assertEqual("ready_for_native_export", plan["status"])
        self.assertEqual(4903, plan["dataVersion"])
        self.assertEqual("available", plan["minecraftNbtExport"])
        self.assertEqual("available", plan["datapackExport"])


class MultiProjectTests(ExtendedFeatureFixture):
    def setUp(self) -> None:
        super().setUp()
        self.projects = MultiProjectManager(self.workspace)

    def create_project(self, project_type: str, project_id: str, loader: str = "vanilla", loader_version: str = "") -> dict:
        preview = self.projects.create(
            project_type, project_id, project_id.replace("_", " ").title(), "26.2",
            loader=loader, loader_version=loader_version, confirm=False,
        )
        self.assertEqual("approval_required", preview["status"])
        return self.projects.create(
            project_type, project_id, project_id.replace("_", " ").title(), "26.2",
            loader=loader, loader_version=loader_version, confirm=True,
        )

    def test_resource_pack_import_and_real_zip_export(self) -> None:
        created = self.create_project("resource_pack", "test_pack")
        self.assertEqual("resource_pack", created["projectType"])
        source = self.root / "tiny.png"
        source.write_bytes(b"\\x89PNG\\r\\n\\x1a\\n" + b"test-pixel-data")
        imported = self.projects.import_asset_file(
            "textures", "test_texture", "Test Texture", "tiny.png",
            "assets/testmod/textures/item/test.png", confirm=True,
        )
        self.assertEqual("imported", imported["status"])
        exported = self.projects.export_resource_pack(
            "Test pack", format_mode="auto", confirm=True,
        )
        self.assertEqual("exported", exported["status"])
        archive = self.root / exported["outputPath"]
        self.assertTrue(archive.is_file())
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            self.assertIn("pack.mcmeta", names)
            self.assertIn("assets/testmod/textures/item/test.png", names)

    def test_modpack_entry_validation_and_provider_export(self) -> None:
        self.create_project("modpack", "test_modpack", loader="fabric", loader_version="0.18.0")
        entry = self.projects.add_modpack_entry(
            "example_mod", "Example Mod", "modrinth",
            path="mods/example-mod.jar",
            sha1="a" * 40,
            sha512="b" * 128,
            downloads=["https://cdn.modrinth.com/data/example/versions/1/example.jar"],
            file_size=1024,
            confirm=True,
        )
        self.assertEqual("created", entry["status"])
        blocked = self.projects.export_modrinth_modpack("test-version", confirm=False)
        self.assertEqual("approval_required", blocked["status"])
        exported = self.projects.export_modrinth_modpack("test-version", confirm=True)
        self.assertEqual("exported", exported["status"])
        archive = self.root / exported["outputPath"]
        with zipfile.ZipFile(archive) as zf:
            self.assertIn("modrinth.index.json", zf.namelist())


if __name__ == "__main__":
    unittest.main()
