#!/usr/bin/env python3
"""Proof: a gitignored reference patch file survives gate cleanup and makes a no-op model pass."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "dispatch-fleet.py"

SPEC = """# Generate out.txt

Create `out.txt` containing the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md`.

VERIFICATION: grep -q PINEAPPLE out.txt

## Oracle
- command: bash check.sh
- expected exit: 0
"""

REF_PATCH = (
    "diff --git a/out.txt b/out.txt\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/out.txt\n"
    "@@ -0,0 +1 @@\n"
    "+PINEAPPLE\n"
)


def fleet_env(t: Path, env: dict) -> dict:
    for sub in ("home", "logs", "pids", "ledger", "usage", "uso"):
        (t / sub).mkdir(parents=True, exist_ok=True)
    env.update({
        "PATH": str(t / "bin") + os.pathsep + env.get("PATH", ""),
        "HOME": str(t / "home"),
        "LLMS_SURF_SECRETS": str(t / "no-secrets.env"),
        "LOG_DIR": str(t / "logs"),
        "PID_DIR": str(t / "pids"),
        "LEDGER_DIR": str(t / "ledger"),
        "ORACFIT_USAGE_DIR": str(t / "usage"),
        "ORACFIT_USO_DIR": str(t / "uso"),
        "ORACFIT_USAGE_OBS": str(t / "observations.jsonl"),
        "DISPATCH_USAGE_FEEDBACK": "0",
        "ORACFIT_NTFY_TOPIC": "",
    })
    return env


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "bin").mkdir()
        # Fake opencode does no work at all and exits 0.
        fake = t / "bin" / "opencode"
        fake.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)

        src = t / "src"
        src.mkdir()
        (src / "README.md").write_text("one line\n", encoding="utf-8")
        (src / ".gitignore").write_text("out.txt\n", encoding="utf-8")
        (src / "check.sh").write_text("#!/bin/bash\ngrep -q PINEAPPLE out.txt\n", encoding="utf-8")
        (t / "spec.md").write_text(SPEC, encoding="utf-8")
        (t / "REF.patch").write_text(REF_PATCH, encoding="utf-8")
        (t / "fleet.json").write_text(json.dumps({
            "lanes": {"good": {"model": "fake/good"}},
            "items": [{
                "name": "leak", "spec": "spec.md", "workdir": "src",
                "lane": "good", "attempts": 1, "reference": "REF.patch",
            }],
        }), encoding="utf-8")

        env = fleet_env(t, dict(os.environ))
        out_log = t / "stdout.log"
        err_log = t / "stderr.log"
        with out_log.open("w") as out_f, err_log.open("w") as err_f:
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(t / "fleet.json")],
                cwd=t, env=env, stdout=out_f, stderr=err_f, timeout=45,
            )

        ledger = t / "fleet-out" / "results.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
        rec = next((r for r in rows if r.get("name") == "leak"), None)
        patch_path = t / "fleet-out" / "leak" / "change.patch"
        patch = patch_path.read_text() if patch_path.exists() else ""
        left_behind = (t / "fleet-out" / "leak" / "work" / "out.txt")
        leaked = left_behind.exists() and "PINEAPPLE" in left_behind.read_text()

        if rec is not None and rec.get("passed") is False and not leaked and not patch:
            return 0

        got = (f"passed={rec.get('passed') if rec else None}, fleet exit={proc.returncode}, "
               f"files={rec.get('files') if rec else None}, reference out.txt still in work={leaked}, "
               f"change.patch bytes={len(patch)}")
        print("BUG SHOWN: expected the model to start without the gitignored reference file out.txt "
              f"and fail the oracle, got {got}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
