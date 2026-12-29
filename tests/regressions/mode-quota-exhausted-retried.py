#!/usr/bin/env python3
# english-ok-begin: the proof writes a spec with the Portuguese heading the gate reads
"""Proof: bin/dispatch-mode.sh treats the runner's "quota exhausted" answer (exit 4) as a model
failure.

core/runner-contract.md: exit 2 = rate-limit, exit 3 = usage error, exit 4 = quota exhausted, and
"todo script em bin/ que invoca $DISPATCH_RUNNER deve propagar ou interpretar esses exit codes".
The attempt loop handles exit 3 (stop: "the next attempt would fail the same way") and exit 5,
but not exit 4. A model with no balance is called again on every attempt, the oracle is run each
time, its failure is injected as the model's "gap", and the run closes as an ordinary oracle
failure (status fail, oracle_exit 1) with no trace of the quota in the verdict.

Real chain, offline: bin/dispatch-mode.sh -> fake runner that answers the way
adapters/opencode/runner.sh does when the provider reports insufficient balance (stderr message,
exit 4). Exits 1 with BUG SHOWN while the defect exists, 0 once the exhausted quota stops the
attempts after the first answer.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
MODE = ROOT / "bin" / "dispatch-mode.sh"

SPEC = """# Hunt fixture

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Dados verificados
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oraculo
- comando: test -f greeting.txt && grep -q PINEAPPLE greeting.txt
- expected exit: 0
"""

MODE_YAML = """id: huntmode
version: "1"
stages:
  - role: run
    model_ref: fixture-model
    oracle: true
max_attempts: 3
on_fail: halt
"""

# The fake model: every call is refused by the provider for lack of balance (runner contract exit 4).
RUNNER = r"""#!/bin/bash
set -uo pipefail
wd="${ORACFIT_WORKDIR:-$PWD}"
echo "$1" >>"$wd/runner-calls.log"
echo "runner.sh (fake): SALDO/QUOTA esgotado - exit 4" >&2
exit 4
"""


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-quota-"))
    try:
        work = tmp / "work"
        (work / "core" / "modes").mkdir(parents=True)
        for d in ("home", "tmp", "usage", "uso"):
            (tmp / d).mkdir()
        (work / "README.md").write_text("one line\n")
        (work / "core" / "modes" / "huntmode.yaml").write_text(MODE_YAML)
        (tmp / "spec.md").write_text(SPEC)
        runner = tmp / "fake-runner.sh"
        runner.write_text(RUNNER)
        runner.chmod(0o755)
        env = {
            "PATH": os.environ["PATH"], "HOME": str(tmp / "home"), "LANG": "C.UTF-8",
            "TMPDIR": str(tmp / "tmp"), "ORACFIT_ROOT": str(ROOT), "ORACFIT_WORKDIR": str(work),
            "DISPATCH_RUNNER": str(runner), "DISPATCH_USAGE_FEEDBACK": "0",
            "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
        }
        done = subprocess.run(["bash", str(MODE), "huntmode", str(tmp / "spec.md"), "quota"],
                              cwd=str(work), env=env, capture_output=True, text=True, timeout=50)
        calls_path = work / "runner-calls.log"
        calls = len(calls_path.read_text().splitlines()) if calls_path.exists() else 0
        if calls == 0:
            print(f"HARNESS: the runner was never called: rc={done.returncode} {done.stderr[-400:]}")
            return 2
        if calls == 1:
            return 0
        events = [json.loads(l) for l in (work / ".dispatch/logs/events.jsonl").read_text().splitlines() if l.strip()]
        oracle_runs = [e for e in events if e["type"] == "oracle_result"]
        injected = [e for e in events if e["type"] == "gauntlet_feedback"]
        verdict = [l for l in done.stdout.splitlines() if l.startswith(("status:", "oracle_exit:", "attempts:"))]
        print(f"BUG SHOWN: expected the exhausted quota (runner exit 4) to stop the attempts after the "
              f"first answer (1 runner call), got {calls} runner calls, the oracle run {len(oracle_runs)} "
              f"times, {len(injected)} gauntlet feedback blocks blaming the oracle, verdict "
              f"{', '.join(verdict)}")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
