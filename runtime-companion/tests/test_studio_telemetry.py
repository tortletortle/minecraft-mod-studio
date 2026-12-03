"""Tests for the Mod Studio MCP call-telemetry layer.

Stdlib-only for the telemetry part so it runs without the MCP SDK; the server
tests are skipped automatically when ``mcp`` is not installed.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from studio_telemetry import Telemetry, args_hash, sanitize  # noqa: E402


class SanitizeTests(unittest.TestCase):
    def test_truncates_long_strings(self) -> None:
        out = sanitize("x" * 500)
        self.assertIsInstance(out, str)
        self.assertLessEqual(len(out), 320)
        self.assertIn("+200", out)

    def test_caps_containers(self) -> None:
        out = sanitize(list(range(100)))
        self.assertLessEqual(len(out), 26)
        self.assertEqual(out[-1], "...(+75)")

    def test_bytes_become_marker(self) -> None:
        self.assertEqual(sanitize(b"\x00" * 10), "<<bytes 10>>")

    def test_args_hash_is_stable(self) -> None:
        self.assertEqual(args_hash({"a": 1, "b": 2}), args_hash({"b": 2, "a": 1}))
        self.assertNotEqual(args_hash({"a": 1}), args_hash({"a": 2}))


class TelemetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp()) / "calls.jsonl"
        self.telemetry = Telemetry(self.tmp)

    def test_record_and_summary(self) -> None:
        self.telemetry.record("items", "studio_item_list", {"query": ""}, status="not_implemented")
        self.telemetry.record("items", "studio_item_create", {"id": "a"}, status="not_implemented")
        self.telemetry.record("telemetry", "studio_telemetry_summary", {}, status="ok", duration_ms=1.5)
        summary = self.telemetry.summary()
        self.assertEqual(summary["total_calls"], 3)
        self.assertEqual(summary["by_status"]["not_implemented"], 2)
        self.assertEqual(summary["by_category"]["items"], 2)
        self.assertEqual(summary["not_implemented"], 2)
        self.assertEqual(summary["duration_ms"]["count"], 1)

    def test_recent_returns_newest_first(self) -> None:
        for i in range(3):
            self.telemetry.record("items", "studio_item_get", {"ref": str(i)})
        recent = self.telemetry.recent(2)
        self.assertEqual(recent["count"], 2)
        self.assertEqual(recent["calls"][0]["args"]["ref"], "2")

    def test_analyze_detects_duplicates_sequences_and_unused(self) -> None:
        self.telemetry.record("items", "studio_item_create", {"id": "same"})
        self.telemetry.record("items", "studio_item_create", {"id": "same"})
        self.telemetry.record("items", "studio_validate", {"scope": "items"})
        analysis = self.telemetry.analyze(
            catalog_tools=[
                "studio_item_create",
                "studio_item_get",
                "studio_validate",
            ]
        )
        self.assertEqual(analysis["total_calls"], 3)
        duplicate_tools = {d["tool"] for d in analysis["duplicate_calls"]}
        self.assertIn("studio_item_create", duplicate_tools)
        self.assertIn("studio_item_get", analysis["unused_tools"])
        self.assertTrue(analysis["top_sequences"])
        self.assertTrue(analysis["recommendations"])

    def test_export_writes_json(self) -> None:
        self.telemetry.record("items", "studio_item_list", {})
        dest = self.tmp.parent / "export.json"
        result = self.telemetry.export(dest)
        self.assertEqual(result["count"], 1)
        data = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["tool"], "studio_item_list")

    def test_disabled_writes_nothing(self) -> None:
        import os

        os.environ["MMS_STUDIO_TELEMETRY"] = "off"
        try:
            telemetry = Telemetry(self.tmp.parent / "off.jsonl")
            self.assertIsNone(telemetry.record("items", "studio_item_list", {}))
            self.assertFalse((self.tmp.parent / "off.jsonl").exists())
        finally:
            os.environ.pop("MMS_STUDIO_TELEMETRY", None)


class ServerBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            import studio_mcp  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"mcp SDK unavailable: {exc}")

    def _list_tools(self, server):
        return asyncio.run(server.list_tools())

    def test_server_registers_tools_and_stub(self) -> None:
        import studio_mcp

        tmp = Path(tempfile.mkdtemp()) / "calls.jsonl"
        server = studio_mcp.build_server(tmp)
        tools = self._list_tools(server)
        names = {t.name for t in tools}
        for expected in {
            "studio_project_create",
            "studio_item_create",
            "studio_item_bulk_generate",
            "studio_export",
            "studio_telemetry_summary",
            "studio_telemetry_analyze",
        }:
            self.assertIn(expected, names)
        self.assertGreaterEqual(len(names), 45)

        # A content tool is a stub and records a call.
        result = asyncio.run(server.call_tool("studio_item_list", {"query": ""}))
        self.assertIsNotNone(result)
        self.assertTrue(tmp.exists())


if __name__ == "__main__":
    unittest.main()
