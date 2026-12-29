#!/usr/bin/env python3
"""Judge a bug hunt: a finding counts only when a small program shows it.

    bin/check-findings.py MIN [MAX]        run it in the folder the model worked in

The model writes findings/findings.json, a list of {id, title, file, code, scenario, impact, proof,
fix}, and one proof per finding (.py, .sh, .js or .mjs) in the same folder. Each proof loads the real
code of `file`, exits 1 and prints "BUG SHOWN: expected ..., got ...". Once the defect is fixed the
same proof exits 0, so it stays as a regression test (tests/regressions/).

This catches invented findings: the excerpt must exist, the proof must name the real file, and it must
show the same defect twice in a row. It cannot tell whether the expected behavior is the right one:
someone reads every finding before fixing it.

Exit: 0 = every finding holds, 1 = the first thing to correct, in one line.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FIELDS = {"id", "title", "file", "code", "scenario", "impact", "proof", "fix"}
RUNNERS = {".py": [sys.executable, "-B"], ".sh": ["bash"], ".js": ["node"], ".mjs": ["node"]}
PROOF_SECONDS = 60


def shows(proof: Path) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as temp:
        try:
            done = subprocess.run([*RUNNERS[proof.suffix], str(proof)], capture_output=True, text=True,
                                  errors="replace", timeout=PROOF_SECONDS, env={**os.environ, "TMPDIR": temp})
        except subprocess.TimeoutExpired:
            return False, f"took more than {PROOF_SECONDS} s"
    return done.returncode == 1 and "BUG SHOWN: " in done.stdout, f"exit {done.returncode} {(done.stdout + done.stderr)[-300:]}"


def problem(folder: Path, low: int, high: int) -> str | None:
    status = subprocess.run(["git", "status", "--porcelain", "-uall"], capture_output=True, text=True).stdout
    outside = [line[3:] for line in status.splitlines() if not line[3:].startswith("findings/")]
    if outside:
        return f"write only inside findings/: {outside[:5]}"
    try:
        found = json.loads((folder / "findings.json").read_text())
    except OSError:
        return "missing findings/findings.json"
    except ValueError as err:
        return f"findings.json is not JSON: {err}"
    if not isinstance(found, list) or not low <= len(found) <= high:
        return f"findings.json must be a list with {low} to {high} findings"
    seen = set()
    for item in found:
        if not isinstance(item, dict) or set(item) != FIELDS or not all(isinstance(v, str) and v.strip() for v in item.values()):
            return "each finding has exactly these non-empty texts: " + ", ".join(sorted(FIELDS))
        name, source, proof = item["id"], Path(item["file"]), folder / item["proof"]
        if len(item["code"]) < 25 or not source.is_file() or item["code"] not in source.read_text(errors="replace"):
            return f"{name}: code must be an exact excerpt of file, 25 characters or more"
        if item["code"] in seen:
            return f"{name}: another finding has the same excerpt"
        seen.add(item["code"])
        if not proof.is_file() or proof.suffix not in RUNNERS:
            return f"{name}: missing proof {item['proof']}"
        if source.name not in proof.read_text(errors="replace"):
            return f"{name}: the proof must load the real code of {item['file']}, not a copy typed by hand"
        for _ in range(2):
            ok, words = shows(proof)
            if not ok:
                return f"{name}: the proof must exit 1 and print 'BUG SHOWN: expected ..., got ...' every time; {words}"
    return None


def main() -> int:
    if len(sys.argv) not in (2, 3) or not all(a.isdigit() for a in sys.argv[1:]):
        print(__doc__, file=sys.stderr)
        return 3
    low = int(sys.argv[1])
    wrong = problem(Path("findings"), low, int(sys.argv[2]) if len(sys.argv) == 3 else 8)
    print(f"FAILED: {wrong}" if wrong else "PASSED")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
