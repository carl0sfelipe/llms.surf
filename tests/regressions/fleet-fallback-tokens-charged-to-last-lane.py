#!/usr/bin/env python3
"""Proof for finding fallback-tokens-charged-to-last-lane.

An item that runs out of plan A (runner exit 2) and passes on fallback plan B is written to
results.jsonl with ONE lane (B) and the tokens of BOTH attempts. bin/fleet-report.py groups rows by
that lane, so plan B is charged the tokens plan A spent and plan A does not appear in the report.

The fleet runs offline with a fake opencode (same idea as tests/test-dispatch-fleet.sh): model
`fake/dry` reports 1000 output tokens and a rate limit, model `fake/spare` reports 1 token and
delivers.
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
REPORT = ROOT / "bin" / "fleet-report.py"

FAKE_OPENCODE = """#!/bin/bash
model=""
while [ $# -gt 0 ]; do [ "$1" = "--model" ] && model="$2"; shift; done
case "${model##*/}" in
  dry)
    echo '{"type":"step_finish","part":{"tokens":{"input":12,"output":1000,"reasoning":0,"cache":{"read":0}}}}'
    echo "dry 1000" >> "$FAKE_CALLS"
    echo "provider error: rate limit exceeded (HTTP 429) modelID=dry" >&2
    exit 1 ;;
  spare)
    echo '{"type":"step_finish","part":{"tokens":{"input":12,"output":1,"reasoning":0,"cache":{"read":0}}}}'
    echo "spare 1" >> "$FAKE_CALLS"
    echo "hello PINEAPPLE" > greeting.txt
    exit 0 ;;
esac
exit 1
"""

ORACLE = """#!/bin/bash
[ -f greeting.txt ] || { echo "oracle: greeting.txt is missing"; exit 1; }
grep -q PINEAPPLE greeting.txt || { echo "oracle: greeting.txt must contain the word PINEAPPLE"; exit 1; }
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

FLEET_JSON = """{"lanes": {"dry": {"model": "fake/dry", "fallback": "spare"}, "spare": {"model": "fake/spare"}},
 "items": [{"name": "thirsty", "spec": "specs/good.md", "workdir": "src", "lane": "dry", "attempts": 3}]}
"""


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
    tmp = Path(tempfile.mkdtemp(prefix="proof-fallback-tokens-"))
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
        env = {**os.environ,
               "PATH": f"{tmp / 'bin'}:{os.environ.get('PATH', '')}", "HOME": str(tmp / "home"),
               "FAKE_CALLS": str(tmp / "calls.log"), "LLMS_SURF_SECRETS": "/dev/null",
               "LOG_DIR": str(tmp / "logs"), "PID_DIR": str(tmp / "pids"), "LEDGER_DIR": str(tmp / "ledger"),
               "ORACFIT_NTFY_TOPIC": "", "DB_PATH": str(tmp / "no-opencode.db"),
               "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
               "ORACFIT_USAGE_OBS": str(tmp / "obs.jsonl"), "ORACFIT_USAGE_DB": str(tmp / "usage.db"),
               "RUN_CHECK_TIMEOUT": "3"}
        fleet = tmp / "proj" / "fleet.json"
        done = subprocess.run([sys.executable, "-B", str(FLEET), str(fleet)],
                              capture_output=True, text=True, timeout=120, env=env)
        summary = [line for line in done.stdout.splitlines() if line.startswith(("PASSED", "FAILED", "plans"))]
        print(f"dispatch-fleet.py exited with {done.returncode}; summary: {summary}")

        spent: dict[str, int] = {}
        for line in (tmp / "calls.log").read_text().splitlines():
            model, tokens = line.split()
            spent[model] = spent.get(model, 0) + int(tokens)
        results = tmp / "proj" / "fleet-out" / "results.jsonl"
        rows = [json.loads(line) for line in results.read_text().splitlines() if line.strip()]
        print(f"result row: {json.dumps({k: rows[-1].get(k) for k in ('name', 'passed', 'attempts', 'lane', 'tokens')})}")
        print(f"output tokens really spent per plan: {spent}")

        report = subprocess.run([sys.executable, "-B", str(REPORT), str(results), "--json"],
                                capture_output=True, text=True, timeout=60)
        lanes = {lane["lane"]: lane for lane in json.loads(report.stdout)["lanes"]}
        print(f"fleet-report.py lanes: {json.dumps(lanes)}")

        if lanes.get("dry", {}).get("output") != spent["dry"] or lanes["spare"]["output_per_pass"] != spent["spare"]:
            print("BUG SHOWN: expected plan dry charged with the 1000 output tokens it spent and plan spare "
                  "with its own 1, got the report charging spare 1001 tokens for the pass (out/pass=1001, "
                  "1st=0) and no lane dry at all")
            return 1
        print("OK: each plan is charged what it spent")
        return 0
    finally:
        settle(tmp)
        remove(tmp)


if __name__ == "__main__":
    sys.exit(main())
