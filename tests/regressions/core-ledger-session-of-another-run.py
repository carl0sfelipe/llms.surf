#!/usr/bin/env python3
"""Finding: bin/ledger-finalize.sh attributes the run the OLDEST opencode session created since
STARTED_AT, not the session of this run.

`SELECT id FROM session WHERE time_created >= STARTED_AT*1000 ORDER BY time_created ASC LIMIT 1`
knows nothing about which session the dispatched CLI opened. With one shared opencode.db (what
adapters/opencode/env.sh exports, and what parallel lanes of bin/dispatch-fleet.py share) any
session created after STARTED_AT and before this run's own session is picked: the ledger row of
lane B carries lane A's session_id, tokens and model id.

Real chain, offline: bin/dispatch.sh -> bin/run-with-fallback.sh -> adapters/opencode/runner.sh
-> a fake opencode that opens a session row in the sqlite store the way the CLI does (3 s after
boot) and prints the `result` event with the same session id. Exits 1 with BUG SHOWN while the
defect exists, 0 when the row names the session of its own run.
"""
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
DISPATCH = ROOT / "bin" / "dispatch.sh"

FAKE = r'''#!/usr/bin/env python3
import json, os, sqlite3, sys, time
model = sys.argv[sys.argv.index("--model") + 1]
name = model.split("/")[-1]
time.sleep(3)  # the CLI boots before its session exists
tokens = {"alpha": 111, "beta": 222}[name]
db = sqlite3.connect(os.environ["DB_PATH"], timeout=10)
db.execute("INSERT INTO session (id, parent_id, time_created, tokens_input, tokens_output, "
           "tokens_reasoning, tokens_cache_read, tokens_cache_write, cost, model) "
           "VALUES (?, ?, ?, ?, 0, 0, 0, 0, 0, ?)",
           ("ses_" + name, "", int(time.time() * 1000), tokens, json.dumps({"id": model, "providerID": "fake"})))
db.commit()
db.close()
print(json.dumps({"type": "result", "session_id": "ses_" + name, "usage": {"inputTokens": tokens}}))
'''


def finalizers_gone(tasks, seconds=40):
    """Wait for the background finalizers of these tasks (started by this proof) to exit."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        running = [task for task in tasks if subprocess.run(
            ["pgrep", "-f", r"ledger-finalize\.sh %s$" % task], capture_output=True).returncode == 0]
        if not running:
            return True
        time.sleep(0.2)
    return False


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-session-"))
    try:
        bin_dir, home = tmp / "bin", tmp / "home"
        bin_dir.mkdir()
        home.mkdir()
        (tmp / "tmp").mkdir()
        fake = bin_dir / "opencode"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        (tmp / "registry.json").write_text(json.dumps({"models": [
            {"id": "fake/alpha", "provider": "fake", "cli_hints": {"opencode": "fake/alpha"}, "fallback": []},
            {"id": "fake/beta", "provider": "fake", "cli_hints": {"opencode": "fake/beta"}, "fallback": []}]}))
        (tmp / "spec.md").write_text("# Task\n")
        db_path = tmp / "opencode.db"
        db = sqlite3.connect(db_path)
        db.execute("CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, time_created INTEGER, "
                   "tokens_input INTEGER, tokens_output INTEGER, tokens_reasoning INTEGER, "
                   "tokens_cache_read INTEGER, tokens_cache_write INTEGER, cost REAL, model TEXT)")
        db.commit()
        db.close()
        env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(home), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "OPENCODE_BIN": str(fake),
            "DISPATCH_RUNNER": str(ROOT / "adapters/opencode/runner.sh"),
            "DISPATCH_RUNNER_NAME": "opencode", "DISPATCH_RESUME": "1",
            "CAPABILITIES_FILE": str(ROOT / "adapters/opencode/capabilities.env"),
            "MODEL_REGISTRY": str(tmp / "registry.json"), "DB_PATH": str(db_path),
            "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
            "DISPATCH_SILENT_LIMIT": "900", "DISPATCH_TIMEOUT": "1800",
        }
        # Two lanes in two checkouts (each has its own repo lock) sharing one opencode.db,
        # started 1.5 s apart like bin/dispatch-fleet.py does (START_GAP).
        for lane, model in (("alpha", "fake/alpha"), ("beta", "fake/beta")):
            work = tmp / lane
            work.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=work, check=True)
            env["ORACFIT_WORKDIR"] = str(work)
            done = subprocess.run(["bash", str(DISPATCH), model, str(tmp / "spec.md"), "lane" + lane],
                                  cwd=work, env=env, capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                print("HARNESS: lane", lane, "was not accepted", done.stdout, done.stderr)
                return 2
            time.sleep(1.5)
        ledger = tmp / "ledger" / "ledger.jsonl"
        deadline = time.time() + 40
        rows = []
        while time.time() < deadline:
            rows = [json.loads(line) for line in ledger.read_text().splitlines()] if ledger.exists() else []
            if len(rows) == 2 and finalizers_gone(("lanealpha", "lanebeta")):
                break
            time.sleep(0.3)
        if len(rows) != 2:
            print("HARNESS: expected two ledger rows, got", len(rows))
            return 2
        # the session each run's own CLI reported in its log (the `result` event of the runner contract)
        own = {}
        for lane in ("alpha", "beta"):
            events = [json.loads(line) for line in (tmp / "logs" / f"dispatch-lane{lane}.log").read_text().splitlines()
                      if line.startswith("{")]
            own[lane] = next(event["session_id"] for event in events if event.get("type") == "result")
        row_b = next(row for row in rows if row["task_name"] == "lanebeta")
        if row_b["session_id"] == own["beta"] and row_b["model"]["id"] == "fake/beta":
            return 0
        print(f"BUG SHOWN: expected the ledger row of lane beta to name its own session {own['beta']} "
              f"(model fake/beta), got session_id={row_b['session_id']} model={row_b['model']['id']} "
              f"tokens_input={row_b['tokens_input']} — the session of lane alpha")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
