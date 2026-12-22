#!/usr/bin/env python3
"""engine-shim.py — run one prompt through opencode for a specific engine and record the usage.

    engine-shim.py <engine> <model> <prompt>

Runs `opencode run --format json -m <model> <prompt>` (the key already comes in the environment).
The prompt sent is always data/dispatch-preamble.md, a line `---` and the task, so the fixed
preamble bytes feed the provider's prompt cache. Stdout gets the human-readable output: the model
texts and one line per tool, the same shape opencode would show. The process keeps opencode's exit
code. On exit it appends one line to engine-usage.jsonl: {ts, engine, model, cwd, seconds, exit,
input, output, reasoning, cache_read, cache_write, cost}, summing the `tokens` and `cost` fields of
the events (tokens.cache.read is DeepSeek's cache hit). Tests replace opencode with ENGINE_SHIM_CMD.

A key is never printed, logged or recorded.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_engine_usage as eu  # noqa: E402

PREAMBLE = Path(__file__).resolve().parent.parent / "data" / "dispatch-preamble.md"
_SECRET_NAME = re.compile(r"(API_KEY|KEY|TOKEN|SECRET|PASSWORD)", re.I)


def _redact(secrets_: list[str], line: str) -> str:
    for value in secrets_:
        if value:
            line = line.replace(value, "[key]")
    return line


def describe(event: dict) -> str | None:
    part = event.get("part") if isinstance(event.get("part"), dict) else event
    kind = str(part.get("type") or event.get("type") or "")
    if kind in ("tool", "tool_use", "tool-call"):
        name = part.get("tool") or part.get("name") or "tool"
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        title = state.get("title") or ""
        return f"tool {name}" + (f": {title}" if title else "")
    if kind == "text":
        return " ".join(str(part.get("text") or "").split()) or None
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("engine")
    ap.add_argument("model")
    ap.add_argument("prompt", help="the task text, or a path to a file with the task")
    a = ap.parse_args()

    task = a.prompt
    p = Path(a.prompt)
    if p.is_file():
        task = p.read_text(encoding="utf-8")
    preamble = PREAMBLE.read_text(encoding="utf-8").rstrip("\n") if PREAMBLE.is_file() else ""
    full = preamble + "\n\n---\n\n" + task if preamble else task

    if os.environ.get("ENGINE_SHIM_CMD"):
        cmd = shlex.split(os.environ["ENGINE_SHIM_CMD"]) + ["-m", a.model, full]
    else:
        cmd = ["opencode", "run", "--format", "json", "-m", a.model, full]

    totals = eu.new_totals()
    secrets_ = [v for k, v in os.environ.items() if _SECRET_NAME.search(k) and len(v) >= 8]
    started = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, cwd=os.getcwd(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
    except FileNotFoundError:
        print(f"{cmd[0]} is not installed", file=sys.stderr)
        return 127
    assert proc.stdout is not None
    for line in proc.stdout:
        line = _redact(secrets_, line.rstrip("\n"))
        try:
            event = json.loads(line)
        except ValueError:
            print(" ".join(line.split()))
            continue
        if isinstance(event, dict):
            eu.add_event(totals, event)
            text = describe(event)
            if text:
                print(text)
    rc = proc.wait()
    seconds = time.monotonic() - started
    eu.append({
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "engine": a.engine, "model": a.model, "cwd": os.getcwd(),
        "seconds": round(seconds, 3), "exit": rc,
        "input": totals["input"], "output": totals["output"], "reasoning": totals["reasoning"],
        "cache_read": totals["cache_read"], "cache_write": totals["cache_write"],
        "cost": round(totals["cost"], 6),
    })
    return rc


if __name__ == "__main__":
    sys.exit(main())
