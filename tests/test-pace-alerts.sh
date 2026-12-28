#!/usr/bin/env bash
# test-pace-alerts.sh — "too fast here": the advice for each plan's pace (bin/lib_pace_alerts.py),
# with the two real situations it was written for. No network. Usage: bash tests/test-pace-alerts.sh
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PYTHONDONTWRITEBYTECODE=1 HOME=$(mktemp -d) python3 - "$ROOT" <<'PY'
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, sys.argv[1] + "/bin")
import lib_pace_alerts as pa, lib_pacing as lp, lib_pacing_sources as ps, lib_cockpit as ck

now = datetime(2026, 12, 28, 19, 20, tzinfo=timezone.utc)
at = lambda h: (now + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
def plan(pid, short, hours, week, days, extra=0, when=None, **rates):
    sub = {"id": pid, "label": pid, "policy": "PACE_TO_RESET", "reserve_pct": 0.05, "windows": [
        {"window_id": "short_5h", "label": "5h", "limit": 100, "used": short, "reset_at": at(hours), **rates},
        {"window_id": "weekly", "label": "week", "limit": 100, "used": week, "reset_at": at(days * 24), "extra_resets": extra}]}
    return lp.evaluate([sub], when or now)[0]
passed = failed = 0
def check(name, ok, got=""):
    global passed, failed
    passed, failed = passed + bool(ok), failed + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}: {name}" + ("" if ok else f" got {got}"))

# 29% of the 5 h window left at 16:20, reset at 20:00, one weekly reset the owner triggers by hand
a = pa.for_subscription(plan("glm", 71, 3 + 40 / 60, 60, 4, extra=1), now)
check("29% left with hours to go: hold", a["kind"] == "brake", a)
check("until the reset", a["until"] == "2026-12-28T23:00:00Z", a["until"])
check("says it would run dry before it", now < lp.parse_time(a["dry_at"]) < lp.parse_time(a["until"]), a["dry_at"])
check("and the pace that still fits", 7 < a["fits_pct_per_hour"] < 9, a["fits_pct_per_hour"])
check("after the reset, spend: the week has quota and a reset in hand", a["after"] == "accelerate", a["after"])
later = now + timedelta(hours=3.8)
b = pa.for_subscription(lp.evaluate([{"id": "glm", "policy": "PACE_TO_RESET", "windows": [
    {"window_id": "short_5h", "limit": 100, "used": 1, "reset_at": at(8.6)}, {"window_id": "weekly", "limit": 100, "used": 62, "reset_at": at(96), "extra_resets": 1}]}], later)[0], later)
check("just after 20:00: this is the moment to use it", b and b["kind"] == "accelerate", b)
check("a weekly reset in hand never hides the brake on the 5 h window", ck._quota_row({"label": "", "quota": "glm"}, plan("glm", 71, 3.67, 60, 4, extra=1), now)["advice"] == "brake_now")

# 0% of the 5 h window, back in 1 h; 55% of the week for 6 days
c = pa.for_subscription(plan("codex", 100, 1, 45, 6), now)
check("spent window: paused, with the hour it is back", c["kind"] == "paused" and c["until"] == at(1), c)
check("the week weighs more: save even after it is back", c["after"] == "save", c["after"])
check("the daily pace that fits the week", 9 < c["long_fits_pct_per_day"] < 9.5, c["long_fits_pct_per_day"])
d = pa.for_subscription(plan("codex", 2, 4.9, 46, 5.9), now)
check("window back, week still heavy: save, never spend", d["kind"] == "save", d)
stale = {**plan("codex", 100, 1, 45, 6), "stale": True}
check("an old reading still proves a spent window", pa.for_subscription(stale, now)["kind"] == "paused")
check("an old reading never says brake", pa.for_subscription({**plan("glm", 71, 3.67, 20, 6), "stale": True}, now) is None)

check("a calm plan says nothing", pa.for_subscription(plan("x", 40, 2, 50, 3), now) is None)
check("the first minutes of a window prove nothing", (pa.for_subscription(plan("x", 30, 4.9, 50, 3), now) or {}).get("kind") != "brake")
check("a measured pace beats the average", pa.for_subscription(plan("x", 71, 3.67, 50, 3, burn_rate_1h=1), now) is None)
check("past its reset a reading says nothing", pa.for_subscription(plan("x", 100, -1, 50, 3), now) is None)
order = [x["kind"] for x in pa.build([plan("a", 100, 1, 45, 6), plan("b", 71, 3.67, 60, 4, 1)], now)]
check("what to hold comes first", order == ["brake", "paused"], order)
check("a dismissed alert keeps its key while nothing changes", a["key"] == pa.for_subscription(plan("glm", 74, 3 + 40 / 60, 60, 4, extra=1), now)["key"])
check("an agent of a board finds its plan by quota, executor or name",
      [pa.for_agent(n, m, [a, c])["id"] for n, m in (("Astra", {"quota": "codex"}), ("GLM 5.4", {"executor": "glm"}), ("Codex", {}))] == ["codex", "glm", "codex"])

f = Path(tempfile.mkdtemp()) / "extras.json"; os.environ["ORACFIT_QUOTA_EXTRAS"] = str(f)
f.write_text(json.dumps({"glm": {"extra_resets": {"weekly": 1}}}))
check("extra resets per window", (ps.extra_resets("glm", "weekly"), ps.extra_resets("glm", "short_5h")) == (1, 0))
f.write_text(json.dumps({"glm": {"extra_resets": 2}}))
check("a plain number still counts for every window", (ps.extra_resets("glm", "weekly"), ps.extra_resets("glm", "short_5h")) == (2, 2))
print(f"\nPASS={passed} FAIL={failed}")
sys.exit(failed > 0)
PY
