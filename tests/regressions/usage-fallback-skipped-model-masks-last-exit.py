#!/usr/bin/env python3
# english-ok-begin: the proof quotes the Portuguese text the tool reads or prints
"""Proof: in bin/run-with-fallback.sh a model skipped by id_status stamps
`ULTIMO=2`, even when it comes AFTER a model that really ran and failed. The
chain then ends with exit 2 ("rate limit") and the line "último motivo: exit 2",
although no runner ever returned 2. Here the live model answers exit 4 (no
balance) and its only fallback is a FANTASMA.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

NAME = "run-with-fallback.sh"


def repo_root() -> pathlib.Path:
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / "bin" / NAME).is_file():
            return p
    sys.exit(f"repo root with bin/{NAME} not found above this proof")


SCRIPT = repo_root() / "bin" / NAME

work = pathlib.Path(tempfile.mkdtemp(prefix="fallback-last-reason."))
try:
    spec = work / "spec.md"
    spec.write_text("# spec\n", encoding="utf-8")
    calls = work / "calls.log"
    registry = work / "registry.json"
    registry.write_text(json.dumps({"models": [
        {"id": "live-a", "provider": "prov-a", "cli_hints": {"opencode": "prov-a/live-a"},
         "id_status": "EXISTE", "fallback": ["ghost-b"]},
        {"id": "ghost-b", "provider": "prov-a", "cli_hints": {"opencode": "prov-a/ghost-b"},
         "id_status": "FANTASMA - id inexistente", "fallback": []},
    ]}), encoding="utf-8")
    runner = work / "runner.sh"
    # The live model answers "no balance": contract exit 4.
    runner.write_text('#!/bin/bash\necho "$1" >> "%s"\nexit 4\n' % calls, encoding="utf-8")
    runner.chmod(0o755)

    env = dict(os.environ)
    env.update(DISPATCH_RUNNER=str(runner), MODEL_REGISTRY=str(registry),
               ORACFIT_USAGE_OBS=str(work / "obs.jsonl"), ORACFIT_USAGE_DB=str(work / "none.db"))
    proc = subprocess.run(["bash", str(SCRIPT), "live-a", str(spec)],
                          capture_output=True, text=True, errors="replace", env=env, timeout=60)
    made = calls.read_text(encoding="utf-8").split() if calls.exists() else []
    if made != ["live-a"]:
        sys.exit(f"fixture error: the runner was called with {made}, expected ['live-a']: "
                 f"{proc.stdout} {proc.stderr}")
    if proc.returncode == 4:
        sys.exit(0)
    last = [l for l in proc.stderr.splitlines() if "exit" in l][-1:]
    print(f"BUG SHOWN: expected exit 4 from the chain (the only runner outcome was 4 = no balance), "
          f"got exit {proc.returncode} with {last[0].strip() if last else 'no reason line'} "
          f"although no runner returned 2")
    sys.exit(1)
finally:
    shutil.rmtree(work, ignore_errors=True)

# english-ok-end
