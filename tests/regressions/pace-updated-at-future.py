#!/usr/bin/env python3
"""lib_pacing.TelemetrySource never flags a reading whose updated_at lies in the future.

Staleness is `(now - updated).total_seconds() > stale_after_s`; with updated_at ahead of now the
age is negative, so a file stamped a year ahead (typo in the year, or written on a machine with a
fast clock) is reported fresh today, and for as long as the clock has not caught up with it.
"""
import json
import os
import importlib.util
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin"))
spec = importlib.util.spec_from_file_location("lib_pacing", Path(__file__).resolve().parents[2] / "bin" / "lib_pacing.py")
lib_pacing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lib_pacing)

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "subs.json"
    iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    doc = {"schema_version": "1.0", "updated_at": iso(NOW + timedelta(days=365)),
           "subscriptions": [{"id": "a", "policy": "BURN_FAST",
                              "windows": [{"window_id": "w", "limit": 10, "used": 1,
                                           "reset_at": iso(NOW + timedelta(hours=1)),
                                           "burn_rate_1h": 1}]}]}
    path.write_text(json.dumps(doc), encoding="utf-8")
    os.utime(path, (NOW.timestamp() + 5, NOW.timestamp() + 5))
    out = lib_pacing.TelemetrySource(path).read(NOW)
    if not out["stale"]:
        print(f"BUG SHOWN: expected stale True for updated_at one year ahead of now, "
              f"got stale {out['stale']} (updated_at {out['updated_at']}, now {iso(NOW)})")
        sys.exit(1)
print("ok")
