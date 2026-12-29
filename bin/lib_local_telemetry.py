#!/usr/bin/env python3
"""lib_local_telemetry.py — 100% local empirical store (Milestone 1).

Privacy invariant:
  - zero network: this module imports no socket/http/urllib code and never
    reads ORACFIT_TELEMETRY_URL. Records stay on disk under .dispatch/telemetry/.
  - every string is redacted (secrets, tokens, absolute host paths) before it
    is written.
  - ORACFIT_TELEMETRY=0 turns the store off (writes become no-ops).

Layout:
  <dir>/runs.jsonl   append-only, one JSON object per run, sorted keys
  <dir>/index.json   deterministic aggregate per (task_class, model), plus one per
                     (task_class, model, effort) for rows that carry an effort;
                     rebuilt from runs.jsonl on every write
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, TypedDict

DEFAULT_DIR = Path(".dispatch") / "telemetry"
RUNS_FILE = "runs.jsonl"
INDEX_FILE = "index.json"
REDACTED = "[REDACTED]"
PATH_REDACTED = "<path>"

SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\s*[=:]\s*\S+"),
)
ABS_PATH = re.compile(r"(?:/(?:Users|home|root|private|var|tmp|opt|mnt)/[^\s\"']*|[A-Za-z]:\\[^\s\"']*)")


class Aggregate(TypedDict):
    task_class: str
    model: str
    runs: int
    wins: int
    losses: int
    salvage_picks: int
    mean_latency_ms: float


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    task_class: str
    model: str
    model_family: str = ""
    model_size_b: float = 0.0
    hardware_tier: str = ""
    oracle_pass: bool = False
    latency_ms: int = 0
    salvage_pick: bool = False
    lost_battle: bool = False
    failure_trace: dict[str, Any] = field(default_factory=dict)
    ts: str = ""
    effort: str = ""


# ---------------------------------------------------------------- redaction

def redact_text(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return ABS_PATH.sub(PATH_REDACTED, text)


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {redact_text(str(k)): redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


# ---------------------------------------------------------------- store

def telemetry_enabled() -> bool:
    return os.environ.get("ORACFIT_TELEMETRY", "1") != "0"


def resolve_dir(base: str | Path | None = None) -> Path:
    if base is not None:
        return Path(base)
    env_dir = os.environ.get("ORACFIT_TELEMETRY_DIR")
    return Path(env_dir) if env_dir else DEFAULT_DIR


def read_runs(base: str | Path | None = None) -> list[dict[str, Any]]:
    runs_path = resolve_dir(base) / RUNS_FILE
    if not runs_path.is_file():
        return []
    runs: list[dict[str, Any]] = []
    for line in runs_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            runs.append(row)
    return runs


def build_index(runs: list[dict[str, Any]]) -> dict[str, Aggregate]:
    buckets: dict[str, Aggregate] = {}
    latency_sum: dict[str, int] = {}
    for row in runs:
        task_class, model, effort = (str(row.get(k, "") or "") for k in ("task_class", "model", "effort"))
        keys = [f"{task_class}|{model}"] + ([f"{task_class}|{model}|{effort}"] if effort else [])
        for key in keys:
            agg = buckets.setdefault(key, Aggregate(
                task_class=task_class, model=model, runs=0, wins=0, losses=0, salvage_picks=0, mean_latency_ms=0.0))
            agg["runs"] += 1
            agg["wins"] += 1 if row.get("oracle_pass") else 0
            agg["losses"] += 0 if row.get("oracle_pass") else 1
            agg["salvage_picks"] += 1 if row.get("salvage_pick") else 0
            latency_sum[key] = latency_sum.get(key, 0) + int(row.get("latency_ms", 0) or 0)
    for key, agg in buckets.items():
        agg["mean_latency_ms"] = round(latency_sum[key] / agg["runs"], 3)
    return dict(sorted(buckets.items()))


def write_index(base: str | Path | None = None) -> dict[str, Aggregate]:
    directory = resolve_dir(base)
    index = build_index(read_runs(directory))
    tmp = directory / (INDEX_FILE + ".tmp")
    tmp.write_text(json.dumps(index, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    tmp.replace(directory / INDEX_FILE)
    return index


def record_run(record: RunRecord, base: str | Path | None = None) -> dict[str, Any] | None:
    if not telemetry_enabled():
        return None
    directory = resolve_dir(base)
    directory.mkdir(parents=True, exist_ok=True)
    row = redact(asdict(record))
    with (directory / RUNS_FILE).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    write_index(directory)
    return row


def load_index(base: str | Path | None = None) -> dict[str, Aggregate]:
    index_path = resolve_dir(base) / INDEX_FILE
    if index_path.is_file():
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return build_index(read_runs(base))


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "index":
        base = argv[2] if len(argv) > 2 else None
        print(json.dumps(load_index(base), sort_keys=True))
        return 0
    if len(argv) >= 3 and argv[1] == "record":
        try:
            data = json.loads(argv[2])
            record = RunRecord(**data)
        except (json.JSONDecodeError, TypeError) as exc:
            print(json.dumps({"event": "telemetry_invalid", "error": str(exc)}), file=sys.stderr)
            return 3
        print(json.dumps(record_run(record), sort_keys=True))
        return 0
    print("Usage: lib_local_telemetry.py index [dir] | record '<json RunRecord>'", file=sys.stderr)
    return 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
