#!/usr/bin/env python3
"""A dispatch that paused to ask the owner one question (run_finished status=owner_question, exit 7,
resumed later with `oracfit resume`) is listed by bin/lib_cockpit.py wastes() as lost work with cause
"unidentified", while bin/lib_fronts.py lists the same run as waiting for the owner's reply."""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="proof-paused-cache-")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_cockpit as cc  # noqa: E402 — the real module, loaded from bin/lib_cockpit.py
import lib_fronts as lf  # noqa: E402

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
tmp = Path(tempfile.mkdtemp(prefix="proof-paused-"))
logs = tmp / "logs"
logs.mkdir()
(logs / "inbox").mkdir(parents=True)

# A delegation started through the MCP `delegate` tool: a store record linked to its dispatch run by
# task name (bin/lib_mcp.py), the run's two events (bin/lib-oracfit-events.sh envelope), the question.
with (logs / "delegations.jsonl").open("w", encoding="utf-8") as fh:
    fh.write(json.dumps({"v": 1, "ts": "2026-12-21T17:00:00Z", "op": "create", "id": "d-1", "title": "unlock the plan",
                         "agent": "codex", "model": "gpt-5.6-luna", "source": "mcp", "task": "dlg-1"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": "2026-12-21T17:00:00Z", "op": "state", "id": "d-1", "state": "queued"}) + "\n")
with (logs / "events.jsonl").open("w", encoding="utf-8") as fh:
    fh.write(json.dumps({"v": 1, "ts": "2026-12-21T17:00:05.000000+00:00", "run_id": "run-1", "type": "run_started",
                         "task": "dlg-1", "model_id": "openai/gpt-5.6-luna", "mode": "unlock_plan"}) + "\n")
    fh.write(json.dumps({"v": 1, "ts": "2026-12-21T17:05:00.000000+00:00", "run_id": "run-1", "type": "run_finished",
                         "status": "owner_question", "stages": "4"}) + "\n")
(logs / "inbox" / "run-1.question.md").write_text(
    "pergunta: which repository holds the plan?\nse a -> unlock the first\nse b -> unlock the second\n", encoding="utf-8")

waiting = {r["id"]: r for r in lf.waiting(logs, None)["replies"]}
waste = [(w["task"], w["kind"], w["event"]) for w in cc.wastes(logs, None, NOW)["items"]]

if "run-1" in waiting and not waste:
    print("OK: the paused run waits for the owner and is not counted as lost work")
    sys.exit(0)
print(f"BUG SHOWN: expected no waste for the run paused on the owner's question (fronts wait on it: "
      f"{sorted(waiting)}), got wastes {waste}")
sys.exit(1)
