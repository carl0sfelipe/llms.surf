#!/usr/bin/env python3
"""A per-machine quota row (the "antigravity-" prefix of data/executors.json, one row per machine)
lists the tasks of the OTHER machine as its own: bin/lib_cockpit.py executors() matches a running
entry only by executor name, never by the machine after the '@'. An idle machine then raises the
"stuck" alert (task running, nothing consumed) instead of "idle" or nothing."""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["XDG_CACHE_HOME"] = tempfile.mkdtemp(prefix="proof-machine-cache-")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bin"))
import lib_cockpit as cc  # noqa: E402 — the real module, loaded from bin/lib_cockpit.py

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731

# The shipped spec of data/executors.json for Antigravity: a quota id prefix -> one row per machine.
specs = [{"id": "antigravity", "label": "Antigravity", "model": "gemini-helium-high", "quota": "antigravity-",
          "match": ["antigravity", "agy"]}]


def machine(name, used):
    # the shape lib_pacing.subscription_metrics gives each machine's subscription (lib_pacing_sources.agy_subscriptions)
    return {"id": f"antigravity-{name}", "label": f"Antigravity ({name})", "governing_window": "short_5h",
            "zone": "blue", "exhausted": False, "updated_at": iso(NOW), "windows": [
                {"window_id": "short_5h", "label": "Janela 5h", "limit": 100, "used_pct": used / 100.0,
                 "v_now": 5.0, "eta_hours": (95 - used) / 5.0, "reset_at": iso(NOW + timedelta(hours=3))}]}


# One task runs on omarchy (the queue names it "<executor>@<machine>", lib_delegations.read_agy_queue);
# nothing runs on beelink.
snap = {"quotas": [machine("beelink", 20), machine("omarchy", 20)], "balances": [], "unmetered": [],
        "activity": [{"executor": "antigravity@omarchy", "model": "gemini-helium-high", "title": "write the page",
                      "state": "running", "duration_seconds": 60 * 40}], "gpu": {}}

# two readings 40 minutes apart, the meter unchanged: the measurement of "last use" starts at the first
cc.executors(snap, NOW, specs)
rows = {r["source_id"]: r for r in cc.executors(snap, NOW + timedelta(minutes=40), specs)}
beelink, omarchy = rows["antigravity-beelink"], rows["antigravity-omarchy"]
if beelink["running_count"] == 0 and omarchy["running_count"] == 1:
    print("OK: only the omarchy row carries the omarchy task")
    sys.exit(0)
print(f"BUG SHOWN: expected beelink running_count 0 and omarchy running_count 1, got beelink "
      f"{beelink['running_count']} ({[t['title'] for t in beelink['running']]}, alert {beelink['use_alert']}) "
      f"and omarchy {omarchy['running_count']}")
sys.exit(1)
