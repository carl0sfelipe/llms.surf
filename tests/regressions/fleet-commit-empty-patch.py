#!/usr/bin/env python3
"""Proof: when the model commits its work, dispatch-fleet.py writes an empty change.patch on PASS."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "bin" / "dispatch-fleet.py"

SPEC = """# Greeting

Create the file `greeting.txt` in the work folder with one line that contains the word PINEAPPLE.
Do not invent anything beyond this spec.
Never use declare const as a workaround.

## Verified data
- The work folder holds `README.md` with one line.

VERIFICATION: grep -q PINEAPPLE greeting.txt

## Oracle
- command: bash oracle.sh
- expected exit: 0
"""

FAKE = """#!/bin/bash
echo "hello PINEAPPLE" > greeting.txt
git add greeting.txt
git -c user.name=model -c user.email=model@example.com commit -qm "model work"
exit 0
"""


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for sub in ("bin", "home", "logs", "pids", "ledger", "usage", "uso"):
            (t / sub).mkdir(parents=True, exist_ok=True)
        fake = t / "bin" / "opencode"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)

        src = t / "src"
        src.mkdir()
        (src / "README.md").write_text("one line\n", encoding="utf-8")
        (src / "oracle.sh").write_text("#!/bin/bash\ngrep -q PINEAPPLE greeting.txt\n", encoding="utf-8")
        (t / "spec.md").write_text(SPEC, encoding="utf-8")
        (t / "fleet.json").write_text(json.dumps({
            "lanes": {"good": {"model": "fake/good"}},
            "items": [{
                "name": "committer", "spec": "spec.md", "workdir": "src",
                "lane": "good", "attempts": 1,
            }],
        }), encoding="utf-8")

        env = dict(os.environ)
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
        with (t / "stdout.log").open("w") as out_f, (t / "stderr.log").open("w") as err_f:
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(t / "fleet.json")],
                cwd=t, env=env, stdout=out_f, stderr=err_f, timeout=45,
            )

        ledger = t / "fleet-out" / "results.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
        rec = next((r for r in rows if r.get("name") == "committer"), None)
        patch_path = t / "fleet-out" / "committer" / "change.patch"
        patch = patch_path.read_text() if patch_path.exists() else ""
        delivered_in_work = (t / "fleet-out" / "committer" / "work" / "greeting.txt").exists()

        if (rec is not None and rec.get("passed") is True and "greeting.txt" in patch
                and "hello PINEAPPLE" in patch and "greeting.txt" in rec.get("files", [])):
            return 0

        got = (f"passed={rec.get('passed') if rec else None}, fleet exit={proc.returncode}, "
               f"files={rec.get('files') if rec else None}, change.patch bytes={len(patch)}, "
               f"greeting.txt in work tree={delivered_in_work}")
        print("BUG SHOWN: expected change.patch and files to contain the passing greeting.txt change, "
              f"got {got}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
