#!/usr/bin/env python3
"""Proof: `usage-hub.py limits --set` stores the limit under the provider name
exactly as typed, while `recommend` canonicalizes the name before it looks the
limit up. A limit set under one of the hub's own aliases (PROVIDER_ALIASES in
bin/usage-hub.py) is therefore never enforced: the provider stays USE with the
message "sem limite calibrado" at 200% of the limit just written.
"""
import importlib.util
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

NAME = "usage-hub.py"


def repo_root() -> pathlib.Path:
    for p in pathlib.Path(__file__).resolve().parents:
        if (p / "bin" / NAME).is_file():
            return p
    sys.exit(f"repo root with bin/{NAME} not found above this proof")


ROOT = repo_root()
HUB = ROOT / "bin" / NAME

# The real alias table, read from the real file.
spec = importlib.util.spec_from_file_location("usage_hub_under_test", HUB)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
alias, canonical = next((a, c) for a, c in module.PROVIDER_ALIASES.items() if a != c)

work = pathlib.Path(tempfile.mkdtemp(prefix="limits-alias."))
try:
    db = work / "opencode.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, model TEXT, "
                "tokens_input INTEGER DEFAULT 0, tokens_output INTEGER DEFAULT 0, "
                "time_created INTEGER NOT NULL)")
    con.execute("INSERT INTO session VALUES ('s1', ?, 900000, 100000, ?)",
                (json.dumps({"id": "m", "providerID": canonical}), int(time.time() * 1000)))
    con.commit()
    con.close()
    limits = work / "usage-limits.json"
    limits.write_text(json.dumps({"wait_pct": 85, "providers": {}}), encoding="utf-8")

    env = dict(os.environ)
    env.update(ORACFIT_USAGE_LIMITS=str(limits), ORACFIT_USAGE_DB=str(db),
               ORACFIT_USAGE_OBS=str(work / "none.jsonl"), MODEL_REGISTRY=str(work / "none.json"))

    def hub(*args):
        return subprocess.run([sys.executable, "-B", str(HUB), *args],
                              capture_output=True, text=True, env=env, timeout=60)

    # 1,000,000 tokens were used in the day window; the operator caps it at 500,000.
    # Same vocabulary the hub itself accepts for the alias.
    set_proc = hub("limits", "--set", alias, "day", "500000")
    if set_proc.returncode != 0:
        sys.exit(f"fixture error: limits --set {alias} failed: {set_proc.stdout} {set_proc.stderr}")
    rec = hub("recommend", "--provider", alias)
    if rec.returncode in (1, 4):
        sys.exit(0)
    print(f"BUG SHOWN: expected recommend --provider {alias} to answer WAIT or EXHAUSTED after "
          f"`limits --set {alias} day 500000` (1,000,000 tokens used), got exit {rec.returncode}: "
          f"{rec.stdout.strip()}")
    sys.exit(1)
finally:
    shutil.rmtree(work, ignore_errors=True)
