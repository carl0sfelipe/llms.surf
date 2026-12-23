#!/usr/bin/env python3
"""Proof: deleting a directory holding a read_only file crashes restore and aborts retries and patch."""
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

ORACLE_SH = (
    "#!/bin/bash\n"
    '[ -f sub/keep.txt ] || { echo "keep.txt was deleted"; exit 1; }\n'
    "grep -q PINEAPPLE greeting.txt\n"
)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        for sub in ("bin", "home", "logs", "pids", "ledger", "usage", "uso"):
            (t / sub).mkdir(parents=True, exist_ok=True)
        calls = t / "calls.log"
        fake = t / "bin" / "opencode"
        fake.write_text(
            '#!/bin/bash\necho call >> "$FAKE_CALLS"\nrm -rf sub\nexit 0\n',
            encoding="utf-8",
        )
        fake.chmod(0o755)

        src = t / "src"
        (src / "sub").mkdir(parents=True)
        (src / "README.md").write_text("one line\n", encoding="utf-8")
        (src / "sub" / "keep.txt").write_text("keep me\n", encoding="utf-8")
        (src / "oracle.sh").write_text(ORACLE_SH, encoding="utf-8")
        (t / "spec.md").write_text(SPEC, encoding="utf-8")
        (t / "fleet.json").write_text(json.dumps({
            "lanes": {"good": {"model": "fake/good"}},
            "items": [{
                "name": "deldir", "spec": "spec.md", "workdir": "src", "lane": "good",
                "attempts": 3, "read_only": ["sub/keep.txt"],
            }],
        }), encoding="utf-8")

        env = dict(os.environ)
        env.update({
            "PATH": str(t / "bin") + os.pathsep + env.get("PATH", ""),
            "FAKE_CALLS": str(calls),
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
            subprocess.run(
                [sys.executable, "-B", str(SCRIPT), str(t / "fleet.json")],
                cwd=t, env=env, stdout=out_f, stderr=err_f, timeout=45,
            )

        ledger = t / "fleet-out" / "results.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
        rec = next((r for r in rows if r.get("name") == "deldir"), None)
        work = t / "fleet-out" / "deldir" / "work"
        patch_path = t / "fleet-out" / "deldir" / "change.patch"
        restored = (work / "sub" / "keep.txt").is_file() and (work / "sub" / "keep.txt").read_text() == "keep me\n"
        n_calls = len(calls.read_text().splitlines()) if calls.exists() else 0

        if (rec is not None and rec.get("passed") is False and rec.get("attempts") == 3
                and rec.get("lane") == "good" and restored and patch_path.exists()):
            return 0

        why = rec.get("why", "") if rec else "no result row"
        why_short = " ".join(str(why).split())[:120]
        print("BUG SHOWN: expected read-only sub/keep.txt to be restored and the item retried for "
              f"3 attempts, got attempts={rec.get('attempts') if rec else None}, lane="
              f"{rec.get('lane') if rec else None}, model_calls={n_calls}, restored={restored}, "
              f"patch_exists={patch_path.exists()}, why={why_short}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
