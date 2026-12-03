"""Call telemetry & interface detection for the Mod Studio MCP server.

Records every tool invocation to a JSONL log and provides aggregation plus
heuristic analysis (duplicate calls, hot tools, call sequences, unused tools)
so the call logic can be reviewed and optimized later.

This module depends only on the standard library, so it can be imported and
tested without the MCP SDK installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_MAX_STR = 300
_MAX_CONTAINER = 25
_MAX_DEPTH = 6


def telemetry_enabled() -> bool:
    """Telemetry is on unless MMS_STUDIO_TELEMETRY is off/0/false/no."""
    return os.environ.get("MMS_STUDIO_TELEMETRY", "on").strip().lower() not in {
        "off",
        "0",
        "false",
        "no",
    }


def default_dir() -> Path:
    raw = os.environ.get("MMS_STUDIO_TELEMETRY_DIR")
    if raw:
        return Path(raw)
    return Path(__file__).resolve().parent / "telemetry"


def sanitize(value: Any, _depth: int = 0) -> Any:
    """Return a JSON-safe, size-bounded copy of a value for logging."""
    if _depth > _MAX_DEPTH:
        return "<<max-depth>>"
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, str):
        if len(value) > _MAX_STR:
            return value[:_MAX_STR] + f"...(+{len(value) - _MAX_STR})"
        return value
    if isinstance(value, (bytes, bytearray)):
        return f"<<bytes {len(value)}>>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, val in list(value.items())[:_MAX_CONTAINER]:
            out[str(key)] = sanitize(val, _depth + 1)
        if len(value) > _MAX_CONTAINER:
            out["..."] = f"+{len(value) - _MAX_CONTAINER}"
        return out
    if isinstance(value, (list, tuple, set)):
        items = [sanitize(v, _depth + 1) for v in list(value)[:_MAX_CONTAINER]]
        if len(value) > _MAX_CONTAINER:
            items.append(f"...(+{len(value) - _MAX_CONTAINER})")
        return items
    return str(value)


def args_hash(args: Any) -> str:
    try:
        blob = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        blob = repr(args)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


class Telemetry:
    """Append-only JSONL call log with in-memory aggregation helpers."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else (default_dir() / "calls.jsonl")
        self._lock = threading.Lock()
        self._seq = 0
        self._ensure_parent()

    def _ensure_parent(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def record(
        self,
        category: str,
        tool: str,
        args: Any,
        *,
        status: str = "ok",
        duration_ms: float | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        """Append one call record. Returns the record, or None if disabled."""
        if not telemetry_enabled():
            return None
        safe_args = sanitize(args)
        self._seq += 1
        record = {
            "seq": self._seq,
            "ts": datetime.now(timezone.utc).isoformat(),
            "epoch": time.time(),
            "category": category,
            "tool": tool,
            "status": status,
            "duration_ms": round(duration_ms, 3) if isinstance(duration_ms, (int, float)) else None,
            "args_hash": args_hash(safe_args),
            "args": safe_args if isinstance(safe_args, dict) else {"value": safe_args},
            "error": str(error) if error else None,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                pass
        return record

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        records: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(parsed, dict):
                        records.append(parsed)
        except OSError:
            return records
        return records

    def summary(self) -> dict[str, Any]:
        calls = self._read()
        total = len(calls)
        by_status = Counter(c.get("status", "?") for c in calls)
        by_category = Counter(c.get("category", "?") for c in calls)
        by_tool = Counter(c.get("tool", "?") for c in calls)
        durations = [
            c["duration_ms"] for c in calls if isinstance(c.get("duration_ms"), (int, float))
        ]
        errors = by_status.get("error", 0)
        return {
            "log_file": str(self.path),
            "telemetry_enabled": telemetry_enabled(),
            "total_calls": total,
            "first_call": calls[0]["ts"] if calls else None,
            "last_call": calls[-1]["ts"] if calls else None,
            "by_status": dict(by_status),
            "by_category": dict(by_category.most_common()),
            "by_tool": dict(by_tool.most_common()),
            "top_tools": [{"tool": t, "count": n} for t, n in by_tool.most_common(10)],
            "error_rate": round(errors / total, 4) if total else 0.0,
            "not_implemented": by_status.get("not_implemented", 0),
            "duration_ms": {
                "count": len(durations),
                "min": round(min(durations), 3) if durations else None,
                "max": round(max(durations), 3) if durations else None,
                "avg": round(sum(durations) / len(durations), 3) if durations else None,
            },
        }

    def recent(self, limit: int = 20) -> dict[str, Any]:
        calls = self._read()
        limit = max(0, int(limit))
        tail = calls[-limit:] if limit else []
        return {"count": len(tail), "calls": list(reversed(tail))}

    def analyze(self, catalog_tools: list[str] | None = None) -> dict[str, Any]:
        calls = self._read()
        total = len(calls)
        tool_counter = Counter(c.get("tool", "?") for c in calls)
        category_counter = Counter(c.get("category", "?") for c in calls)
        status_counter = Counter(c.get("status", "?") for c in calls)

        dup_counter = Counter((c.get("tool"), c.get("args_hash")) for c in calls)
        duplicates = [
            {"tool": tool, "args_hash": digest, "count": count}
            for (tool, digest), count in dup_counter.items()
            if count >= 2
        ]
        duplicates.sort(key=lambda item: item["count"], reverse=True)

        names = [c.get("tool", "?") for c in calls]
        sequence_counter: Counter[tuple[str, str]] = Counter()
        for left, right in zip(names, names[1:]):
            sequence_counter[(left, right)] += 1
        top_sequences = [
            {"from": left, "to": right, "count": count}
            for (left, right), count in sequence_counter.most_common(10)
        ]

        durations_by_tool: dict[str, list[float]] = {}
        for call in calls:
            duration = call.get("duration_ms")
            if isinstance(duration, (int, float)):
                durations_by_tool.setdefault(call.get("tool", "?"), []).append(duration)
        slowest = [
            {
                "tool": tool,
                "avg_ms": round(sum(values) / len(values), 3),
                "max_ms": round(max(values), 3),
                "calls": len(values),
            }
            for tool, values in durations_by_tool.items()
        ]
        slowest.sort(key=lambda item: item["avg_ms"], reverse=True)

        error_calls = [
            {"tool": c.get("tool"), "error": c.get("error")}
            for c in calls
            if c.get("status") == "error"
        ]

        used = set(tool_counter)
        catalog = catalog_tools or []
        unused = [tool for tool in catalog if tool not in used]

        recommendations: list[str] = []
        if catalog:
            recommendations.append(
                f"目录共 {len(catalog)} 个工具，已调用 {len(used & set(catalog))} 个，"
                f"未调用 {len(unused)} 个。"
            )
        if unused:
            recommendations.append(
                "未调用工具（可评估移除/合并）：" + ", ".join(unused[:20])
            )
        if duplicates:
            top = duplicates[0]
            recommendations.append(
                f"检测到 {len(duplicates)} 组重复调用（同工具+同参数多次），"
                f"最高 {top['tool']} × {top['count']} 次，建议加入缓存或幂等去重。"
            )
        hot = [
            tool
            for tool, count in tool_counter.most_common(3)
            if total and count / total >= 0.25
        ]
        if hot:
            recommendations.append(
                f"高频工具 {hot} 占比≥25%，建议提供批量化/聚合接口以降低往返次数。"
            )
        if status_counter.get("not_implemented"):
            ratio = status_counter["not_implemented"] / total if total else 0.0
            recommendations.append(
                f"约 {ratio:.0%} 调用落在占位实现上，当前分析反映调用设计而非真实性能。"
            )
        if error_calls:
            recommendations.append(
                f"有 {len(error_calls)} 次错误调用，优先排查："
                + ", ".join(sorted({str(e['tool']) for e in error_calls}))
            )
        if top_sequences:
            first = top_sequences[0]
            recommendations.append(
                f"常见调用序列：{first['from']} -> {first['to']}（{first['count']} 次），"
                "可考虑合并为组合工具。"
            )

        return {
            "total_calls": total,
            "by_category": dict(category_counter.most_common()),
            "by_tool": dict(tool_counter.most_common()),
            "by_status": dict(status_counter),
            "duplicate_calls": duplicates[:15],
            "top_sequences": top_sequences,
            "slowest_tools": slowest[:10],
            "error_calls": error_calls[:20],
            "unused_tools": unused,
            "recommendations": recommendations,
        }

    def export(self, dest: Path) -> dict[str, Any]:
        calls = self._read()
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"exported": str(dest), "count": len(calls)}


def _main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Inspect Mod Studio MCP call telemetry.")
    parser.add_argument("--log", type=Path, default=None, help="Path to calls.jsonl")
    parser.add_argument("--summary", action="store_true", help="Print call statistics")
    parser.add_argument("--analyze", action="store_true", help="Print call analysis")
    parser.add_argument("--report", action="store_true", help="Print summary + analysis")
    parser.add_argument("--export", type=Path, default=None, help="Export log to a JSON file")
    args = parser.parse_args(argv)

    telemetry = Telemetry(args.log)
    if args.export:
        print(json.dumps(telemetry.export(args.export), ensure_ascii=False, indent=2))
        return
    if args.report or (args.analyze and args.summary):
        print(
            json.dumps(
                {"summary": telemetry.summary(), "analysis": telemetry.analyze()},
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if args.analyze:
        print(json.dumps(telemetry.analyze(), ensure_ascii=False, indent=2))
        return
    print(json.dumps(telemetry.summary(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _main()
