#!/usr/bin/env python3
"""lib_pace_alerts.py — "too fast here": what the owner should do now about each plan, in one line.

The cockpit already measures every window (lib_pacing). This turns the measures into a short list of
alerts that any page can show, for plans with a clock:

  paused      a window is spent: this plan does nothing until the reset, and the alert says when.
  brake       at the current pace the short window runs dry before it resets. Says until when to hold,
              how much is left, when it would run dry and the hourly pace that still fits.
  save        the long window (week, month) would run dry first: the short one coming back does not
              change that, so the advice stays after its reset. Says the daily pace that still fits.
  accelerate  the short window is fresh and the long one has more left than its time can use, or the
              owner holds an extra reset for it: this is the moment to spend.

`after` says what comes when a pause or a brake ends: save, accelerate or normal. An extra reset never
hides a brake on the short window: it is a thing the owner decides to use, not quota at hand. When the
pace was not measured yet, the average since the window opened is used and marked as estimated.
A reading that went stale still proves what was already spent (use only grows inside a window), so it
can say paused or save, never brake or accelerate.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone

import lib_pacing as lp

WINDOW_HOURS = {"short_5h": 5, "five_hours": 5, "5h": 5, "weekly": 168, "monthly": 720}
MIN_ELAPSED_H = 0.25  # an average over the first minutes of a window says nothing
MIN_USED_PCT = 0.25   # below this a fast start is just a start
FRESH_LEFT_PCT = 0.6  # a short window with this much left has room to spend
SURPLUS_PCT = 0.15    # the long window would reset with at least this much unspent


def window_hours(w: dict) -> float | None:
    if w.get("hours"):
        return float(w["hours"])
    wid, label = str(w.get("window_id") or ""), str(w.get("label") or "").lower()
    if wid in WINDOW_HOURS:
        return WINDOW_HOURS[wid]
    for text, hours in (("5h", 5), ("5 h", 5), ("seman", 168), ("week", 168), ("mens", 720), ("month", 720)):  # english-ok: label text to match
        if text in label or text in wid:
            return hours
    return None


def _pace(w: dict, hours_left: float) -> tuple[float | None, bool]:
    """(share of the window spent per hour, estimated?)"""
    limit = w.get("limit") or 0
    if w.get("v_now") is not None and limit:
        return w["v_now"] / limit, bool(w.get("estimated_rate"))
    total = window_hours(w)
    elapsed = total - hours_left if total else None
    if elapsed is None or elapsed < MIN_ELAPSED_H or w.get("used_pct") is None:
        return None, True
    return w["used_pct"] / elapsed, True


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read(w: dict, now: datetime) -> dict | None:
    reset = lp.parse_time(w.get("reset_at"))
    if reset is None or reset <= now or w.get("used_pct") is None:
        return None
    hours = max((reset - now).total_seconds() / 3600, lp.MIN_HOURS)
    left = max(0.0, 1 - w["used_pct"])
    pace, estimated = _pace(w, hours)
    return {"w": w, "reset": reset, "hours": hours, "left": left, "pace": pace, "estimated": estimated,
            "length": window_hours(w), "dry": pace is not None and pace > 0 and left / pace < hours}


def _after(long: dict | None, extra: int) -> str:
    """What to do once the short window is back."""
    if long is None:
        return "normal"
    if long["dry"] and not extra:
        return "save"
    spend = (long["pace"] or 0.0) * long["hours"]
    return "accelerate" if long["left"] > 0 and (extra or long["left"] - spend >= SURPLUS_PCT) else "normal"


def for_subscription(sub: dict, now: datetime) -> dict | None:
    """The one alert this plan deserves now, or None."""
    if sub.get("policy") in ("UNLIMITED_BASELOAD", "BURN_FAST"):
        return None
    rows = [r for r in (_read(w, now) for w in sub.get("windows") or []) if r]
    if not rows:
        return None
    rows.sort(key=lambda r: r["length"] or 9999)
    long = rows[-1] if (rows[-1]["length"] or 0) > 24 else None
    short = next((r for r in rows if r is not long), None)
    extra = int(long["w"].get("extra_resets") or 0) if long else 0
    base = {"id": str(sub.get("id") or ""), "label": str(sub.get("label") or sub.get("id") or ""), "stale": bool(sub.get("stale"))}
    if long:
        base.update({"long_label": long["w"].get("label"), "long_left_pct": round(long["left"] * 100),
                     "long_reset_at": _iso(long["reset"]), "long_extra_resets": extra,
                     "long_fits_pct_per_day": round(long["left"] / long["hours"] * 24 * 100, 1)})

    spent = [r for r in rows if r["w"]["used_pct"] >= lp.ALERT_EXHAUSTED_PCT]
    if spent:
        r = max(spent, key=lambda x: x["reset"])
        return _sign({**base, "kind": "paused", "window": r["w"].get("label"), "left_pct": 0, "until": _iso(r["reset"]),
                      "window_extra_resets": int(r["w"].get("extra_resets") or 0),
                      "after": "normal" if r is long else _after(long, extra)})
    if short and short["dry"] and short["w"]["used_pct"] >= MIN_USED_PCT and not base["stale"]:
        return _sign({**base, "kind": "brake", "window": short["w"].get("label"), "left_pct": round(short["left"] * 100),
                      "until": _iso(short["reset"]), "dry_at": _iso(now + timedelta(hours=short["left"] / short["pace"])),
                      "pace_pct_per_hour": round(short["pace"] * 100, 1),
                      "fits_pct_per_hour": round(short["left"] / short["hours"] * 100, 1),
                      "estimated": short["estimated"], "after": _after(long, extra)})
    if long and long["dry"] and not extra and long["w"]["used_pct"] >= MIN_USED_PCT:
        return _sign({**base, "kind": "save", "window": long["w"].get("label"), "left_pct": round(long["left"] * 100),
                      "until": _iso(long["reset"]), "dry_at": _iso(now + timedelta(hours=long["left"] / long["pace"])),
                      "estimated": long["estimated"], "after": "normal"})
    if long and short and short["left"] >= FRESH_LEFT_PCT and not base["stale"] and _after(long, extra) == "accelerate":
        return _sign({**base, "kind": "accelerate", "window": short["w"].get("label"), "left_pct": round(short["left"] * 100),
                      "until": _iso(short["reset"]), "estimated": long["estimated"], "after": "normal"})
    return None


def _sign(alert: dict) -> dict:
    """A stable id per plan, kind and window cycle: a dismissed alert stays dismissed until things change."""
    raw = f"{alert['id']}|{alert['kind']}|{alert.get('window')}|{alert['until'][:15]}"  # ten-minute precision
    return {**alert, "key": hashlib.sha256(raw.encode()).hexdigest()[:12]}


_ORDER = {"brake": 0, "paused": 1, "save": 2, "accelerate": 3}


def build(subs: list[dict], now: datetime | None = None) -> list[dict]:
    """Alerts for every measured plan: what to hold first, what to spend last."""
    now = now or datetime.now(timezone.utc)
    found = [a for a in (for_subscription(s, now) for s in subs or []) if a]
    return sorted(found, key=lambda a: (_ORDER[a["kind"]], a.get("dry_at") or a["until"]))


# what an alert means for whoever decides to start more work on that plan (pace-advice.py, the queue)
ADVICE = {"paused": "wait_reset", "brake": "brake_now", "save": "brake", "accelerate": "accelerate"}


def for_agent(name: str, meta: dict, alerts: list[dict]) -> dict | None:
    """The alert of the plan an agent of a board runs on: by its `quota` or `executor`, else by name."""
    keys = [str(meta.get(k) or "").lower() for k in ("quota", "executor")] + [str(name).lower().split(" ")[0]]
    for key in [k for k in keys if k]:
        for a in alerts:
            if a["id"] == key or a["id"].startswith(key + "-"):
                return a
    return None
