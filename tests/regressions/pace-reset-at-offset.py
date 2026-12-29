#!/usr/bin/env python3
"""lib_pacing.py re-stamps a reset_at that carries a UTC offset as if it were UTC.

The owner's subscriptions.json may write ISO times with an offset (parse_time accepts them).
window_metrics formats the parsed datetime with strftime(...Z) without converting to UTC, so the
reset time the cockpit shows is off by the whole offset, while hours_to_reset (computed from the
datetime) is right: the two disagree with each other.
"""
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
spec = importlib.util.spec_from_file_location("lib_pacing", Path(__file__).resolve().parents[2] / "bin" / "lib_pacing.py")
lib_pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib_pacing)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
window = {"window_id": "w", "label": "w", "limit": 100, "used": 10,
          "reset_at": "2026-12-21T15:00:00-03:00", "burn_rate_1h": 5}  # 15:00 in UTC-3 = 18:00Z
m = lib_pacing.window_metrics(window, 0.0, "PACE_TO_RESET", NOW)
got = m["reset_at"]
if got != "2026-12-21T18:00:00Z":
    print(f"BUG SHOWN: expected reset_at 2026-12-21T18:00:00Z (15:00-03:00 in UTC, "
          f"as hours_to_reset={m['hours_to_reset']} assumes), got {got}")
    sys.exit(1)
print("ok")
