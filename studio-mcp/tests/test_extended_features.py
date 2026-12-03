from __future__ import annotations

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
from studio_mcp.project_ir import ProjectIRStore
from studio_mcp.project_types import MultiProjectManager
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
        self.assertEqual([], list(ir.object_registry.relations))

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
        self.assertEqual("ready_for_adapter", plan["status"])
        self.assertEqual("not_implemented", plan["minecraftNbtExport"])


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
