#!/usr/bin/env python3
# english-ok-begin: data files of the panel keep Portuguese keys
"""Proof: lib_delegations.merge_dispatch_events marks a successful run as failed when the dispatch
runtime emitted run_finished with status='success'.

bin/dispatch-escalate.sh (line 368) emits:
    oracfit_emit_event run_finished status=success ...
into the workdir's events.jsonl, and also emits run_started with task=<task> (line 315).
merge_dispatch_events links that run to a delegation with the same task, then computes:
    ok = ev.get('status') == 'pass'   # False for 'success'
so item['state'] becomes 'failed' and counts['failed'] increases on a run that passed and exited 0.

Loads bin/lib_delegations.py from disk. Exits 1 printing one 'BUG SHOWN: ...' line on bug, 0 when fixed.
"""
import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DELEGATIONS_FILE = ROOT / "bin" / "lib_delegations.py"


def main() -> int:
    spec = importlib.util.spec_from_file_location("lib_delegations", DELEGATIONS_FILE)
    if spec is None or spec.loader is None:
        print("cannot load lib_delegations.py", file=sys.stderr)
        return 2
    dl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dl)

    with tempfile.TemporaryDirectory(prefix="dlg-success-") as tmp_s:
        logs = Path(tmp_s) / "logs"
        logs.mkdir()
        created = dl.create(logs, "Escalate work", "claude", task="task-esc-1", state="queued")
        did = created["id"]
        base_ts = datetime.now(timezone.utc) + timedelta(seconds=5)
        t_start = base_ts.isoformat()
        t_end = (base_ts + timedelta(seconds=4)).isoformat()

        # Exact envelope and status values written via oracfit_emit_event by dispatch-escalate.sh.
        events = [
            {"v": 1, "ts": t_start, "run_id": "r-esc-1", "type": "run_started",
             "mode": "escalate", "task": "task-esc-1", "model_id": "tier:cheap"},
            {"v": 1, "ts": t_end, "run_id": "r-esc-1", "type": "run_finished",
             "status": "success", "tier": "cheap", "duration_s": "4"},
        ]
        (logs / "events.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")

        built = dl.build(logs, None)
        item = next((it for it in built["items"] if it["id"] == did), None)
        if item is not None and item["state"] == "done" and built["counts"]["done"] == 1 \
                and built["counts"]["failed"] == 0:
            return 0

        state = item["state"] if item else None
        print(
            "BUG SHOWN: expected delegation state 'done' after run_finished status='success', "
            f"got state={state!r} and counts failed={built['counts']['failed']} done={built['counts']['done']}"
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
# english-ok-end
