#!/usr/bin/env python3
# english-ok-begin: the proof writes a spec with the Portuguese heading the gate reads
"""Proof: bin/dispatch-mode.sh reads max_attempts with grep+awk, so a mode the loader accepts
(`max_attempts: "3"`, the way the shipped modes quote `version: "1"`; or `max_attempts: 3.0`)
never runs an attempt and is closed as a failure.

`lib-oracfit-mode-loader.py validate` does not type-check max_attempts, the value reaches
`[ "$attempt" -lt "$max_attempts" ]` with the quotes, bash refuses the comparison, the while
loop never starts, and the run writes a ledger row status=fail attempts=0 and exits 1 with no
word about the mode.

Real chain, offline: bin/dispatch-mode.sh -> fake runner (would finish the job on the first
call). Exits 1 with BUG SHOWN while the defect exists, 0 once such a mode either runs its
attempts or is refused at validation with a message that names max_attempts.
"""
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

RUNNER = r"""#!/bin/bash
set -uo pipefail
wd="${ORACFIT_WORKDIR:-$PWD}"
echo "$1" >>"$wd/runner-calls.log"
printf 'hello PINEAPPLE\n' >"$wd/greeting.txt"
exit 0
"""

CASES = [('max_attempts: "3"', "quoted"), ("max_attempts: 3.0", "float")]


def run_case(tmp, value, label):
    work = tmp / label
    (work / "core" / "modes").mkdir(parents=True)
    (work / "README.md").write_text("one line\n")
    (work / "core" / "modes" / "huntmode.yaml").write_text(
        'id: huntmode\nversion: "1"\nstages:\n  - role: run\n    model_ref: fixture-model\n'
        "    oracle: true\n%s\non_fail: halt\n" % value)
    (tmp / f"spec-{label}.md").write_text(SPEC)
    env = {
        "PATH": os.environ["PATH"], "HOME": str(tmp / "home"), "LANG": "C.UTF-8",
        "TMPDIR": str(tmp / "tmp"), "ORACFIT_ROOT": str(ROOT), "ORACFIT_WORKDIR": str(work),
        "DISPATCH_RUNNER": str(tmp / "fake-runner.sh"), "DISPATCH_USAGE_FEEDBACK": "0",
        "ORACFIT_USAGE_DIR": str(tmp / "usage"), "ORACFIT_USO_DIR": str(tmp / "uso"),
        "ORACFIT_USAGE_OBS": str(tmp / "observations.jsonl"), "ORACFIT_NTFY_TOPIC": "",
    }
    done = subprocess.run(["bash", str(MODE), "huntmode", str(tmp / f"spec-{label}.md"), label],
                          cwd=str(work), env=env, capture_output=True, text=True, timeout=50)
    calls = len((work / "runner-calls.log").read_text().splitlines()) if (work / "runner-calls.log").exists() else 0
    return done, calls


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-max-attempts-"))
    try:
        for d in ("home", "tmp", "usage", "uso"):
            (tmp / d).mkdir()
        runner = tmp / "fake-runner.sh"
        runner.write_text(RUNNER)
        runner.chmod(0o755)
        for value, label in CASES:
            done, calls = run_case(tmp, value, label)
            out = done.stdout + done.stderr
            if done.returncode == 0 and calls >= 1 and "status: pass" in done.stdout:
                continue  # the value was read as a number and the run worked
            if done.returncode == 2 and calls == 0 and "max_attempts" in out:
                continue  # the mode was refused where the author edits it
            verdict = [l for l in done.stdout.splitlines()
                       if l.startswith(("status:", "attempts:", "oracle_exit:"))]
            complaint = [l for l in done.stderr.splitlines() if "integer" in l]
            print(f"BUG SHOWN: expected a mode with `{value}` to run its attempts or be refused by "
                  f"validation naming max_attempts, got loader OK, runner_calls={calls}, exit "
                  f"{done.returncode}, {', '.join(verdict) or 'no verdict'}, stderr: "
                  f"{complaint[0].split(': ', 1)[-1] if complaint else 'nothing'}")
            return 1
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
