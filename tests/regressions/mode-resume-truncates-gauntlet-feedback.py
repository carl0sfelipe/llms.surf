#!/usr/bin/env python3
# english-ok-begin: the proof writes a spec with the Portuguese heading the gate reads
"""Proof: bin/dispatch-mode.sh --resume-run-id truncates the gauntlet feedback of the run it
resumes.

The gauntlet files live under .dispatch/logs/inbox/<run_id>.gauntlet/ and a resume reuses the
run_id, so `: >"$gauntlet_accum"` and `: >"$gauntlet_gotcha"` wipe every oracle gap the
original run learned. The owner-question flow prints "resume: oracfit resume <run_id> ..." and
is the main user of this path: after the answer, the model (a fresh session from attempt 2 on)
no longer sees why the earlier attempts were rejected and repeats them.

Real chain, offline: bin/dispatch-mode.sh (fails twice, learns one gap) -> `bin/oracfit resume
<run_id> "<answer>"`, which is what the runtime itself tells the owner to run -> the spec the
resumed attempt 1 receives. Exits 1 with BUG SHOWN while the defect exists, 0 once the feedback
written before the resume reaches the resumed attempts.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
MODE = ROOT / "bin" / "dispatch-mode.sh"
ORACFIT = ROOT / "bin" / "oracfit"

SPEC = """# Hunt fixture

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Dados verificados
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oraculo
- comando: test -f greeting.txt && grep -q PINEAPPLE greeting.txt || { echo "GAPMarker: greeting.txt does not hold PINEAPPLE"; exit 1; }
- expected exit: 0
"""

MODE_YAML = """id: huntmode
version: "1"
stages:
  - role: run
    model_ref: fixture-model
    oracle: true
max_attempts: 2
on_fail: halt
"""

# The fake model: keeps a copy of the spec of each attempt and does no work (the oracle fails).
RUNNER = r"""#!/bin/bash
set -uo pipefail
wd="${ORACFIT_WORKDIR:-$PWD}"
n="$(( $(ls "$wd"/spec-seen-* 2>/dev/null | wc -l) + 1 ))"
cp "$2" "$wd/spec-seen-$n.md"
exit 0
"""


def blocks(path):
    return path.read_text().count("Single biggest remaining gap:")


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-resume-feedback-"))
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
        first = subprocess.run(["bash", str(MODE), "huntmode", str(tmp / "spec.md"), "resume-feedback"],
                               cwd=str(work), env=env, capture_output=True, text=True, timeout=50)
        found = re.search(r"^run_id: (\S+)$", first.stdout, re.M)
        seen = sorted(work.glob("spec-seen-*.md"), key=lambda p: int(p.stem.split("-")[-1]))
        if not found or len(seen) != 2:
            print(f"HARNESS: the original run did not run 2 attempts: rc={first.returncode} {first.stderr[-400:]}")
            return 2
        run_id = found.group(1)
        accum = work / ".dispatch" / "logs" / "inbox" / f"{run_id}.gauntlet" / "feedback.md"
        learned = blocks(accum)
        if learned != 1 or blocks(seen[1]) != 1:
            print(f"HARNESS: the original run did not learn one gap: accum blocks={learned} "
                  f"attempt-2 spec blocks={blocks(seen[1])}")
            return 2
        # The owner answers, exactly the command the runtime prints on the owner-question channel.
        resumed = subprocess.run(["bash", str(ORACFIT), "resume", run_id, "the answer of the owner"],
                                 cwd=str(work), env=env, capture_output=True, text=True, timeout=50)
        first_spec = work / "spec-seen-3.md"
        if not first_spec.exists():
            print(f"HARNESS: the resumed run never called the model: rc={resumed.returncode} "
                  f"{resumed.stderr[-400:]}")
            return 2
        got = blocks(first_spec)
        if got >= 1:
            return 0
        print(f"BUG SHOWN: expected the first attempt after `oracfit resume {run_id}` to carry the "
              f"{learned} gap(s) the original run learned, got {got} in its spec and feedback.md "
              f"truncated to {blocks(accum)} block(s)")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
