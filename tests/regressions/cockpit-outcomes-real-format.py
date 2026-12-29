#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""A queue dispatch that failed, written in the queue's real _despachos.jsonl shape, never reaches
the cockpit's waste list: bin/lib_cockpit.py's _outcome_waste() does not know the key the queue
writes for the result (`resultado`, documented by bin/queue-feedback.py and tests/test-queue-feedback.sh)."""
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="proof-outcomes-cache-")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_cockpit as cc  # noqa: E402 — the real module, loaded from bin/lib_cockpit.py

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
tmp = Path(tempfile.mkdtemp(prefix="proof-outcomes-"))
logs = tmp / "logs"
logs.mkdir()
queue = tmp / "queue"
(queue / "tarefas").mkdir(parents=True)
(queue / "respostas").mkdir(parents=True)

# The record shape of the queue's own log (bin/queue-feedback.py KEY_* / tests/test-queue-feedback.sh):
# one failed dispatch and one successful dispatch.
rows = [
    {"nome": "002-timeout", "executor": "glm", "modelo": "default", "inicio": "2026-12-21T17:50:00Z",
     "fim": "2026-12-21T17:52:00Z", "segundos": 120, "resultado": "erro"},
    {"nome": "009-done", "executor": "deepseek", "modelo": "default", "inicio": "2026-12-21T17:55:00Z",
     "fim": "2026-12-21T17:56:00Z", "segundos": 60, "resultado": "ok"},
]
(queue / "respostas" / "_despachos.jsonl").write_text(
    "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

waste = cc.wastes(logs, queue, NOW)["items"]
failed = sorted(w["task"] for w in waste)
if failed == ["002-timeout"]:
    print("OK: the failed queue dispatch is listed as waste, the successful one is not")
    sys.exit(0)
print(f"BUG SHOWN: expected the failed dispatch 002-timeout in wastes (outcome 'erro'), got {failed}")
sys.exit(1)

# english-ok-end
