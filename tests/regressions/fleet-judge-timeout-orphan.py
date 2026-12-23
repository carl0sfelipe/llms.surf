#!/usr/bin/env python3
"""Proof for finding judge-timeout-orphan.

bin/dispatch-fleet.py judge() runs the oracle through run() (plain subprocess timeout). When the
oracle exceeds oracle_timeout, only `bash -c` is killed: the processes the oracle started stay
alive, and they are still there after dispatch-fleet.py has exited.

The fleet runs offline with a fake opencode (same idea as tests/test-dispatch-fleet.sh). The oracle
fails fast before the work exists (so the gate passes) and hangs once the work exists, standing in
for a test runner that never terminates.
"""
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

# After the work exists the oracle starts a long lived child and waits for it. Each run records the
# child pid and the first ancestor that is not a bash: "python3" when judge() started the run,
# "perl" when the background ledger finalizer started it (bin/ledger-finalize.sh -> run-check.sh
# -> with-timeout.sh). That second run is capped by RUN_CHECK_TIMEOUT and cleans after itself.
ORACLE = """#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
sleep 600 &
child=$!
p=$$; owner=""
for _ in 1 2 3 4 5 6 7 8; do
  c=$(ps -o comm= -p "$p" 2>/dev/null); [ -n "$c" ] || break
  case "$c" in bash*) ;; *) owner="$c"; break ;; esac
  p=$(ps -o ppid= -p "$p" | tr -d ' ')
done
echo "$child $$ $owner" >> "$ORPHAN_NOTE"
wait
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
 "items": [{"name": "hung", "spec": "specs/good.md", "workdir": "src", "lane": "good", "attempts": 1,
            "oracle_timeout": 2, "timeout": 60, "silent_limit": 30,
            "read_only": ["oracle.sh"]}]}
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def name_of(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True,
                              text=True).stdout.strip() or "?"


def read_runs(note: Path) -> list[tuple[int, int, str]]:
    rows = []
    if note.exists():
        for line in note.read_text().splitlines():
            parts = line.split()
            if len(parts) == 3:
                rows.append((int(parts[0]), int(parts[1]), parts[2]))
    return rows


def settle(tmp: Path, limit: float = 25.0) -> None:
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
    tmp = Path(tempfile.mkdtemp(prefix="proof-judge-orphan-"))
    recorded: set[int] = set()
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
        (tmp / "proj" / "fleet.json").write_text(FLEET_JSON)
        note = tmp / "oracle-runs.txt"
        env = {**os.environ,
               "PATH": f"{tmp / 'bin'}:{os.environ.get('PATH', '')}", "HOME": str(tmp / "home"),
               "ORPHAN_NOTE": str(note), "LLMS_SURF_SECRETS": "/dev/null",
               "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
               "ORACFIT_NTFY_TOPIC": "", "DB_PATH": str(tmp / "no-opencode.db"),
               "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
               "ORACFIT_USAGE_OBS": str(tmp / "obs.jsonl"), "ORACFIT_USAGE_DB": str(tmp / "usage.db"),
               "RUN_CHECK_TIMEOUT": "3"}
        done = subprocess.run([sys.executable, "-B", str(FLEET), str(tmp / "proj" / "fleet.json")],
                              capture_output=True, text=True, timeout=120, env=env)
        summary = done.stdout.strip().splitlines()[-1:] or ["<no summary>"]
        print(f"dispatch-fleet.py exited with {done.returncode}; summary: {summary[0]}")

        # Let the ledger finalizer run the oracle its own way and finish (it removes the .meta file).
        deadline = time.time() + 25
        while time.time() < deadline:
            rows = read_runs(note)
            for child, shell, _ in rows:
                recorded.update((child, shell))
            metas = list((tmp / "pids").glob("*.meta")) if (tmp / "pids").is_dir() else []
            if rows and not metas and not any(alive(c) for c, _, owner in rows if not owner.startswith("python")):
                break
            time.sleep(0.5)

        rows = read_runs(note)
        for child, shell, _ in rows:
            recorded.update((child, shell))
        judge_runs = [(c, s) for c, s, owner in rows if owner.startswith("python")]
        others = [(c, s) for c, s, owner in rows if not owner.startswith("python")]
        left = [c for c, s in judge_runs if alive(c)]
        print(f"oracle runs started by judge(): {len(judge_runs)}; started by the ledger finalizer: {len(others)}; "
              f"finalizer children still alive: {sum(alive(c) for c, s in others)}")
        if left:
            detail = ", ".join(f"`{name_of(c)}` (pid {c})" for c in left)
            print("BUG SHOWN: expected no oracle process left behind after dispatch-fleet.py exited, got "
                  f"{detail}, started by judge(), still running after the fleet exited")
            return 1
        print("OK: no oracle process survived the fleet")
        return 0
    finally:
        for pid in recorded:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        settle(tmp)
        remove(tmp)


if __name__ == "__main__":
    sys.exit(main())
