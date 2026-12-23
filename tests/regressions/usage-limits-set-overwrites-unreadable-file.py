#!/usr/bin/env python3
"""Proof: `usage-hub.py limits --set` treats a limits file that does not parse
as an empty one and then overwrites it, so one hand-edit slip (a trailing
comma) followed by the documented calibration command erases every other
provider's limit and calibration note from core/usage-limits.json.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

NAME = "usage-hub.py"


def repo_root() -> pathlib.Path:
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / "bin" / NAME).is_file():
            return p
    sys.exit(f"repo root with bin/{NAME} not found above this proof")


ROOT = repo_root()
HUB = ROOT / "bin" / NAME

work = pathlib.Path(tempfile.mkdtemp(prefix="limits-overwrite."))
try:
    # The real limits file with the classic hand-edit slip: a trailing comma.
    text = (ROOT / "core" / "usage-limits.json").read_text(encoding="utf-8")
    broken = text.rstrip().rstrip("}") + ",\n}\n"
    try:
        json.loads(broken)
        sys.exit("fixture error: the broken copy still parses")
    except ValueError:
        pass
    original = json.loads(text)
    others = [k for k in original["providers"] if k != "opencode"]
    if not others:
        sys.exit("fixture error: the real limits file has no second provider")
    limits = work / "usage-limits.json"
    limits.write_text(broken, encoding="utf-8")

    env = dict(os.environ)
    env.update(ORACFIT_USAGE_LIMITS=str(limits), ORACFIT_USAGE_DB=str(work / "none.db"),
               ORACFIT_USAGE_OBS=str(work / "none.jsonl"))
    proc = subprocess.run([sys.executable, "-B", str(HUB), "limits", "--set", "opencode", "day", "600000"],
                          capture_output=True, text=True, env=env, timeout=60)
    after = limits.read_text(encoding="utf-8", errors="replace")
    refused = proc.returncode != 0 and after == broken
    kept_everything = all(f'"{k}"' in after for k in others)
    if refused or kept_everything:
        sys.exit(0)
    left = sorted(k for k in original["providers"] if f'"{k}"' in after)
    print(f"BUG SHOWN: expected `limits --set opencode day 600000` to refuse or to keep the "
          f"{len(others)} other providers of an unreadable limits file, got exit {proc.returncode} "
          f"and the file rewritten with only {left} - lost: {', '.join(others)} "
          f"plus every calibration note")
    sys.exit(1)
finally:
    shutil.rmtree(work, ignore_errors=True)
