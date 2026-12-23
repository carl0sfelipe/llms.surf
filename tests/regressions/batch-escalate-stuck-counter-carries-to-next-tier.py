#!/usr/bin/env python3
"""Proof: bin/dispatch-escalate.sh — the stuck detector (CONSECUTIVE_SIMILAR / PREV_SIG) is not
reset when the tier changes, so a brand-new tier is declared TRAVADO on its first failure.

Scenario: silent oracle (the common case: `grep -q`, exit 1, no output), mode 2, default
max_per_tier=3, a fake opencode in PATH that never satisfies the oracle. Each tier is entitled
to max_per_tier builder attempts; the script itself resets CONSECUTIVE_SAME_GAP and PREV_GAP
at every new tier, but not the similarity counter.

Runs the real dispatch-escalate.sh offline (no model, no network); everything stays in a temp folder.
Exit 1 with one BUG SHOWN line when the second tier gets fewer attempts than max_per_tier.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ESCALATE = REPO / "bin" / "dispatch-escalate.sh"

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

# The builder always delivers the wrong word. The critic answers a DIFFERENT gap every time, so
# tier 1 is never cut by the same-gap rule and uses its whole attempt budget.
FAKE_OPENCODE = r"""#!/bin/bash
model=""; prompt=""
while [ $# -gt 0 ]; do
  [ "$1" = "--model" ] && model="$2"
  prompt="$1"
  shift
done
if grep -q "SPEC SUMMARY:" <<<"$prompt"; then
  n=$(( $(grep -c "^critic " "$FAKE_CALLS") + 1 ))
  echo "critic $n" >> "$FAKE_CALLS"
  echo "{\"biggest_gap\":\"gap number $n\",\"must_fix\":[\"fix $n\"],\"pick\":\"oracle\"}"
  exit 0
fi
echo "builder $model" >> "$FAKE_CALLS"
echo "hello" > greeting.txt
exit 0
"""


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                    *args], check=True, capture_output=True)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="escalate-tier-carry-"))
    try:
        for d in ("bin", "home", "logs", "usage", "uso", "obs", "specs"):
            (tmp / d).mkdir(parents=True)
        fake = tmp / "bin" / "opencode"
        fake.write_text(FAKE_OPENCODE)
        fake.chmod(0o755)
        calls = tmp / "calls.log"
        calls.write_text("")

        work = tmp / "work"
        work.mkdir()
        git(work, "init", "-q", str(work))
        (work / "README.md").write_text("one line\n")
        git(work, "add", ".")
        git(work, "commit", "-qm", "init")
        spec = tmp / "specs" / "good.md"
        spec.write_text(SPEC)

        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("DISPATCH_", "ORACFIT_"))}
        env.update({
            "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp / "home"),
            "FAKE_CALLS": str(calls),
            "LOG_DIR": str(tmp / "logs"),
            "ORACFIT_USAGE_DIR": str(tmp / "usage"),
            "ORACFIT_USO_DIR": str(tmp / "uso"),
            "ORACFIT_USAGE_OBS": str(tmp / "obs" / "observations.jsonl"),
            "ORACFIT_NTFY_TOPIC": "",
        })

        # The script echoes its own tier list on stderr ("[dispatch-escalate] tiers=a b").
        proc = subprocess.run(
            ["bash", str(ESCALATE), str(spec), "carry", "--mode", "2", "--workdir", str(work)],
            env=env, capture_output=True, text=True, timeout=55, errors="replace")
        m = re.search(r"^\[dispatch-escalate\] tiers=(.+)$", proc.stderr, re.M)
        if not m or len(m.group(1).split()) < 2:
            print(f"PROOF ERROR: could not read the tiers from {ESCALATE.name}: rc={proc.returncode}")
            return 2
        tiers = m.group(1).split()
        max_per_tier = 3
        m2 = re.search(r"max_per_tier=(\d+)", proc.stdout)
        if m2:
            max_per_tier = int(m2.group(1))

        lines = calls.read_text().splitlines()
        per_tier = [sum(1 for l in lines if l == f"builder {t}") for t in tiers]
        out = proc.stdout
        if per_tier[0] == max_per_tier and all(n == max_per_tier for n in per_tier[1:]):
            return 0

        # english-ok-begin: the stuck message is the script's own pt-BR wording
        travado = [l.strip() for l in out.splitlines() if "modelo TRAVADO" in l]
        # english-ok-end
        print(f"BUG SHOWN: expected {max_per_tier} builder attempts on every tier {tiers}, "
              f"got {per_tier} — the new tier is declared stuck on its first failure "
              f"(escalate exit {proc.returncode}; {travado[-1] if travado else 'no TRAVADO line'})")
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
