#!/usr/bin/env python3
"""lib_pacing.py — Pacing Governor, phase 1: subscription telemetry contract and the pacing math.

Contract (schema_version "1.0"): {"schema_version", "updated_at", "subscriptions": [{id, label,
provider, tier, policy, unit, reserve_pct, agent_cutoff_pct, windows: [{window_id, label, limit,
used, reset_at, burn_rate_1h | burn_rate_24h}]}]}. Two windows = mixed reset (e.g. 5 h + weekly).

Per window (pure functions, `now` passed in):
  Q_useful   = max(0, limit * (1 - reserve_pct) - used)
  V_target   = Q_useful / hours_to_reset                      (units per hour)
  V_now      = burn_rate_1h, or burn_rate_24h / 24            (units per hour)
  PI         = V_now / V_target   (V_now = 0 -> PI 0; Q_useful = 0 -> red, PI = None)
  ETA_tank   = Q_useful / V_now   (hours; None when V_now = 0: never runs dry at this pace)
Zones: blue PI < 0.75 · green 0.75..1.05 · yellow ..1.25 · red > 1.25 or Q_useful = 0
(BURN_FAST: blue below 0.75, else "nitro" — burning fast is the point; red only when exhausted).
Per subscription: effective PI = max over windows (the most restrictive window governs).

Policies: ZERO_DEPLETION and PACE_TO_RESET alarm when the tank runs dry before the reset;
BURN_FAST is meant to run dry (only "exhausted" is red, a slow pace is blue = wasted);
UNLIMITED_BASELOAD has no pace (zone "base").

Resilience (RNF-02): `TelemetrySource` keeps the last valid state; a missing or broken file, or an
old `updated_at`, marks the state stale with the reason instead of dropping it.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1.0"
POLICIES = ("ZERO_DEPLETION", "PACE_TO_RESET", "BURN_FAST", "UNLIMITED_BASELOAD")
TIERS = ("TIER_1_FRONTIER", "TIER_2_WORK", "TIER_3_FREE", "TIER_4_LOCAL")
ZONE_BLUE_MAX = 0.75
ZONE_GREEN_MAX = 1.05
ZONE_YELLOW_MAX = 1.25
MIN_HOURS = 1 / 60  # a reset in under a minute counts as one minute (no division by zero)
DEFAULT_STALE_AFTER_S = 15 * 60
ALERT_WARN_PCT = 0.80
ALERT_EXHAUSTED_PCT = 1.00


def parse_time(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _num(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def zone_for(pi: float | None, q_useful: float, policy: str) -> str:
    if policy == "UNLIMITED_BASELOAD":
        return "base"
    if q_useful <= 0:
        return "red"
    if pi is None:
        return "unknown"
    if policy == "BURN_FAST":
        return "blue" if pi < ZONE_BLUE_MAX else "nitro"  # meant to run dry: fast is fine
    if pi < ZONE_BLUE_MAX:
        return "blue"
    if pi <= ZONE_GREEN_MAX:
        return "green"
    if pi <= ZONE_YELLOW_MAX:
        return "yellow"
    return "red"


CLOCK_TOLERANCE_S = 300  # two machines may disagree on the time by a little


def window_metrics(window: dict, reserve_pct: float, policy: str, now: datetime) -> dict:
    """PI, ETA and zone for one window. Never raises on numbers: bad input gives zone 'unknown'."""
    limit = _num(window.get("limit")) or 0.0
    used = _num(window.get("used")) or 0.0
    reset_at = parse_time(window.get("reset_at"))
    if _num(window.get("burn_rate_1h")) is not None:
        v_now = _num(window["burn_rate_1h"])
    elif _num(window.get("burn_rate_24h")) is not None:
        v_now = _num(window["burn_rate_24h"]) / 24
    else:
        v_now = None
    # extra resets the owner can trigger before the scheduled one (e.g. GLM's weekly resets) each
    # refill the window, so they add whole limits to what can still be spent before the reset
    extra = max(0.0, _num(window.get("extra_resets")) or 0.0)
    q_useful = max(0.0, limit * (1 - reserve_pct) + limit * extra - used)
    hours_to_reset = None
    reset_passed = reset_at is not None and reset_at <= now
    if reset_at is not None:
        hours_to_reset = max((reset_at - now).total_seconds() / 3600, MIN_HOURS)
    v_target = q_useful / hours_to_reset if hours_to_reset else None
    if policy == "UNLIMITED_BASELOAD" or reset_passed:
        pi = None  # past its reset the reading describes the old cycle: wait for a fresh one
    elif q_useful <= 0:
        pi = None
    elif v_now is None or v_target is None:
        pi = None
    elif v_now == 0:
        pi = 0.0
    else:
        pi = v_now / v_target
    eta_hours = (q_useful / v_now) if (v_now and v_now > 0) else (0.0 if q_useful <= 0 else None)
    dry_before_reset = (not reset_passed and eta_hours is not None and hours_to_reset is not None
                        and eta_hours < hours_to_reset)
    used_pct = round(used / limit, 4) if limit else None
    remaining_pct = round(1.0 - used_pct, 4) if used_pct is not None else None
    # past the reset, the reading describes the old cycle: it must not hold work back in the new one
    exhausted = used_pct is not None and not reset_passed and used_pct >= ALERT_EXHAUSTED_PCT
    if used_pct is None or reset_passed:
        alert = None
    elif exhausted:
        alert = "exhausted"
    elif used_pct >= ALERT_WARN_PCT:
        alert = "warning"
    else:
        alert = None
    return {
        "window_id": str(window.get("window_id", "")),
        "label": str(window.get("label", window.get("window_id", ""))),
        "limit": limit, "used": used,
        "used_pct": used_pct,
        "remaining_pct": remaining_pct,
        "exhausted": exhausted,
        "alert": alert,
        "reset_at": reset_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if reset_at else None,
        "hours_to_reset": round(hours_to_reset, 4) if hours_to_reset is not None else None,
        "q_useful": round(q_useful, 4),
        "v_now": round(v_now, 6) if v_now is not None else None,
        "v_target": round(v_target, 6) if v_target is not None else None,
        "pi": round(pi, 4) if pi is not None else None,
        "eta_hours": round(eta_hours, 4) if eta_hours is not None else None,
        "dry_before_reset": dry_before_reset,
        "alarm": dry_before_reset and policy in ("ZERO_DEPLETION", "PACE_TO_RESET"),
        "zone": "unknown" if reset_passed and policy != "UNLIMITED_BASELOAD" else zone_for(pi, q_useful, policy),
        "reset_passed": reset_passed,
        "estimated_rate": bool(window.get("rate_estimated")),
        "extra_resets": int(extra),
    }


_ZONE_RANK = {"base": 0, "unknown": 1, "blue": 2, "nitro": 3, "green": 3, "yellow": 4, "red": 5}


def subscription_metrics(sub: dict, now: datetime) -> dict:
    policy = sub.get("policy") if sub.get("policy") in POLICIES else "PACE_TO_RESET"
    reserve = _num(sub.get("reserve_pct"))
    reserve = min(max(reserve if reserve is not None else 0.0, 0.0), 1.0)
    cutoff = _num(sub.get("agent_cutoff_pct"))
    cutoff = min(max(cutoff if cutoff is not None else 1.0, 0.0), 1.0)
    windows = [window_metrics(w, reserve, policy, now) for w in sub.get("windows") or []
               if isinstance(w, dict)]
    pis = [w["pi"] for w in windows if w["pi"] is not None]
    governing = None
    if windows:
        # the most restrictive window governs: red/exhausted first, then the highest PI
        governing = max(range(len(windows)),
                        key=lambda i: (_ZONE_RANK[windows[i]["zone"]] == 5,
                                       windows[i]["pi"] if windows[i]["pi"] is not None else -1))
    if policy == "UNLIMITED_BASELOAD":
        zone = "base"
    else:
        zone = windows[governing]["zone"] if governing is not None else "unknown"
    agent_blocked = any(w["used_pct"] is not None and not w["reset_passed"] and w["used_pct"] >= cutoff for w in windows) \
        if cutoff < 1.0 else False
    alerts = [w["alert"] for w in windows]
    alert = "exhausted" if "exhausted" in alerts else ("warning" if "warning" in alerts else None)
    exhausted = any(w["exhausted"] for w in windows)
    return {
        "id": str(sub.get("id", "")), "label": str(sub.get("label", sub.get("id", ""))),
        "provider": str(sub.get("provider", "")), "tier": str(sub.get("tier", "")),
        "policy": policy, "unit": str(sub.get("unit", "")),
        "reserve_pct": reserve, "agent_cutoff_pct": cutoff,
        "source": str(sub.get("source", "file")),
        "windows": windows,
        "pi_effective": max(pis) if pis else None,
        "governing_window": windows[governing]["window_id"] if governing is not None else None,
        "zone": zone,
        "agent_blocked": agent_blocked,
        "alarm": any(w["alarm"] for w in windows),
        "alert": alert,
        "exhausted": exhausted,
    }


def validate(doc) -> tuple[list[dict], list[str]]:
    """Subscriptions that pass the contract, plus one message per problem (bad ones are skipped)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return [], ["the document is not a JSON object"]
    if str(doc.get("schema_version", "")) != SCHEMA_VERSION:
        errors.append(f"schema_version is {doc.get('schema_version')!r}, expected {SCHEMA_VERSION!r}")
    subs = doc.get("subscriptions")
    if not isinstance(subs, list):
        return [], errors + ["subscriptions must be a list"]
    good = []
    for i, sub in enumerate(subs):
        where = f"subscriptions[{i}]"
        if not isinstance(sub, dict) or not sub.get("id"):
            errors.append(f"{where}: needs an id")
            continue
        where = f"{where} ({sub['id']})"
        if sub.get("policy") not in POLICIES:
            errors.append(f"{where}: policy must be one of {', '.join(POLICIES)}")
            continue
        windows = sub.get("windows")
        if sub["policy"] != "UNLIMITED_BASELOAD" and (not isinstance(windows, list) or not windows):
            errors.append(f"{where}: needs at least one window")
            continue
        bad = False
        for j, w in enumerate(windows or []):
            if not isinstance(w, dict) or _num(w.get("limit")) is None or _num(w.get("used")) is None \
                    or parse_time(w.get("reset_at")) is None:
                errors.append(f"{where}.windows[{j}]: needs numeric limit and used and an ISO reset_at")
                bad = True
        if not bad:
            good.append(sub)
    return good, errors


