#!/usr/bin/env python3
"""Proof for finding judge-races-the-ledger-finalizer-oracle-run.

Right after the runner of an attempt ends, the oracle of the item runs TWICE in the same work copy:

  - once by bin/dispatch-fleet.py judge(), to decide the item;
  - once by bin/ledger-finalize.sh, the background finalizer that bin/dispatch.sh always starts
    (it runs the oracle again for the ledger, polling the runner pid every 3 s).

Nothing orders the two. With an oracle that takes a few seconds and cannot run twice in the same
folder at once (fixed port, build directory, database file, lock...), one of the two runs fails.

The fleet runs offline with a fake opencode (same idea as tests/test-dispatch-fleet.sh). The
oracle takes a folder lock for 4 s with mkdir and refuses to run when the lock is taken.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLEET = ROOT / "bin" / "dispatch-fleet.py"

FAKE_OPENCODE = """#!/bin/bash
echo '{"type":"step_finish","part":{"tokens":{"input":12,"output":7,"reasoning":0,"cache":{"read":0}}}}'
echo "hello PINEAPPLE" > greeting.txt
"""

# owner = first ancestor that is not a bash: a python process when judge() started the run, "perl" when the
# ledger finalizer did (ledger-finalize.sh -> run-check.sh -> with-timeout.sh).
ORACLE = """#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
p=$$; owner=""
for _ in 1 2 3 4 5 6 7 8; do
  c=$(ps -o comm= -p "$p" 2>/dev/null); [ -n "$c" ] || break
  case "$c" in bash*) ;; *) owner="$c"; break ;; esac
  p=$(ps -o ppid= -p "$p" | tr -d ' ')
done
mkdir .oracle-busy 2>/dev/null || {
  echo "oracle: another oracle run is already active in this folder"
  echo "$owner busy" >> "$ORACLE_RUNS"
  exit 1
}
trap 'rmdir .oracle-busy' EXIT
echo "$owner started $(date +%s.%N)" >> "$ORACLE_RUNS"
sleep 4
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
echo "$owner finished" >> "$ORACLE_RUNS"
exit 0
"""

SPEC = """# Greeting

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oracle
- command: bash oracle.sh
- expected exit: 0
"""

FLEET_JSON = """{"lanes": {"good": {"model": "fake/good"}},
 "items": [{"name": "race", "spec": "specs/good.md", "workdir": "src", "lane": "good", "attempts": 3,
            "read_only": ["oracle.sh"]}]}
"""


def settle(tmp: Path, limit: float = 30.0) -> None:
    """Wait for the background ledger finalizer: it removes its .meta file when it is done writing."""
    pids = tmp / "pids"
    deadline = time.time() + limit
    while time.time() < deadline and pids.is_dir() and list(pids.glob("*.meta")):
        time.sleep(0.3)


def remove(tmp: Path) -> None:
    for _ in range(20):
        shutil.rmtree(tmp, ignore_errors=True)
        if not tmp.exists():
            return
        time.sleep(0.5)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-judge-race-"))
    try:
        (tmp / "bin").mkdir()
        (tmp / "proj" / "src").mkdir(parents=True)
        (tmp / "proj" / "specs").mkdir()
        (tmp / "home").mkdir()
        fake = tmp / "bin" / "opencode"
        fake.write_text(FAKE_OPENCODE)
        fake.chmod(0o755)
        (tmp / "proj" / "src" / "README.md").write_text("one line\n")
        (tmp / "proj" / "src" / "oracle.sh").write_text(ORACLE)
        (tmp / "proj" / "specs" / "good.md").write_text(SPEC)
        runs = tmp / "oracle-runs.txt"
        (tmp / "proj" / "fleet.json").write_text(FLEET_JSON)
        env = {**os.environ,
               "PATH": f"{tmp / 'bin'}:{os.environ.get('PATH', '')}", "HOME": str(tmp / "home"),
               "ORACLE_RUNS": str(runs), "LLMS_SURF_SECRETS": "/dev/null",
               "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
               "ORACFIT_NTFY_TOPIC": "", "DB_PATH": str(tmp / "no-opencode.db"),
               "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
               "ORACFIT_USAGE_OBS": str(tmp / "obs.jsonl"), "ORACFIT_USAGE_DB": str(tmp / "usage.db"),
               "RUN_CHECK_TIMEOUT": "60"}
        done = subprocess.run([sys.executable, "-B", str(FLEET), str(tmp / "proj" / "fleet.json")],
                              capture_output=True, text=True, timeout=150, env=env)
        summary = [line for line in done.stdout.splitlines() if line.startswith(("PASSED", "FAILED"))]
        print(f"dispatch-fleet.py exited with {done.returncode}; summary: {summary}")

        busy = []
        lines = runs.read_text().splitlines() if runs.exists() else []
        for line in lines:
            print(f"oracle run: {line}")
            owner, outcome = line.split()[:2]
            if outcome == "busy":
                busy.append(owner)
        ledger = tmp / "ledger" / "ledger.jsonl"
        oracle_status = []
        if ledger.exists():
            oracle_status = [json.loads(line).get("oracle_status") for line in ledger.read_text().splitlines() if line.strip()]
        print(f"oracle_status written to the ledger by the finalizer: {oracle_status}")

        if busy:
            verdict = " ".join(summary).strip()
            if busy[0].startswith("python"):
                got = (f"the oracle run started by judge() refused with \"another oracle run is already active\" "
                       f"because ledger-finalize.sh was running the same oracle; fleet summary: {verdict}")
            else:
                got = (f"the oracle run started by ledger-finalize.sh refused with \"another oracle run is already "
                       f"active\" while judge() ran the same oracle; the ledger says oracle_status="
                       f"{', '.join(map(str, oracle_status))} for the attempt the fleet reports as: {verdict}")
            print("BUG SHOWN: expected the oracle of an attempt to run once, with the ledger and the fleet "
                  "agreeing on its result, got " + got)
            return 1
        print("OK: the oracle runs never collide")
        return 0
    finally:
        settle(tmp)
        remove(tmp)


if __name__ == "__main__":
    sys.exit(main())
