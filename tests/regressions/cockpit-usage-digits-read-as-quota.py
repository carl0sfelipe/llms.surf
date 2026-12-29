#!/usr/bin/env python3
"""A failed delegation whose usage text merely contains the digits "429" (a token count or a cost,
as bin/llms-delegate.py writes them: "exit 1, 12,429 tokens, US$ 0.0429") is classified as a quota
failure by bin/lib_cockpit.py _classify_failure(): "429" is matched as a substring of any number."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="proof-digits-cache-")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_cockpit as cc  # noqa: E402 — the real module, loaded from bin/lib_cockpit.py

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
tmp = Path(tempfile.mkdtemp(prefix="proof-digits-"))
logs = tmp / "logs"
logs.mkdir()

# The records bin/llms-delegate.py writes when the engine exits 0 but the oracle fails (lines 220-233):
# the summary is "<label> <model>: exit <rc>, <usage>; oracle failed".
with (logs / "delegations.jsonl").open("w", encoding="utf-8") as fh:
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(hours=1)), "op": "create", "id": "d-1", "title": "task",
                         "agent": "glm", "model": "glm-5.4", "source": "mcp"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(hours=1)), "op": "state", "id": "d-1", "state": "running"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=12)), "op": "step", "id": "d-1",
                         "text": "engine exit 0 after 48.0 min (12,429 tokens, US$ 0.0429)"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "op": "step", "id": "d-1",
                         "text": "oracle exit 1"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=10)), "op": "state", "id": "d-1", "state": "failed",
                         "summary": "GLM Coding Plan glm-5.4: exit 0, 12,429 tokens, US$ 0.0429; oracle failed"}) + "\n")

kinds = [w["kind"] for w in cc.wastes(logs, None, NOW)["items"]]
if kinds == ["unidentified"]:
    print("OK: a failed oracle with no quota evidence stays unidentified")
    sys.exit(0)
print(f"BUG SHOWN: expected ['unidentified'] (the record only proves the oracle failed; no quota, limit or 429 "
      f"answer in it), got {kinds}")
sys.exit(1)
