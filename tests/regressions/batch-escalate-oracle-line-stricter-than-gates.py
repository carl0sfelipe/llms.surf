#!/usr/bin/env python3
"""Proof: bin/dispatch-escalate.sh — the oracle line is read with `grep -iE '^- (comando|command):'`
(one dash, one space), while the gates that approve the same spec accept any bullet and any
spacing: check-spec.sh uses `^[-*][[:space:]]*(comando|command):` and check-oracle.py uses
`^[-*]\\s*(?:comando|command):`. A spec with `* command:` (or `-  command:`) passes every gate,
the batch announces the item as gate-approved (spec OK, oracle fails as it should), and then
every item dies with exit 3: the escalate says the spec has no oracle line and tells the user
to run check-spec.sh, the very gate that just approved the spec. The batch rolls each item
back and records it as failed.

Scenario: bin/dispatch-batch.sh with two items whose specs use the two accepted spellings; a
fake opencode in PATH would satisfy the oracle on the first attempt. Expected: both items reach
the model and pass. Runs the real dispatch-batch.sh offline; everything stays in a temp folder.
Exit 1 with one BUG SHOWN line when the gate-approved items never reach the model.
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
prompt=""
while [ $# -gt 0 ]; do
  prompt="$1"
  shift
done
grep -q "SPEC SUMMARY:" <<<"$prompt" && exit 0
echo "builder $PWD" >> "$FAKE_CALLS"
echo "hello PINEAPPLE" > greeting.txt
exit 0
"""


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t",
                    *args], check=True, capture_output=True)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="escalate-oracle-line-"))
    try:
        for d in ("bin", "home", "logs", "usage", "uso", "obs", "specs"):
            (tmp / d).mkdir(parents=True)
        fake = tmp / "bin" / "opencode"
        fake.write_text(FAKE_OPENCODE)
        fake.chmod(0o755)
        calls = tmp / "calls.log"
        calls.write_text("")

        # Two spellings the gates accept: a star bullet, and a dash followed by two spaces.
        variants = {"star-bullet": "* command: grep -q PINEAPPLE greeting.txt",
                    "two-spaces": "-  command: grep -q PINEAPPLE greeting.txt"}
        rows = []
        for name, oracle_line in variants.items():
            work = tmp / name
            work.mkdir()
            git(work, "init", "-q", str(work))
            (work / "README.md").write_text("one line\n")
            git(work, "add", ".")
            git(work, "commit", "-qm", "init")
            spec = tmp / "specs" / f"{name}.md"
            spec.write_text(SPEC.replace("- command:", oracle_line))
            rows.append(f"{spec}|{name}|{work}")
        batch_file = tmp / "batch.txt"
        batch_file.write_text("\n".join(rows) + "\n")

        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DISPATCH_", "ORACFIT_"))}
        env.update({
            "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp / "home"),
            "TMPDIR": str(tmp),
            "FAKE_CALLS": str(calls),
            "LOG_DIR": str(tmp / "logs"),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"),
            "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "obs" / "observations.jsonl"),
            "ORACFIT_NTFY_TOPIC": "",
        })
        proc = subprocess.run(["bash", str(BATCH), str(batch_file)], env=env,
                              capture_output=True, text=True, timeout=25, errors="replace")
        out = proc.stdout
        approved = sum(1 for l in out.splitlines() if l.strip().startswith("✅") and "spec OK" in l)
        built = [l.split("builder ", 1)[1] for l in calls.read_text().splitlines()
                 if l.startswith("builder ")]
        reached = sum(1 for name in variants if str(tmp / name) in built)
        if approved == len(variants) and reached == len(variants):
            return 0
        # english-ok-begin: the refusal is the script's own pt-BR wording
        refused = sum(1 for l in out.splitlines() if "spec sem oráculo" in l)
        # english-ok-end
        print(f"BUG SHOWN: expected the {approved} items approved by the batch gate to reach the "
              f"model, got {reached} of {len(variants)} dispatched and {refused} x 'spec sem "
              # english-ok-begin: quotes the script's own pt-BR refusal
              f"oráculo (linha \"- comando:\"). Use check-spec.sh.' (batch exit {proc.returncode})")
              # english-ok-end
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
