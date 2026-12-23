#!/usr/bin/env python3
# english-ok-begin: the proof writes a spec with the Portuguese heading the gate reads
"""Proof: bin/dispatch-mode.sh gives the human's inbox message to ONE attempt only.

The panel (bin/oracfit-panel-server.py) appends the human's message to
.dispatch/logs/inbox/<run_id>.jsonl while a run is alive. dispatch-mode.sh composes it into the
spec of the next attempt and then truncates the inbox (`: >"$inbox_file"`). The attempts after
it are fresh sessions by design, and their specs no longer carry the message: whatever the
human asked for is forgotten as soon as one later attempt fails the oracle.

Real chain, offline: bin/dispatch-mode.sh -> fake runner (records the spec of every attempt and,
during attempt 1, appends a message the way the panel does) -> the spec oracle, which fails
every time. Exits 1 with BUG SHOWN while the defect exists, 0 once every attempt after the
message arrived carries it.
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

# The fake model: keeps a copy of the spec of each attempt; during attempt 1 the human sends a
# message through the panel's queue; the model does no work, so the oracle fails every time.
RUNNER = r"""#!/bin/bash
set -uo pipefail
wd="${ORACFIT_WORKDIR:-$PWD}"
n="$(( $(ls "$wd"/spec-seen-* 2>/dev/null | wc -l) + 1 ))"
cp "$2" "$wd/spec-seen-$n.md"
if [ "$n" -eq 1 ]; then
  printf '%s\n' '{"ts": 1, "text": "HUMAN MESSAGE: use the word BANANA, never PINEAPPLE", "interrupt": false}' \
    >>"$wd/.dispatch/logs/inbox/$ORACFIT_RUN_ID.jsonl"
fi
exit 0
"""


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="hunt-human-msg-"))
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
        done = subprocess.run(["bash", str(MODE), "huntmode", str(tmp / "spec.md"), "human-msg"],
                              cwd=str(work), env=env, capture_output=True, text=True, timeout=50)
        seen = sorted(work.glob("spec-seen-*.md"), key=lambda p: int(p.stem.split("-")[-1]))
        if len(seen) < 3:
            print(f"HARNESS: expected 3 attempts, got {len(seen)}: rc={done.returncode} {done.stderr[-400:]}")
            return 2
        events = [json.loads(l) for l in (work / ".dispatch/logs/events.jsonl").read_text().splitlines() if l.strip()]
        consumed = [e for e in events if e["type"] == "message_consumed"]
        if not consumed:
            print(f"HARNESS: the message was never consumed: {done.stderr[-400:]}")
            return 2
        first = int(consumed[0]["attempt"])
        later = [p for p in seen if int(p.stem.split("-")[-1]) > first]
        missing = [p.name for p in later if "HUMAN MESSAGE" not in p.read_text()]
        if not missing:
            return 0
        print(f"BUG SHOWN: expected the human message (consumed by attempt {first}) to reach the "
              f"{len(later)} later attempt(s) of the same run, got it missing from {', '.join(missing)} "
              f"(fresh sessions that never saw the instruction)")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

# english-ok-end
