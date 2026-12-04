from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio-mcp"))

from studio_mcp.domain_assets import DomainAssetStore  # noqa: E402
from studio_mcp.server import build_server  # noqa: E402
from studio_mcp.workspace import ProjectWorkspace, Telemetry  # noqa: E402


class ProjectWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = ProjectWorkspace(self.root)
        fixture = ROOT / "v0.1" / "examples" / "void_scout" / "void_scout.bbmodel"
        shutil.copyfile(fixture, self.root / "incoming.bbmodel")
        self.project_info = self.workspace.create_project(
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
        self.project_path = self.root / "projects" / "testmod" / "creature.json"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_open_validate_and_inspect(self) -> None:
        self.assertEqual("open", self.project_info["status"])
        validation = self.workspace.validate_active()
        self.assertEqual("VALID", validation["status"])
        model = self.workspace.inspect_model()
        self.assertEqual(3, len(model["bones"]))
        self.assertGreaterEqual(model["cubes"], 1)

        self.workspace.close_project()
        opened = self.workspace.open_project("projects/testmod/creature.json")
        self.assertEqual("testmod", opened["project"]["modId"])

    def test_patch_requires_preview_confirmation_and_readback(self) -> None:
        before = json.loads(self.project_path.read_text(encoding="utf-8"))
        preview = self.workspace.preview_patch(
            [{"op": "replace", "path": "/creature/attributes/maxHealth", "value": 40}],
            reason="Increase creature health for a test.",
        )
        self.assertEqual("ready", preview["status"])
        self.assertEqual(28, before["creature"]["attributes"]["maxHealth"])
        self.assertEqual("approval_required", self.workspace.apply_patch(preview["previewId"], False)["status"])

        applied = self.workspace.apply_patch(preview["previewId"], True)
        self.assertEqual("applied", applied["status"])
        after = json.loads(self.project_path.read_text(encoding="utf-8"))
        self.assertEqual(40, after["creature"]["attributes"]["maxHealth"])
        self.assertTrue((self.root / applied["backup"]).is_file())
        self.assertEqual(40, applied["readback"][0]["actualValue"])

    def test_invalid_patch_is_blocked_by_v01_schema(self) -> None:
        preview = self.workspace.preview_patch(
            [{"op": "replace", "path": "/creature/attributes/maxHealth", "value": -5}],
            reason="This should fail schema validation.",
        )
        self.assertEqual("invalid", preview["status"])
        self.assertTrue(preview["issues"])

    def test_file_change_after_preview_blocks_apply(self) -> None:
        preview = self.workspace.preview_patch(
            [{"op": "replace", "path": "/project/name", "value": "Preview Name"}],
            reason="Test stale preview protection.",
        )
        payload = json.loads(self.project_path.read_text(encoding="utf-8"))
        payload["project"]["name"] = "External Edit"
        self.project_path.write_text(json.dumps(payload), encoding="utf-8")
        result = self.workspace.apply_patch(preview["previewId"], True)
        self.assertEqual("conflict", result["status"])
        self.assertEqual("External Edit", json.loads(self.project_path.read_text())["project"]["name"])

    def test_workspace_path_escape_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.workspace.resolve_path("../outside.json")

    def test_blockbench_roundtrip_and_resource_import(self) -> None:
        roundtrip = self.workspace.model_roundtrip("roundtrip.bbmodel")
        self.assertEqual("ROUNDTRIP_VERIFIED", roundtrip["status"])
        imported = self.workspace.resource_import("incoming.bbmodel", "models/imported.bbmodel")
        self.assertEqual("imported_and_bound", imported["status"])
        project = json.loads(self.project_path.read_text(encoding="utf-8"))
        self.assertEqual("models/imported.bbmodel", project["creature"]["model"]["file"])
        self.assertTrue((self.project_path.parent / "models" / "imported.bbmodel").is_file())
        self.assertEqual("VALID", self.workspace.validate_active()["status"])

    def test_compile_generate_and_diff(self) -> None:
        compiled = self.workspace.compile_project()
        self.assertEqual("COMPILED", compiled["status"])
        self.assertGreater(compiled["fileCount"], 5)
        generated = self.workspace.generate_project("generated/testmod")
        self.assertEqual("GENERATED", generated["status"])
        diff = self.workspace.export_diff("generated/testmod")
        self.assertEqual("MATCH", diff["status"])
        listed = self.workspace.list_projects()
        listed_paths = {item["path"] for item in listed["projects"]}
        self.assertIn("generated/testmod/creature-project.json", listed_paths)

    def test_snapshot_preserves_nested_model_reference(self) -> None:
        self.workspace.resource_import("incoming.bbmodel", "models/imported.bbmodel")
        snapshot = self.workspace.snapshot()
        snapshot_project = self.root / snapshot["project"]
        payload = json.loads(snapshot_project.read_text(encoding="utf-8"))
        model_path = snapshot_project.parent / payload["creature"]["model"]["file"]
        self.assertTrue(model_path.is_file())
        reopened = self.workspace.open_project(snapshot["project"])
        self.assertEqual("testmod", reopened["project"]["modId"])

    def test_gradle_build_refuses_modified_generated_sources(self) -> None:
        self.workspace.generate_project("build/testmod")
        source = self.root / "build" / "testmod" / "build.gradle"
        source.write_text(source.read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
        result = self.workspace.gradle_build("build/testmod")
        self.assertEqual("blocked", result["status"])
        self.assertEqual("generated_sources_modified", result["reason"])

    def test_gradle_build_runs_on_verified_generated_project(self) -> None:
        domain_assets = DomainAssetStore(self.workspace)
        domain_assets.create_asset("items", "integration_token", "Integration Token", {"maxStackSize": 16})
        domain_assets.create_asset("blocks", "integration_block", "Integration Block", {"hardness": 2.0})
        domain_assets.create_asset("recipes", "token_recipe", "Token Recipe", {"json": {
            "type": "minecraft:crafting_shapeless", "ingredients": ["minecraft:copper_ingot"],
            "result": {"id": "testmod:integration_token"},
        }})
        domain_assets.create_asset("loot_tables", "block_drops", "Block Drops", {"path": "blocks/integration_block",
            "json": {"type": "minecraft:block", "pools": []}})
        domain_assets.create_asset("advancements", "token_goal", "Token Goal", {"json": {
            "criteria": {"tick": {"trigger": "minecraft:tick"}}
        }})
        self.workspace.generate_project("build/verified")
        result = self.workspace.gradle_build("build/verified")
        self.assertEqual("built", result["status"], result)
        jars = [self.root / path for path in result["jars"] if not path.endswith("-sources.jar")]
        self.assertEqual(1, len(jars))
        resources = self.root / "build/verified/src/main/resources"
        with zipfile.ZipFile(jars[0]) as jar:
            for path in ("assets/testmod/items/integration_token.json", "assets/testmod/blockstates/integration_block.json",
                         "data/testmod/recipe/token_recipe.json", "data/testmod/loot_table/blocks/integration_block.json",
                         "data/testmod/advancement/token_goal.json"):
                self.assertEqual((resources / path).read_bytes(), jar.read(path), path)

    def test_telemetry_does_not_store_argument_values(self) -> None:
        telemetry = Telemetry(self.root / "telemetry" / "calls.jsonl")
        telemetry.record("tool", "test", "ok", 1.25, {"token": "never-write-this", "path": "C:/Users/private"})
        raw = telemetry.path.read_text(encoding="utf-8")
        self.assertNotIn("never-write-this", raw)
        self.assertNotIn("C:/Users/private", raw)
        self.assertIn('"argument_names": ["path", "token"]', raw)


class MCPServerTests(unittest.TestCase):
    def test_server_registers_real_tools(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = ProjectWorkspace(temp)
            server = build_server(workspace)
            tools = asyncio.run(server.list_tools())
            names = {item.name for item in tools}
            self.assertGreaterEqual(len(names), 25)
            for expected in {
                "studio_capabilities",
                "studio_project_open",
                "studio_project_validate",
                "studio_project_patch_preview",
                "studio_project_patch_apply",
                "studio_model_inspect",
                "studio_project_compile",
                "studio_project_generate",
                "studio_gradle_build",
                "studio_telemetry_summary",
            }:
                self.assertIn(expected, names)
            self.assertFalse(any("not_implemented" in name for name in names))

    def test_server_executes_a_real_tool_call(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            workspace = ProjectWorkspace(temp)
            server = build_server(workspace)
            result = asyncio.run(server.call_tool("studio_capabilities", {}))
            self.assertIsNotNone(result)
            self.assertFalse(getattr(result, "isError", False))


if __name__ == "__main__":
    unittest.main()
