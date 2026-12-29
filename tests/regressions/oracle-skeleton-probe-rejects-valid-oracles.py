#!/usr/bin/env python3
# english-ok-begin: quotes a Portuguese spec and the messages of the gate
"""Proof for finding skeleton-probe-rejects-valid-oracles.

bin/check-oracle.py skeleton_probe() treats every target that is not a regular file as
"aponta para arquivo que não existe" and exits 2 (oráculo QUEBRADO). Two valid oracles hit that:

  1. a recursive grep whose target is a directory that exists (`grep -rqE "(const|let) x" src/`);
  2. a grep on the file the task has to create (`src/cart.ts` does not exist yet). The dynamic part
     of the same script accepts a missing target inside the workdir as "falta de trabalho".

Each case runs next to its twin without the keyword group, which check-oracle.py accepts.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / "bin" / "check-oracle.py"

SPEC = """# Cart total

Add the cart total. Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Dados verificados
- The file `src/app.ts` holds the app code.

VERIFICATION: grep -q cartTotal src/app.ts

## Oráculo
- comando: {oracle}
- expected exit: 0
"""

CASES = {  # name -> oracle command
    "directory": "grep -rqE \"(const|let) cartTotal\" src/",
    "directory-control": "grep -rqE \"const cartTotal\" src/",
    "to-create": "grep -qE \"(const|let) cartTotal\" src/cart.ts",
    "to-create-control": "grep -qE \"const cartTotal\" src/cart.ts",
}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="proof-skeleton-probe-"))
    try:
        work = tmp / "work"
        (work / "src").mkdir(parents=True)
        (work / "src" / "app.ts").write_text("export const a = 1;\nlet b = 2;\n")
        specs = tmp / "specs"
        specs.mkdir()
        verdict: dict[str, tuple[int, str]] = {}
        for name, oracle in CASES.items():
            path = specs / f"{name}.md"
            path.write_text(SPEC.format(oracle=oracle))
            done = subprocess.run([sys.executable, "-B", str(CHECK), str(path), str(work)],
                                  capture_output=True, text=True, timeout=120)
            text = " ".join((done.stdout + done.stderr).split())
            verdict[name] = (done.returncode, text)
        for name, (code, text) in verdict.items():
            print(f"{name:22} {CASES[name]:48} exit {code}: {text[:150]}")

        shown = False
        if (verdict["directory-control"][0] == 0 and verdict["directory"][0] == 2
                and "não existe" in verdict["directory"][1]):
            print("BUG SHOWN: expected exit 0 for `grep -rqE \"(const|let) cartTotal\" src/` "
                  "(src/ exists, the recursive grep simply finds nothing yet), got exit 2 "
                  "\"oráculo QUEBRADO: esqueleto `(const|let)` aponta para arquivo que não existe\"")
            shown = True
        if (verdict["to-create-control"][0] == 0 and verdict["to-create"][0] == 2
                and "não existe" in verdict["to-create"][1]):
            print("BUG SHOWN: expected exit 0 for `grep -qE \"(const|let) cartTotal\" src/cart.ts` "
                  "(same missing target that the twin oracle without the group gets as "
                  "\"falta de trabalho, não oráculo quebrado\"), got exit 2 \"oráculo QUEBRADO\"")
            shown = True
        return 1 if shown else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
# english-ok-end
