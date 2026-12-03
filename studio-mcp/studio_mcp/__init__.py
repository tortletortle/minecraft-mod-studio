"""Minecraft Mod Studio MCP integration for the maintained V0.1 product line."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Keep the product packages as the source of truth; do not copy their code into
# the MCP adapter or revive the deprecated V2.5 single-file editor.
for _source in (REPO_ROOT / "v0.1", REPO_ROOT / "studio-kernel" / "src"):
    _value = str(_source)
    if _value not in sys.path:
        sys.path.insert(0, _value)

__version__ = "0.2.0"