def evaluate(subs: list[dict], now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    return [subscription_metrics(s, now) for s in subs]


class TelemetrySource:
    """Reads the subscriptions JSON; keeps the last valid state when the file goes bad (RNF-02)."""

    def __init__(self, path: Path, stale_after_s: int = DEFAULT_STALE_AFTER_S) -> None:
        self.path = Path(path)
        self.stale_after_s = stale_after_s
        self.last_good: dict | None = None
        self.last_mtime: float | None = None

    def read(self, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        problem = None
        try:
            mtime = self.path.stat().st_mtime
            if self.last_good is None or mtime != self.last_mtime:
                doc = json.loads(self.path.read_text(encoding="utf-8"))
                subs, errors = validate(doc)
                if subs or not errors:
                    self.last_good = {"doc": doc, "subs": subs, "errors": errors}
                    self.last_mtime = mtime
                else:
                    problem = "the file has no valid subscription: " + "; ".join(errors[:3])
        except FileNotFoundError:
            problem = f"{self.path} not found"
        except (OSError, ValueError) as exc:
            problem = f"could not read {self.path.name}: {exc}"
        if self.last_good is None:
            return {"ok": problem is None, "subscriptions": [], "errors": [problem] if problem else [],
                    "stale": True, "stale_reason": problem, "updated_at": None}
        updated = parse_time(self.last_good["doc"].get("updated_at"))
        stale_reason = problem
        if stale_reason is None and (updated is None or
                                     (now - updated).total_seconds() > self.stale_after_s):
            stale_reason = "telemetry is old (updated_at " + (
                self.last_good["doc"].get("updated_at") or "missing") + ")"
        if stale_reason is None and (updated - now).total_seconds() > CLOCK_TOLERANCE_S:
            stale_reason = f"telemetry is dated in the future (updated_at {self.last_good['doc'].get('updated_at')})"
        return {
            "ok": True, "subscriptions": list(self.last_good["subs"]),
            "errors": list(self.last_good["errors"]) + ([problem] if problem else []),
            "stale": stale_reason is not None, "stale_reason": stale_reason,
            "updated_at": updated.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if updated else None,
        }
