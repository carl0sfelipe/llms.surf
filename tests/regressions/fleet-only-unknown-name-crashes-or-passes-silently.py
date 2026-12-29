#!/usr/bin/env python3
"""Proof for finding only-unknown-name-crashes-or-passes-silently.

`bin/dispatch-fleet.py fleet.json --only NAME` with a NAME that matches no item filters the item
list down to nothing without any message. Then:
  - with --gate-only it prints nothing and exits 0, as if every gate had passed;
  - without --gate-only it crashes on items[0] with IndexError and exits 1, the code that means
    "some item failed".
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FLEET = ROOT / "bin" / "dispatch-fleet.py"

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

ORACLE = """#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
exit 0
"""

FLEET_JSON = """{"lanes": {"good": {"model": "fake/good"}},
 "items": [{"name": "plain", "spec": "specs/good.md", "workdir": "src", "lane": "good", "attempts": 1}]}
"""


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-only-unknown-"))
    try:
        (tmp / "proj" / "src").mkdir(parents=True)
        (tmp / "proj" / "specs").mkdir()
        (tmp / "home").mkdir()
        (tmp / "proj" / "src" / "README.md").write_text("one line\n")
        (tmp / "proj" / "src" / "oracle.sh").write_text(ORACLE)
        (tmp / "proj" / "specs" / "good.md").write_text(SPEC)
        fleet = tmp / "proj" / "fleet.json"
        fleet.write_text(FLEET_JSON)
        env = {**os.environ, "HOME": str(tmp / "home"), "LLMS_SURF_SECRETS": "/dev/null",
               "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
               "ORACFIT_NTFY_TOPIC": "", "DB_PATH": str(tmp / "no-opencode.db"),
               "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
               "ORACFIT_USAGE_OBS": str(tmp / "obs.jsonl"), "ORACFIT_USAGE_DB": str(tmp / "usage.db")}
        control = subprocess.run([sys.executable, "-B", str(FLEET), str(fleet), "--only", "plain", "--gate-only"],
                                 capture_output=True, text=True, timeout=120, env=env)
        gate = subprocess.run([sys.executable, "-B", str(FLEET), str(fleet), "--only", "plian", "--gate-only"],
                              capture_output=True, text=True, timeout=120, env=env)
        run = subprocess.run([sys.executable, "-B", str(FLEET), str(fleet), "--only", "plian"],
                             capture_output=True, text=True, timeout=120, env=env)
        last = run.stderr.strip().splitlines()[-1:] or ["<no stderr>"]
        print(f"--only plain --gate-only (control): exit {control.returncode}, output: {control.stdout.strip()!r}")
        print(f"--only plian --gate-only (typo):    exit {gate.returncode}, output: {gate.stdout.strip()!r}, "
              f"stderr: {gate.stderr.strip()!r}")
        print(f"--only plian (typo):                 exit {run.returncode}, last stderr line: {last[0]}")

        silent_ok = gate.returncode == 0 and not gate.stdout.strip() and not gate.stderr.strip()
        crash = run.returncode == 1 and "IndexError" in run.stderr
        if control.returncode == 0 and (silent_ok or crash):
            parts = []
            if silent_ok:
                parts.append("--gate-only prints nothing and exits 0")
            if crash:
                parts.append("the plain run dies with IndexError and exits 1")
            print("BUG SHOWN: expected exit 3 and a message saying no item is named plian, got: "
                  + "; ".join(parts))
            return 1
        print("OK: an unknown --only name is refused")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
