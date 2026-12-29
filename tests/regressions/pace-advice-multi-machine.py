#!/usr/bin/env python3
"""pace-advice.py answers for the first quota row of an executor and ignores the other machines.

data/executors.json configures the executor "antigravity" with quota "antigravity-" (an id
prefix), so lib_cockpit.executors makes one row per machine, all with id "antigravity".
advice_for takes the first row that matches the id. When the first machine's reading is stale
(or exhausted) and the second machine has quota, the script prints unknown (or wait_reset) and
exits 1: no new work is started on an executor that has a machine ready to take it.
"""
import importlib.util
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parents[2] / "bin"
sys.path.insert(0, str(BIN))
import lib_cockpit  # noqa: E402
import lib_pacing as lp  # noqa: E402

spec = importlib.util.spec_from_file_location("pace_advice", BIN / "pace-advice.py")
advice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(advice)

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


def machine(name, used, stale):
    sub = {"id": f"antigravity-{name}", "source": f"agy-ponte ({name})", "updated_at": iso(NOW),
           "windows": [{"window_id": "short_5h", "limit": 100, "used": used,
                        "reset_at": iso(NOW + timedelta(hours=3)), "burn_rate_1h": 5.0}]}
    ev = lp.evaluate([sub], NOW)[0]
    ev.update({"stale": stale, "stale_reason": "old reading" if stale else None})
    return ev


with tempfile.TemporaryDirectory() as tmp:
    os.environ["XDG_CACHE_HOME"] = tmp
    os.environ["CODEX_HOME"] = tmp
    rows = lib_cockpit.executors({"quotas": [machine("omarchy", 20, stale=True),
                                             machine("beelink", 20, stale=False)]}, NOW)
    per_row = [r.get("advice") for r in rows if r.get("id") == "antigravity"]
    word = advice.advice_for("antigravity", rows)
    if word != "accelerate":
        print(f"BUG SHOWN: expected accelerate (beelink is fresh and blue while only omarchy is "
              f"stale; rows say {per_row}), got {word}")
        sys.exit(1)
print("ok")
