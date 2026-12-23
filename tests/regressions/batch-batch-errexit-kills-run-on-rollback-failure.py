#!/usr/bin/env python3
"""Proof: bin/dispatch-batch.sh — `set -e` is switched on after the first dispatch (line after
ESC_EXIT=${PIPESTATUS[0]}) and never switched off again, so from then on any failing command
inside the loop kills the whole batch without the summary, without the ledger line and without
running the remaining items. The clearest victim is rollback(): when `git reset --hard` fails,
git's own exit status (128) becomes the batch's exit status and the script dies mid-loop.

Scenarios (two items, each in its own workdir, a fake opencode that never satisfies the oracle):
  A. item 1's workdir holds a stale .git/index.lock (left by a killed git process):
     the rollback of the failed item 1 cannot run.
  B. item 1's workdir is a git repo without a first commit (--allow-dirty): the gate accepts
     it, the checkpoint has no HEAD, so the rollback of the failed item 1 cannot run.

Expected in both: the batch keeps its contract — item 2 is dispatched, the summary is printed,
the run is written to batch-ledger.jsonl, exit 1. Runs the real dispatch-batch.sh offline;
everything stays in a temp folder. Exit 1 with one BUG SHOWN line when a run dies silently.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BATCH = REPO / "bin" / "dispatch-batch.sh"

SPEC = """# Greeting

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oracle
- command: grep -q PINEAPPLE greeting.txt
- expected exit: 0
"""

FAKE_OPENCODE = r"""#!/bin/bash
model=""; prompt=""
while [ $# -gt 0 ]; do
  [ "$1" = "--model" ] && model="$2"
  prompt="$1"
  shift
done
grep -q "SPEC SUMMARY:" <<<"$prompt" && exit 0
echo "builder $PWD" >> "$FAKE_CALLS"
echo "hello" > greeting.txt
exit 0
"""


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t",
                    *args], check=True, capture_output=True)


def one_run(root: Path, scenario: str) -> dict:
    run = root / scenario
    for d in ("bin", "home", "logs", "usage", "uso", "obs", "specs"):
        (run / d).mkdir(parents=True)
    fake = run / "bin" / "opencode"
    fake.write_text(FAKE_OPENCODE)
    fake.chmod(0o755)
    calls = run / "calls.log"
    calls.write_text("")
    spec = run / "specs" / "good.md"
    spec.write_text(SPEC)

    first = run / "first"
    first.mkdir()
    git(first, "init", "-q", str(first))
    (first / "README.md").write_text("one line\n")
    extra = []
    if scenario == "stale-lock":
        git(first, "add", ".")
        git(first, "commit", "-qm", "init")
        (first / ".git" / "index.lock").write_text("")
    else:
        (first / "user-notes.txt").write_text("uncommitted work of the user\n")
        extra = ["--allow-dirty"]
    second = run / "second"
    second.mkdir()
    git(second, "init", "-q", str(second))
    (second / "README.md").write_text("one line\n")
    git(second, "add", ".")
    git(second, "commit", "-qm", "init")

    batch_file = run / "batch.txt"
    batch_file.write_text(f"{spec}|item-1|{first}\n{spec}|item-2|{second}\n")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("DISPATCH_", "ORACFIT_"))}
    env.update({
        "PATH": f"{run / 'bin'}:{os.environ['PATH']}",
        "HOME": str(run / "home"),
        "TMPDIR": str(run),
        "FAKE_CALLS": str(calls),
        "LOG_DIR": str(run / "logs"),
        "ORACFIT_USAGE_DIR": str(run / "usage"),
        "ORACFIT_USO_DIR": str(run / "uso"),
        "ORACFIT_USAGE_OBS": str(run / "obs" / "observations.jsonl"),
        "ORACFIT_NTFY_TOPIC": "",
    })
    proc = subprocess.run(["bash", str(BATCH), str(batch_file), *extra], env=env,
                          capture_output=True, text=True, timeout=25, errors="replace")
    ledger = run / "logs" / "batch-ledger.jsonl"
    built = [l.split("builder ", 1)[1] for l in calls.read_text().splitlines()
             if l.startswith("builder ")]
    return {
        "rc": proc.returncode,
        "item2_dispatched": str(second) in built,
        # english-ok-begin: column header of the summary table, the script's own pt-BR wording
        "summary": "item                   resultado" in proc.stdout,
        # english-ok-end
        "ledger": ledger.is_file() and bool(ledger.read_text().strip()),
        "last_line": ([l.strip() for l in proc.stdout.splitlines() if l.strip()] or [""])[-1],
        "err_tail": proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "",
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="batch-errexit-"))
    try:
        results = {s: one_run(tmp, s) for s in ("stale-lock", "no-first-commit")}
        dead = {s: r for s, r in results.items()
                if not (r["ledger"] and r["rc"] in (0, 1))}
        if not dead:
            return 0
        parts = [f"{s}: exit={r['rc']}, item 2 dispatched={r['item2_dispatched']}, "
                 f"summary={r['summary']}, ledger line={r['ledger']}; last line printed: "
                 f"'{r['last_line']}'" for s, r in dead.items()]
        print("BUG SHOWN: expected the batch to record the run (summary, ledger line) and go on "
              "to item 2 with exit 1, got a silent death — " + " | ".join(parts))
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
