#!/usr/bin/env python3
"""elevate-steps.py — run a plan written by an expensive model, one step at a time, on a cheap one.

    elevate-steps.py --plan PLAN.md --workdir DIR --logs-dir DIR [--engine dsh] [--model M] [--from N]

The plan (Elevate mode: the strong model plans, the cheap model implements) has steps headed
`## Step N — title` (the plan may say Passo), each with one line `Oracle: <command>`.  english-ok: names the heading
Every step runs through llms-delegate with the WHOLE plan as the fixed preamble and only
"do step N" as the variable part, so the cheap model's prompt cache reuses the same prefix on
every step. A step whose oracle fails stops the run: the next steps build on it.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEP_RE = re.compile(r"^##\s+(?:Passo|Step)\s+(\d+)\s*[—:-]?\s*(.*)$", re.MULTILINE)  # english-ok: the plan is written in Portuguese
ORACLE_RE = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?Oracle\s*:?\s*(?:\*\*)?\s*:?\s*`?(.+?)`?\s*$", re.MULTILINE)


def parse_steps(text: str) -> list[dict]:
    heads = list(STEP_RE.finditer(text))
    steps = []
    for i, m in enumerate(heads):
        body = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        oracle = ORACLE_RE.search(body)
        steps.append({"n": int(m.group(1)), "title": m.group(2).strip(), "oracle": oracle.group(1).strip() if oracle else ""})
    return steps


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--plan", required=True, type=Path)
    ap.add_argument("--workdir", required=True, type=Path)
    ap.add_argument("--logs-dir", required=True, type=Path)
    ap.add_argument("--engine", default="dsh")
    ap.add_argument("--model", default="")
    ap.add_argument("--from", dest="start", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    steps = parse_steps(a.plan.read_text(encoding="utf-8"))
    if not steps:
        print("no '## Passo N' headings in the plan")  # english-ok: names the Portuguese heading
        return 3
    tmp = a.workdir / ".elevate"
    tmp.mkdir(exist_ok=True)
    for st in steps:
        if st["n"] < a.start:
            continue
        spec = tmp / f"step-{st['n']}.md"
        # english-ok-begin: the request to the executor is in the plan's language
        ask = (f"Faça só o Passo {st['n']} do plano acima ({st['title']}). "
               "Não adiante os próximos. Termine com o resultado do Oracle do passo.\n")
        # english-ok-end
        spec.write_text(ask, encoding="utf-8")
        cmd = [sys.executable, str(HERE / "llms-delegate.py"), "--engine", a.engine, "--preamble", str(a.plan),
               "--title", f"Elevate passo {st['n']}: {st['title']}"[:180], "--spec", str(spec),  # english-ok: panel title
               "--workdir", str(a.workdir), "--logs-dir", str(a.logs_dir)]
        if a.model:
            cmd += ["--model", a.model]
        if st["oracle"]:
            cmd += ["--oracle", st["oracle"]]
        print(f"step {st['n']}: {st['title']} (oracle: {st['oracle'] or 'none'})", flush=True)
        if a.dry_run:
            continue
        rc = subprocess.run(cmd, cwd=a.workdir).returncode
        if rc != 0:
            print(f"step {st['n']} failed (exit {rc}); stopping. Resume with --from {st['n']}.")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
