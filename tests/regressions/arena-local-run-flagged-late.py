#!/usr/bin/env python3
"""Proof for finding local-run-flagged-late.

What goes wrong for the user (bin/arena_orchestrator.py, run_local_track): a `local`
track that is STARTED before its deadline, by a runner that finishes after the
deadline, is flagged late. docs/arena.md says the arrival time of a run-track is
"the start of the run"; the code reads the clock only after the command ended.
So a correct answer from an on-time local run "can neither win nor enter the
salvage queue": close ends in `salvage` with nothing left to salvage, and a
weaker answer from another track takes the tournament.

The tournament runs offline through the real CLI in a temporary folder: the local
runner sleeps past the deadline, then copies a passing answer to {answer}.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "bin" / "arena_orchestrator.py"
GOOD = "=== FILE: src/example.ts ===\nexport const newName = 1;\n=== END ==="
DEADLINE_S = 4
RUN_S = 6


def run_cli(tmp: Path, *args: str) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, "-B", str(CLI), "--arena-dir", str(tmp / "arena"),
                           "--telemetry-dir", str(tmp / "telemetry"), *args],
                          capture_output=True, text=True, timeout=60)
    try:
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return proc.returncode, {"raw": (proc.stdout + proc.stderr)[-400:]}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-local-late-"))
    try:
        (tmp / "repo" / "src").mkdir(parents=True)
        (tmp / "repo" / "src/example.ts").write_text("export const oldName = 1;\n")
        (tmp / "tf").mkdir()
        (tmp / "answer.txt").write_text(GOOD)
        (tmp / "tf/spec.json").write_text(json.dumps({
            "id": "rename", "task_class": "MECANICO_TRANSFORM",
            "backend_contract": {"files": ["src/example.ts"]},
            "oracle": {"command": "grep -q newName src/example.ts"}}))
        command = f"sleep {RUN_S}; cp '{tmp / 'answer.txt'}' {{answer}}"
        (tmp / "tf/t1.json").write_text(json.dumps({"id": "t1", "spec": "spec.json", "workdir": "../repo", "tracks": [
            {"name": "local", "kind": "local", "command": command, "deadline": f"+{DEADLINE_S}s"},
            {"name": "human", "kind": "human", "deadline": f"+{DEADLINE_S}s"}]}))

        code, out = run_cli(tmp, "open", str(tmp / "tf/t1.json"))
        if code or out.get("event") != "arena_tournament_opened":
            print(f"open failed: exit {code}: {out}")
            return 2
        deadline = next(tr["deadline_epoch"] for tr in out["tracks"] if tr["name"] == "local")
        started = time.time()
        code, out = run_cli(tmp, "run-track", "t1", "local")
        print(f"run-track started {deadline - started:.1f} s before the deadline, "
              f"runner took {RUN_S} s; exit {code}, event {out.get('event')}")
        entrant = (out.get("entrants") or [{}])[0]
        print(f"local answer: oracle_pass={entrant.get('oracle_pass')} late={entrant.get('late')}")
        code, closed = run_cli(tmp, "close", "t1")
        print(f"close: exit {code}, status {closed.get('status')}, winner {closed.get('winner_label')!r}, "
              f"salvage_queue {closed.get('salvage_queue')}")

        if started >= deadline:
            print(f"INCONCLUSIVE: the run started after the deadline ({deadline - started:.1f} s)")
            return 2
        if entrant.get("late") or closed.get("status") != "decided" or closed.get("winner_label") != "A":
            print(f"BUG SHOWN: expected the local run started {deadline - started:.1f} s before the deadline to count "
                  f"as on time and to win at close (late=false, status decided, winner A), got late="
                  f"{entrant.get('late')} and close -> status {closed.get('status')} with winner "
                  f"{closed.get('winner_label')!r}: the on-time answer can neither win nor be salvaged")
            return 1
        print("OK: a local run started before the deadline is on time and wins")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
