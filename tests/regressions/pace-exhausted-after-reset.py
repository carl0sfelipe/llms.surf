#!/usr/bin/env python3
"""lib_pacing.window_metrics reports a window whose reset time already passed as exhausted.

Once reset_at <= now the function treats the reading as the old cycle: PI is None and the zone is
forced to "unknown" ("wait for a fresh one"). But `exhausted`, `alert` and the subscription's
`agent_blocked` are still computed from the old cycle's `used`, so a plan that ran dry and has
already reset keeps reporting exhausted -> the cockpit says wait_reset/stop. Codex readings only
move while Codex runs, so nothing refreshes it and nothing starts either.
"""
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
spec = importlib.util.spec_from_file_location("lib_pacing", Path(__file__).resolve().parents[2] / "bin" / "lib_pacing.py")
lib_pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib_pacing)

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
window = {"window_id": "w", "label": "w", "limit": 100, "used": 100,
          "reset_at": "2026-12-21T17:00:00Z", "burn_rate_1h": 1}  # the reset was one hour ago
m = lib_pacing.window_metrics(window, 0.05, "PACE_TO_RESET", NOW)
sub = lib_pacing.subscription_metrics({"id": "codex", "policy": "PACE_TO_RESET",
                                       "reserve_pct": 0.05, "agent_cutoff_pct": 0.95,
                                       "windows": [window]}, NOW)
if m["exhausted"] or m["alert"] is not None or sub["agent_blocked"]:
    print(f"BUG SHOWN: expected a window past its reset to leave the old cycle behind "
          f"(exhausted False, alert None, agent_blocked False; reset_passed={m['reset_passed']}, "
          f"zone={m['zone']}), got exhausted {m['exhausted']}, alert {m['alert']!r}, "
          f"agent_blocked {sub['agent_blocked']}")
    sys.exit(1)
print("ok")
