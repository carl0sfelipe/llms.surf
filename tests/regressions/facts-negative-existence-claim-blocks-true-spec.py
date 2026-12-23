#!/usr/bin/env python3
# english-ok-begin: quotes a Portuguese spec and the messages of the gate
"""Proof for finding negative-existence-claim-blocks-true-spec.

bin/check-spec-facts.py lists the negated form of "existe" among the phrases that assert a fact about
the present, and then requires every backtick literal of such a sentence to EXIST. A spec that
truthfully says that a file does not exist yet (the usual opening of a creation task) is rejected
with exit 1, and bin/dispatch-fleet.py blocks the item.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "bin" / "check-spec-facts.py"

SPEC = """# Cart

Create the cart module. Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
{fact}

VERIFICATION: grep -q cartTotal src/cart.ts

## Oracle
- command: grep -q cartTotal src/cart.ts
"""

FACTS = {
    # english-ok: the sentence under test is the CLAIM trigger of bin/check-spec-facts.py
    "negative": "- Hoje não existe `src/cart.ts` no repositório; ele é o trabalho.",
    "positive-control": "- Today the repository holds `README.md`.",
}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-negative-claim-"))
    try:
        work = tmp / "work"
        work.mkdir()
        (work / "README.md").write_text("one line\n")
        specs = tmp / "specs"
        specs.mkdir()
        verdict: dict[str, tuple[int, str]] = {}
        for name, fact in FACTS.items():
            path = specs / f"{name}.md"
            path.write_text(SPEC.format(fact=fact))
            done = subprocess.run([sys.executable, "-B", str(CHECK), str(path), str(work)],
                                  capture_output=True, text=True, timeout=120)
            verdict[name] = (done.returncode, " ".join((done.stdout + done.stderr).split()))
        for name, (code, text) in verdict.items():
            print(f"{name:18} exit {code}: {text[:150]}")
        claim_true = not (work / "src" / "cart.ts").exists()
        if (claim_true and verdict["positive-control"][0] == 0 and verdict["negative"][0] == 1
                and "EXISTENTE" in verdict["negative"][1]):
            print("BUG SHOWN: expected exit 0 (the spec says `src/cart.ts` does not exist and it does not), "
                  "got exit 1 with `src/cart.ts` reported as \"literal afirmado como EXISTENTE\" but missing")
            return 1
        print("OK: a true negative claim is accepted")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
# english-ok-end
