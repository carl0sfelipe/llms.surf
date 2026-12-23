#!/usr/bin/env python3
"""The same running delegation is "running" (alive) in bin/lib_cockpit.py running_entries() and a
"silent stop" (lost work) in wastes(). A delegation started by bin/llms-delegate.py may work for
3 h (--timeout default) and records at most MAX_STEPS = 60 steps, so a healthy run is quiet for
longer than SILENT_STOP_AFTER_S = 30 min: the cockpit reports it as lost for 11.5 h while it also
shows it as running."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="proof-silent-cache-")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_cockpit as cc  # noqa: E402 — the real module, loaded from bin/lib_cockpit.py

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
tmp = Path(tempfile.mkdtemp(prefix="proof-silent-"))
logs = tmp / "logs"
logs.mkdir()

# A live delegate run 45 minutes old: its last step (a long test command) is 40 minutes old.
with (logs / "delegations.jsonl").open("w", encoding="utf-8") as fh:
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=45)), "op": "create", "id": "d-1",
                         "title": "fix the rows", "agent": "glm", "model": "glm-5.4", "source": "mcp"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=45)), "op": "state", "id": "d-1",
                         "state": "running"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": iso(NOW - timedelta(minutes=40)), "op": "step", "id": "d-1",
                         "text": "tool bash: npm test (full suite)"}) + "\n")

states = {e["id"]: e["state"] for e in cc.running_entries(logs, None, NOW)}
lost = {w["event"] for w in cc.wastes(logs, None, NOW)["items"]
        if w["kind"] == "silent_stop" and w["task"] == "fix the rows"}

if not (lost and states.get("d-1") == "running"):
    print("OK: an entry the cockpit still counts as alive is not reported as a silent stop")
    sys.exit(0)
print(f"BUG SHOWN: expected d-1 to be either running or a silent stop, not both; got activity state "
      f"{states.get('d-1')!r} and wastes silent_stop {sorted(lost)}")
sys.exit(1)
