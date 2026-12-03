#!/usr/bin/env python3
"""Generate a machine-local MCP client configuration using absolute paths."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "studio-mcp" / "server.py"
SERVER_NAME = "minecraft-mod-studio"
BEGIN = "# BEGIN generated Minecraft Mod Studio MCP configuration"
END = "# END generated Minecraft Mod Studio MCP configuration"


def _entry(python_executable: str, connection_file: Path | None = None) -> dict:
    args = ["-B", str(SERVER), "--workspace-root", str(ROOT)]
    if connection_file is not None:
        args.extend(["--connection-file", str(connection_file.expanduser().resolve())])
    return {
        "command": str(Path(python_executable).expanduser().resolve()),
        "args": args,
        "env": {"PYTHONUTF8": "1"},
    }


def _atomic_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    fd, temporary = tempfile.mkstemp(prefix=".mcp-config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _json_config(path: Path, python_executable: str, connection_file: Path | None = None) -> None:
    config = {}
    if path.exists():
        config = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("existing client config must contain a JSON object")
    servers = config.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("existing mcpServers value must be a JSON object")
    servers[SERVER_NAME] = _entry(python_executable, connection_file)
    _atomic_text(path, json.dumps(config, ensure_ascii=False, indent=2) + "\n")


def _toml_string(value: str) -> str:
    # JSON basic strings are valid TOML basic strings for these paths.
    return json.dumps(value, ensure_ascii=False)


def _codex_config(path: Path, python_executable: str, connection_file: Path | None = None) -> None:
    block = "\n".join([
        BEGIN,
        "[mcp_servers.minecraft_mod_studio]",
        "command = " + _toml_string(str(Path(python_executable).expanduser().resolve())),
        "args = [",
        '  "-B",',
        "  " + _toml_string(str(SERVER)) + ",",
        '  "--workspace-root",',
        "  " + _toml_string(str(ROOT)) + ",",
        *(['  "--connection-file",', "  " + _toml_string(str(connection_file.expanduser().resolve())) + ","] if connection_file is not None else []),
        "]",
        "cwd = " + _toml_string(str(ROOT)),
        "startup_timeout_sec = 20",
        "tool_timeout_sec = 180",
        "enabled = true",
        'default_tools_approval_mode = "writes"',
        END,
    ])
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if BEGIN in existing and END in existing:
        start = existing.index(BEGIN)
        finish = existing.index(END, start) + len(END)
        updated = existing[:start] + block + existing[finish:]
    else:
        if "[mcp_servers.minecraft_mod_studio]" in existing:
            raise ValueError(
                "Codex already has this MCP table without generated markers; "
                "edit it manually or remove the existing table before running configure.py again."
            )
        updated = existing.rstrip() + ("\n\n" if existing.strip() else "") + block + "\n"
    _atomic_text(path, updated)


def _default_claude_path() -> Path:
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return appdata / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=("cursor", "codex", "claude"), default="cursor")
    parser.add_argument("--python-executable", default=sys.executable)
    parser.add_argument("--config-path", type=Path, default=None)
    parser.add_argument("--connection-file", type=Path, default=None, help="Optional Fabric Companion connection.json for Live Debugger and AI God Mode tools.")
    args = parser.parse_args()

    if not SERVER.is_file():
        parser.error("MCP server entry point is missing: {}".format(SERVER))
    if args.client == "cursor":
        path = args.config_path or ROOT / ".cursor" / "mcp.json"
        _json_config(path, args.python_executable, args.connection_file)
    elif args.client == "claude":
        path = args.config_path or _default_claude_path()
        _json_config(path, args.python_executable)
    else:
        path = args.config_path or ROOT / ".codex" / "config.toml"
        _codex_config(path, args.python_executable, args.connection_file)

    print("Wrote {} MCP configuration: {}".format(args.client, path.resolve()))
    print("Server: {}".format(SERVER))
    print("Workspace: {}".format(ROOT))
    print("Restart the client or reload its MCP servers to connect.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
