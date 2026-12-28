#!/usr/bin/env python3
"""lib_pacing_sources.py — where the cockpit's subscription telemetry comes from.

1. The owner's JSON (contract in lib_pacing.py): ORACFIT_SUBSCRIPTIONS, else
   ~/.config/llms-surf/subscriptions.json. Without it there is no reading at all: the cockpit must
   show "no reading", never fake example accounts.
2. Real Antigravity quota: each machine queue of the agy-ponte checkout writes _cota.json (percent
   left in the 5-hour and weekly windows, and when each resets). The burn rate is not in that file,
   so it is measured from the file's own git history: the change in percent used over the last hour
   (5-hour window) or the last day (weekly window), within the same reset cycle.
   An entry in the owner's JSON with the same id (antigravity-<machine>) overrides label, tier,
   policy, reserve_pct and agent_cutoff_pct.
"""
from __future__ import annotations

import json
import os
import threading
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import lib_delegations as dl
import lib_pacing as lp

OVERRIDABLE = ("label", "tier", "policy", "reserve_pct", "agent_cutoff_pct", "provider")
# english-ok-begin: keys of the queue's _cota.json
K_WEEKLY_LEFT, K_5H_LEFT, K_RESET_WEEKLY, K_RESET_5H, K_UPDATED = (
    "semanal_pct", "cinco_horas_pct", "renova_semanal", "renova_5h", "atualizado_em")
# english-ok-end
HISTORY_HOURS = 26
HISTORY_MAX_COMMITS = 120

_sources: dict[str, lp.TelemetrySource] = {}
_history_cache: dict[tuple[str, str], list[tuple[datetime, dict]]] = {}


def owner_file() -> Path:
    env = os.environ.get("ORACFIT_SUBSCRIPTIONS")
    return Path(env).expanduser() if env else Path.home() / ".config" / "llms-surf" / "subscriptions.json"


def read_file_source(now: datetime) -> dict:
    path = owner_file()
    src = _sources.setdefault(str(path), lp.TelemetrySource(path))
    out = src.read(now)
    for s in out["subscriptions"]:
        s.setdefault("source", "file")
    return {"name": "file", "path": str(path), **out}


def _git(repo: Path, *args: str) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def quota_history(repo: Path, rel_path: str, now: datetime) -> list[tuple[datetime, dict]]:
    """(time, _cota.json) snapshots from git, oldest first, cached until the file gets a new commit."""
    last = _git(repo, "log", "-1", "--format=%H", "--", rel_path).strip()
    if not last:
        return []
    key = (f"{repo}:{rel_path}", last)
    if key in _history_cache:
        return _history_cache[key]
    since = (now - timedelta(hours=HISTORY_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for line in _git(repo, "log", f"--since={since}", f"-{HISTORY_MAX_COMMITS}", "--format=%H %cI",
                     "--", rel_path).splitlines():
        sha, _, when = line.partition(" ")
        body = _git(repo, "show", f"{sha}:{rel_path}")
        try:
            doc = json.loads(body)
        except ValueError:
            continue
        t = lp.parse_time(doc.get(K_UPDATED)) or lp.parse_time(when)
        if t is not None and isinstance(doc, dict):
            out.append((t, doc))
    out.sort(key=lambda x: x[0])
    _history_cache.clear()  # one entry per file is enough
    _history_cache[key] = out
    return out


def _used(doc: dict, left_key: str) -> float | None:
    v = doc.get(left_key)
    return 100.0 - float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def burn_rate(history: list[tuple[datetime, dict]], current: dict, now: datetime, left_key: str,
              reset_key: str, lookback_h: float) -> float | None:
    """Percent used per hour over the lookback, inside the current reset cycle; None if unknown."""
    used_now = _used(current, left_key)
    t_now = lp.parse_time(current.get(K_UPDATED)) or now
    if used_now is None:
        return None
    reset_now = current.get(reset_key)
    oldest = None
    for t, doc in history:
        if t >= t_now or (t_now - t).total_seconds() > lookback_h * 3600:
            continue
        if doc.get(reset_key) != reset_now:
            continue  # a different cycle: the window reset in between
        u = _used(doc, left_key)
        if u is not None:
            oldest = (t, u)
            break
    if oldest is None:
        return None
    hours = (t_now - oldest[0]).total_seconds() / 3600
    if hours < 5 / 60:
        return None
    return max(0.0, (used_now - oldest[1]) / hours)


def agy_subscriptions(repo: Path | None, overrides: dict[str, dict], now: datetime) -> list[dict]:
    if repo is None:
        return []
    out = []
    for machine, _tasks, answers in dl.agy_queues(Path(repo)):
        path = answers / "_cota.json"
        current = dl._read_json(path)
        if not current or (current.get(K_5H_LEFT) is None and current.get(K_WEEKLY_LEFT) is None):
            continue
        rel = str(path.relative_to(repo))
        history = quota_history(Path(repo), rel, now)
        windows = []
        for wid, label, left, reset, lookback, rate_key in (
                ("short_5h", "Janela 5h", K_5H_LEFT, K_RESET_5H, 1.0, "burn_rate_1h"),  # english-ok: UI label
                ("weekly", "Semanal", K_WEEKLY_LEFT, K_RESET_WEEKLY, 24.0, "burn_rate_24h")):  # english-ok: UI label
            used = _used(current, left)
            reset_at = dl._to_utc(current.get(reset))
            if used is None or not reset_at:
                continue
            rate = burn_rate(history, current, now, left, reset, lookback)
            w = {"window_id": wid, "label": label, "limit": 100, "used": round(used, 2),
                 "reset_at": reset_at, "rate_estimated": True}
            if rate is not None:
                w[rate_key] = round(rate * (24 if rate_key == "burn_rate_24h" else 1), 4)
            windows.append(w)
        if not windows:
            continue
        sub = {"id": f"antigravity-{machine}", "label": f"Antigravity ({machine})",
               "provider": "google", "tier": "TIER_2_WORK", "policy": "PACE_TO_RESET",
               "unit": "pct", "reserve_pct": 0.05, "agent_cutoff_pct": 0.95,
               "windows": windows, "source": f"agy-ponte ({machine})",
               "updated_at": dl._to_utc(current.get(K_UPDATED)) or None}
        for k in OVERRIDABLE:
            if k in overrides.get(sub["id"], {}):
                sub[k] = overrides[sub["id"]][k]
        out.append(sub)
    return out


# ── Codex (OpenAI) ──────────────────────────────────────────────────────────
# The Codex CLI writes every session to ~/.codex/sessions/YYYY/MM/DD/*.jsonl.
# Its token_count events carry the plan's rate limits as the backend reports
# them: {"primary"|"secondary": {"used_percent", "window_minutes", "resets_at"}}
# (codex-rs/protocol RateLimitSnapshot). That is a real reading, but it only
# moves while Codex runs, so an idle Codex shows its last known state.
CODEX_SCAN_FILES = 60
CODEX_SCAN_DAYS = 8
CODEX_STALE_AFTER_S = 6 * 3600
_codex_cache: dict[str, tuple[float, list]] = {}


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _codex_window(raw, t: datetime) -> dict | None:
    if not isinstance(raw, dict):
        return None
    used = raw.get("used_percent")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return None
    reset = raw.get("resets_at")
    if isinstance(reset, (int, float)) and not isinstance(reset, bool):
        reset_at = datetime.fromtimestamp(reset, timezone.utc)
    elif isinstance(raw.get("resets_in_seconds"), (int, float)):  # older CLIs
        reset_at = t + timedelta(seconds=raw["resets_in_seconds"])
    else:
        reset_at = lp.parse_time(reset) if isinstance(reset, str) else None
    if reset_at is None:
        return None
    return {"used": float(used), "minutes": raw.get("window_minutes"), "reset_at": reset_at}


def codex_readings(home: Path, now: datetime) -> list[dict]:
    """Rate-limit readings from the newest Codex session files, oldest first."""
    root = home / "sessions"
    if not root.is_dir():
        return []
    cutoff = now.timestamp() - CODEX_SCAN_DAYS * 86400
    files = []
    for f in root.rglob("*.jsonl"):
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        if m >= cutoff:
            files.append((m, f))
    files.sort(reverse=True)
    files = files[:CODEX_SCAN_FILES]
    key = "|".join(f"{f}:{m}" for m, f in files)
    if key in _codex_cache:
        return _codex_cache[key][1]
    out = []
    for _m, f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"rate_limits"' not in line:
                continue
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            payload = doc.get("payload") if isinstance(doc.get("payload"), dict) else doc
            rl = payload.get("rate_limits") if isinstance(payload, dict) else None
            t = lp.parse_time(doc.get("timestamp"))
            if not isinstance(rl, dict) or t is None:
                continue
            if rl.get("limit_id") not in (None, "codex"):
                continue  # a per-model alias, not the plan's own limit
            out.append({"t": t, "primary": _codex_window(rl.get("primary"), t),
                        "secondary": _codex_window(rl.get("secondary"), t)})
    out.sort(key=lambda r: r["t"])
    _codex_cache.clear()
    _codex_cache[key] = (now.timestamp(), out)
    return out


def _codex_rate(readings: list[dict], slot: str, lookback_h: float) -> float | None:
    last = readings[-1]
    cur = last[slot]
    for r in readings:
        w = r[slot]
        if w is None or (last["t"] - r["t"]).total_seconds() > lookback_h * 3600:
            continue
        if abs((w["reset_at"] - cur["reset_at"]).total_seconds()) > 300:
            continue  # another cycle
        hours = (last["t"] - r["t"]).total_seconds() / 3600
        if hours < 5 / 60:
            return None
        return max(0.0, (cur["used"] - w["used"]) / hours)
    return None


def codex_subscriptions(overrides: dict[str, dict], now: datetime) -> list[dict]:
    readings = codex_readings(codex_home(), now)
    if not readings:
        return []
    last = readings[-1]
    windows = []
    for slot in ("primary", "secondary"):
        w = last[slot]
        if w is None:
            continue
        minutes = w["minutes"]
        short = (slot == "primary") if not isinstance(minutes, int) else minutes <= 6 * 60
        wid, label, lookback, rate_key = (("short_5h", "Janela 5h", 1.0, "burn_rate_1h") if short  # english-ok: UI label
                                          else ("weekly", "Semanal", 24.0, "burn_rate_24h"))  # english-ok: UI label
        rate = _codex_rate(readings, slot, lookback)
        win = {"window_id": wid, "label": label, "limit": 100, "used": round(min(w["used"], 100.0), 2),
               "reset_at": w["reset_at"].strftime("%Y-%m-%dT%H:%M:%SZ"), "rate_estimated": True}
        if rate is not None:
            win[rate_key] = round(rate * (24 if rate_key == "burn_rate_24h" else 1), 4)
        windows.append(win)
    if not windows:
        return []
    sub = {"id": "codex", "label": "Codex (OpenAI)", "provider": "openai", "tier": "TIER_2_WORK",
           "policy": "PACE_TO_RESET", "unit": "pct", "reserve_pct": 0.05, "agent_cutoff_pct": 0.95,
           "windows": windows, "source": "codex-sessions",
           "updated_at": last["t"].strftime("%Y-%m-%dT%H:%M:%SZ")}
    for k in OVERRIDABLE:
        if k in overrides.get("codex", {}):
            sub[k] = overrides["codex"][k]
    return [sub]


# ── GitHub Copilot ───────────────────────────────────────────────────────────
# `gh api copilot_internal/user` reports the account's Copilot quota. The CLI is
# run by argv (never a shell) with a short timeout; the token stays inside gh and
# never enters this process. Only the premium bucket's used/remaining percentage
# and the reset date are kept — never raw stdout, tokens, or headers.
COPILOT_CACHE_S = 60
_copilot_cache: dict[str, tuple[float, dict | None]] = {}
_copilot_good: dict | None = None


def _copilot_used(premium: dict) -> float | None:
    """Used percent from the premium bucket; None when unlimited or unreadable."""
    if not isinstance(premium, dict) or premium.get("unlimited"):
        return None
    used = premium.get("used_percent")
    if isinstance(used, (int, float)) and not isinstance(used, bool):
        return float(used)
    remaining = premium.get("percent_remaining")
    if isinstance(remaining, (int, float)) and not isinstance(remaining, bool):
        return 100.0 - float(remaining)
    entitlement = premium.get("entitlement")
    left = premium.get("remaining")
    if isinstance(entitlement, (int, float)) and not isinstance(entitlement, bool) \
            and isinstance(left, (int, float)) and not isinstance(left, bool) and entitlement > 0:
        return 100.0 * (float(entitlement) - float(left)) / float(entitlement)
    return None


def _copilot_reset(doc: dict, premium: dict) -> datetime | None:
    reset = doc.get("quota_reset_date_utc") or doc.get("quota_reset_date")
    if isinstance(reset, str):
        t = lp.parse_time(reset)
        if t is not None:
            return t
    at = premium.get("quota_reset_at") if isinstance(premium, dict) else None
    if isinstance(at, (int, float)) and not isinstance(at, bool) and at > 0:
        return datetime.fromtimestamp(at, timezone.utc)
    return None


def _copilot_read(now: datetime) -> dict | None:
    """Fetch the Copilot quota once per cache window; None on error or absent login/field."""
    hit = _copilot_cache.get("copilot")
    if hit and time.monotonic() - hit[0] < COPILOT_CACHE_S:
        return hit[1]
    reading = None
    try:
        proc = subprocess.run(["gh", "api", "copilot_internal/user"],
                              capture_output=True, text=True, timeout=10,
                              encoding="utf-8", errors="replace")
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is not None and proc.returncode == 0:
        try:
            doc = json.loads(proc.stdout)
        except ValueError:
            doc = None
        if isinstance(doc, dict):
            snapshots = doc.get("quota_snapshots")
            premium = snapshots.get("premium_interactions") if isinstance(snapshots, dict) else None
            premium = premium if isinstance(premium, dict) else doc  # older flat shape
            used = _copilot_used(premium)
            reset_at = _copilot_reset(doc, premium)
            if used is not None and reset_at is not None:
                reading = {"used": min(max(used, 0.0), 100.0), "reset_at": reset_at,
                           "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    _copilot_cache["copilot"] = (time.monotonic(), reading)
    return reading


def copilot_subscriptions(now: datetime) -> list[dict]:
    """The Copilot quota as one monthly window; keeps the last good reading as stale."""
    global _copilot_good
    reading = _copilot_read(now)
    if reading is None:
        if _copilot_good is None:
            return []
        reading = _copilot_good
        stale, stale_reason = True, "não consegui ler a cota do Copilot agora"  # english-ok: UI text
    else:
        _copilot_good = reading
        stale, stale_reason = False, None
    reset_iso = reading["reset_at"].strftime("%Y-%m-%dT%H:%M:%SZ")
    window = {"window_id": "monthly", "label": "Mensal", "limit": 100,  # english-ok: UI label
              "used": round(reading["used"], 2), "reset_at": reset_iso, "rate_estimated": True}
    if not stale:  # the burn rate comes from our own samples of the premium bucket (estimated)
        rate = _sampled_rate(_record_sample("copilot", "monthly", float(reading["used"]), reset_iso, now), 24.0)
        if rate is not None:
            window["burn_rate_24h"] = round(rate * 24, 4)
    return [{"id": "copilot", "label": "GitHub Copilot", "provider": "github",
             "tier": "TIER_2_WORK", "policy": "PACE_TO_RESET", "unit": "pct",
             "reserve_pct": 0.05, "agent_cutoff_pct": 0.95, "windows": [window],
             "source": "gh-copilot", "updated_at": reading["checked_at"],
             "stale": stale, "stale_reason": stale_reason}]


# ── prepaid balances (no reset window, so no pace gauge) ────────────────────
# DeepSeek's API reports the account balance at /user/balance. The key comes from the panel's
# secrets file and is sent only to DeepSeek's own HTTPS address; only the amounts are kept.
BALANCE_CACHE_S = 300
_balance_cache: dict[str, tuple[float, dict]] = {}


def _deepseek_balance(now: datetime) -> dict | None:
    try:
        import lib_secrets
        key = lib_secrets._read(lib_secrets.secrets_path()).get("DEEPSEEK_API_KEY", "")
    except Exception:  # noqa: BLE001 - no secrets module or file: no balance card
        return None
    if not key:
        return None
    hit = _balance_cache.get("deepseek")
    if hit and time.monotonic() - hit[0] < BALANCE_CACHE_S:
        return hit[1]
    import urllib.error
    import urllib.request
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": f"Bearer {key}", "Accept": "application/json",
                                          "User-Agent": "llms-surf-panel"})
    out = {"id": "deepseek", "label": "DeepSeek API", "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            doc = json.loads(resp.read().decode("utf-8"))
        infos = doc.get("balance_infos") or []
        info = next((i for i in infos if i.get("currency") == "USD"), infos[0] if infos else {})
        out.update({"ok": True, "available": bool(doc.get("is_available")),
                    "currency": info.get("currency"), "total": info.get("total_balance"),
                    "topped_up": info.get("topped_up_balance"), "granted": info.get("granted_balance")})
    except urllib.error.HTTPError as exc:
        out.update({"ok": False, "error": f"HTTP {exc.code}"})
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out.update({"ok": False, "error": type(exc).__name__})
    _balance_cache["deepseek"] = (time.monotonic(), out)
    return out


def balances(now: datetime) -> list[dict]:
    return [b for b in (_deepseek_balance(now),) if b]


# ── GLM Coding Plan (Z.ai) ──────────────────────────────────────────────────
# Z.ai reports the plan's limits at /api/monitor/usage/quota/limit (raw key in Authorization):
# TOKENS_LIMIT entries with `number` × `unit` as the window, `percentage` used and
# `nextResetTime`. There is no rate in the answer, so readings are sampled to a small local file
# and the burn rate is measured between samples of the same reset cycle (marked estimated).
GLM_QUOTA_URL = "https://api.z.ai/api/monitor/usage/quota/limit"
UNIT_HOURS = {3: 1, 4: 24, 6: 168, 5: 720}  # 3 hours, 4 days, 6 weeks, 5 months (as Z.ai numbers them)
QUOTA_CACHE_S = 120
_quota_cache: dict[str, tuple[float, list]] = {}


def samples_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "llms-surf" / "quota-samples.jsonl"


def _record_sample(source: str, wid: str, used: float, reset_at: str, now: datetime) -> list[tuple[datetime, float]]:
    path = samples_path()
    rows: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # one damaged line must not erase the history of every plan
        if isinstance(row, dict):
            rows.append(row)
    cutoff = now - timedelta(hours=HISTORY_HOURS)
    rows = [r for r in rows if (lp.parse_time(r.get("t")) or cutoff) > cutoff]
    mine = [r for r in rows if r.get("src") == source and r.get("w") == wid and r.get("reset") == reset_at]
    if not mine or (now - lp.parse_time(mine[-1]["t"])).total_seconds() >= 240 or mine[-1].get("used") != used:
        rows.append({"src": source, "w": wid, "reset": reset_at, "used": used,
                     "t": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # The panel and the scripts share this file: replace it whole, so no reader sees half of it.
            temp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
            temp.write_text("".join(json.dumps(r) + "\n" for r in rows[-2000:]), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            pass
        mine = [r for r in rows if r.get("src") == source and r.get("w") == wid and r.get("reset") == reset_at]
    return [(lp.parse_time(r["t"]), float(r["used"])) for r in mine]


def _sampled_rate(points: list[tuple[datetime, float]], lookback_h: float) -> float | None:
    if len(points) < 2:
        return None
    t_now, u_now = points[-1]
    for t, u in points:
        if (t_now - t).total_seconds() <= lookback_h * 3600:
            hours = (t_now - t).total_seconds() / 3600
            return None if hours < 5 / 60 else max(0.0, (u_now - u) / hours)
    return None


def _to_reset(value) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(secs, timezone.utc)
    if isinstance(value, str):
        t = lp.parse_time(value)
        if t is None:
            try:
                t = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=8)))
            except ValueError:
                return None
        return t
    return None


def _find_limits(doc) -> list[dict]:
    if isinstance(doc, list):
        if doc and all(isinstance(x, dict) and "percentage" in x for x in doc):
            return doc
        for x in doc:
            found = _find_limits(x)
            if found:
                return found
    elif isinstance(doc, dict):
        for v in doc.values():
            found = _find_limits(v)
            if found:
                return found
    return []


def extras_path() -> Path:
    """The owner's extra resets per plan (not a secret): {"glm": {"extra_resets": {"weekly": 1}}} gives
    them per window; a plain number counts for every window of the plan."""
    env = os.environ.get("ORACFIT_QUOTA_EXTRAS")
    return Path(env).expanduser() if env else Path.home() / ".config" / "llms-surf" / "quota-extras.json"


def extra_resets(plan_id: str, window_id: str = "") -> int:
    """How many extra resets the owner said this window has; 0 when the file or the entry is missing."""
    try:
        doc = json.loads(extras_path().read_text(encoding="utf-8"))
        value = (doc.get(plan_id) or {}).get("extra_resets", 0)
        if isinstance(value, dict):
            value = value.get(window_id, 0)
        return max(0, int(value)) if not isinstance(value, bool) else 0
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def glm_subscriptions(now: datetime) -> list[dict]:
    try:
        import lib_secrets
        key = lib_secrets._read(lib_secrets.secrets_path()).get("ZAI_API_KEY", "")
    except Exception:  # noqa: BLE001
        return []
    if not key:
        return []
    hit = _quota_cache.get("glm")
    if hit and time.monotonic() - hit[0] < QUOTA_CACHE_S:
        limits = hit[1]
    else:
        import urllib.error
        import urllib.request
        req = urllib.request.Request(GLM_QUOTA_URL, headers={"Authorization": key, "Accept": "application/json",
                                                             "User-Agent": "llms-surf-panel"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                limits = _find_limits(json.loads(resp.read().decode("utf-8")))
        except (urllib.error.URLError, OSError, ValueError):
            limits = []
        _quota_cache["glm"] = (time.monotonic(), limits)
    windows = []
    for lim in limits:
        if str(lim.get("type")) != "TOKENS_LIMIT":
            continue
        pct = lim.get("percentage")
        reset = _to_reset(lim.get("nextResetTime"))
        hours = UNIT_HOURS.get(lim.get("unit"), 0) * (lim.get("number") or 0)
        if not isinstance(pct, (int, float)) or reset is None or not hours:
            continue
        short = hours <= 6
        wid = "short_5h" if short else ("weekly" if hours <= 168 else "monthly")
        label = f"Janela {hours}h" if short else ("Semanal" if hours <= 168 else "Mensal")  # english-ok: UI label
        reset_iso = reset.strftime("%Y-%m-%dT%H:%M:%SZ")
        points = _record_sample("glm", wid, float(pct), reset_iso, now)
        rate = _sampled_rate(points, 1.0 if short else 24.0)
        w = {"window_id": wid, "label": label, "limit": 100, "used": round(float(pct), 2),
             "reset_at": reset_iso, "rate_estimated": True}
        if wid in ("weekly", "short_5h"):  # the owner may spend a reset on either window
            w["extra_resets"] = extra_resets("glm", wid)
        if rate is not None:
            if short:
                w["burn_rate_1h"] = round(rate, 4)
            else:
                w["burn_rate_24h"] = round(rate * 24, 4)
        windows.append(w)
    if not windows:
        return []
    return [{"id": "glm", "label": "GLM Coding Plan (Z.ai)", "provider": "zai", "tier": "TIER_2_WORK",
             "policy": "PACE_TO_RESET", "unit": "pct", "reserve_pct": 0.05, "agent_cutoff_pct": 0.95,
             "windows": windows, "source": "zai-quota", "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}]


def unmetered_providers(sub_ids: list[str], skip: tuple[str, ...] = ()) -> list[dict]:
    """Plans with no meter at all (OpenCode Go, Cursor, custom plans) — never a zero quota.

    A provider whose `meter` key is "quota" or "balance" has a reading of its own in the cockpit;
    when that reading is missing the cockpit reports "no reading" for that source, so it must not
    show up here as "no meter". Plans without a `meter` key genuinely have no meter.
    """
    try:
        import lib_secrets
        provs = lib_secrets.providers()
    except Exception:  # noqa: BLE001 - the cockpit must still render without this list
        return []
    out = []
    for p in provs:
        pid = str(p.get("id", ""))
        if p.get("meter") or pid in skip \
                or any(sid == pid or sid.startswith(pid + "-") for sid in sub_ids):
            continue
        quota = p.get("quota", "")
        if not quota and (p.get("limit") or p.get("renews")):
            quota = " · ".join(x for x in (p.get("limit"), ("renova " + p["renews"]) if p.get("renews") else "") if x)  # english-ok: UI text
        out.append({"id": pid, "label": p.get("label", pid), "quota": quota})
    return out


# ── RTX 3090 (noel-gpu) ────────────────────────────────────────────────────
# The remote GPU is probed over SSH: `ssh -F ~/.ssh/config.d/noel-gpu noel-gpu
# nvidia-smi`, run by argv (never a shell) with a short timeout. Only the
# derived state is kept — gpu model, utilization, memory and a process count —
# never the raw nvidia-smi text. A stopped GPU (confirmed idle) is a real
# state; an SSH failure or timeout is "no reading", never "stopped".
GPU_SSH_CONFIG = "~/.ssh/config.d/noel-gpu"
GPU_SSH_HOST = "noel-gpu"
GPU_SSH_CMD = "nvidia-smi"
GPU_SSH_TIMEOUT_S = 10
GPU_CACHE_S = 15
GPU_STALE_AFTER_S = 15 * 60
_gpu_cache: dict[str, tuple[float, dict | None, str | None]] = {}
_gpu_good: dict | None = None

_PROC_ROW = re.compile(r"^\|\s*\d+\s+(?:N/A|\d+)\s+(?:N/A|\d+)\s+\d+\s+[CG]\s+")


def gpu_ssh_argv() -> list[str]:
    """The SSH invocation as an argv list: `-F` config, host, then nvidia-smi."""
    return ["ssh", "-F", os.path.expanduser(GPU_SSH_CONFIG), GPU_SSH_HOST, GPU_SSH_CMD]


def _gpu_probe() -> tuple[str | None, str | None]:
    """Run nvidia-smi over SSH by argv with a timeout; (stdout, error). Raw stderr is never kept."""
    try:
        proc = subprocess.run(gpu_ssh_argv(), capture_output=True, text=True,
                              timeout=GPU_SSH_TIMEOUT_S, encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None, "ssh not found"
    except subprocess.TimeoutExpired:
        return None, "ssh timed out"
    except OSError as exc:
        return None, f"ssh failed ({type(exc).__name__})"
    if proc.returncode != 0:
        return None, f"ssh exited {proc.returncode}"
    return proc.stdout, None


def _parse_processes(stdout: str) -> int | None:
    """Count processes in nvidia-smi's table; None when no table was reported."""
    if "Processes:" not in stdout:
        return None
    if re.search(r"No running processes", stdout):
        return 0
    return sum(1 for line in stdout.splitlines() if _PROC_ROW.match(line))


def _parse_gpu(stdout: str) -> dict | None:
    """Derived GPU state from nvidia-smi's default text; None when it cannot be read."""
    if not isinstance(stdout, str) or "NVIDIA-SMI" not in stdout:
        return None
    gpu = None
    for line in stdout.splitlines():
        m = re.match(r"\|\s*\d+\s+(.+?)\s+(?:Off|On)\s*\|", line)
        if m and "NVIDIA" in m.group(1):
            gpu = m.group(1).strip()
            break
    if gpu is None:
        return None
    utilization = memory_used = memory_total = None
    for line in stdout.splitlines():
        mm = re.search(r"(\d+)\s*MiB\s*/\s*(\d+)\s*MiB", line)
        if not mm:
            continue
        memory_used, memory_total = int(mm.group(1)), int(mm.group(2))
        cells = [c.strip() for c in line.split("|")]
        if len(cells) >= 4:
            um = re.search(r"(\d+(?:\.\d+)?)\s*%", cells[3])
            if um:
                utilization = float(um.group(1))
        break
    processes = _parse_processes(stdout)
    if (utilization is not None and utilization > 0) or (processes is not None and processes > 0):
        busy = True
    elif utilization == 0 or processes == 0:
        busy = False
    else:
        busy = None
    return {"gpu": gpu, "utilization_pct": utilization, "memory_used_mib": memory_used,
            "memory_total_mib": memory_total, "processes": processes, "busy": busy}


def _gpu_fetch(now: datetime) -> tuple[dict | None, str | None]:
    """One probe (cached briefly) -> (reading, error); never returns raw output."""
    hit = _gpu_cache.get("rtx3090")
    if hit and time.monotonic() - hit[0] < GPU_CACHE_S:
        return hit[1], hit[2]
    stdout, error = _gpu_probe()
    if stdout is None:
        _gpu_cache["rtx3090"] = (time.monotonic(), None, error)
        return None, error
    reading = _parse_gpu(stdout)
    if reading is None:
        error = "nvidia-smi output not parseable"
        _gpu_cache["rtx3090"] = (time.monotonic(), None, error)
        return None, error
    reading["checked_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    _gpu_cache["rtx3090"] = (time.monotonic(), reading, None)
    return reading, None


def gpu_reading(now: datetime | None = None) -> dict:
    """The RTX 3090's derived state: busy/stopped, utilization, processes and freshness.

    A confirmed-idle observation (busy False) is a real state, never confused with a failed
    probe; an SSH failure or timeout returns ok False with an error and no busy value.
    """
    global _gpu_good
    now = now or datetime.now(timezone.utc)
    fresh, error = _gpu_fetch(now)
    if fresh is not None:
        _gpu_good = fresh
    base = _gpu_good
    stale = fresh is None
    stale_reason = error if fresh is None else None
    if not stale and base is not None:
        checked = lp.parse_time(base.get("checked_at"))
        if checked is None or (now - checked).total_seconds() > GPU_STALE_AFTER_S:
            stale, stale_reason = True, "GPU reading is old"

    def pick(key: str):
        return base.get(key) if base else None

    return {
        "id": "rtx3090", "label": "RTX 3090 (noel-gpu)",
        "ok": base is not None,
        "available": base is not None,
        "gpu": pick("gpu"),
        "utilization_pct": pick("utilization_pct"),
        "memory_used_mib": pick("memory_used_mib"),
        "memory_total_mib": pick("memory_total_mib"),
        "processes": pick("processes"),
        "busy": pick("busy"),
        "checked_at": pick("checked_at"),
        "stale": stale,
        "stale_reason": stale_reason,
        "error": error,
    }


def build(repo: Path | None, now: datetime | None = None,
          stale_after_s: int = lp.DEFAULT_STALE_AFTER_S) -> dict:
    now = now or datetime.now(timezone.utc)
    file_src = read_file_source(now)
    file_subs = file_src["subscriptions"]
    overrides = {s["id"]: s for s in file_subs
                 if str(s.get("id", "")).startswith("antigravity-") or s.get("id") == "codex"}
    real = agy_subscriptions(repo, overrides, now) + codex_subscriptions(overrides, now) \
        + glm_subscriptions(now) + copilot_subscriptions(now)
    real_ids = {s["id"] for s in real}
    subs = real + [s for s in file_subs if s["id"] not in real_ids]
    evaluated = lp.evaluate(subs, now)
    bal = balances(now)
    for ev, raw in zip(evaluated, subs):
        upd = lp.parse_time(raw.get("updated_at"))
        if raw.get("source", "").startswith("agy-ponte"):
            age = (now - upd).total_seconds() if upd else None
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = age is None or age > stale_after_s
            ev["stale_reason"] = None if not ev["stale"] else (
                "sem hora de atualização no _cota.json" if age is None else  # english-ok: UI text
                f"última leitura da cota há {int(age // 60)} min")  # english-ok: UI text
        elif raw.get("source") == "zai-quota":
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = False
            ev["stale_reason"] = None
        elif raw.get("source") == "codex-sessions":
            age = (now - upd).total_seconds() if upd else None
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = age is None or age > CODEX_STALE_AFTER_S
            ev["stale_reason"] = None if not ev["stale"] else (
                f"última leitura do Codex há {int((age or 0) // 3600)} h (só muda quando o Codex roda)")  # english-ok: UI text
        elif raw.get("source") == "gh-copilot":
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = bool(raw.get("stale"))
            ev["stale_reason"] = raw.get("stale_reason")
        else:
            ev["stale"] = bool(file_src.get("stale"))
            ev["stale_reason"] = file_src.get("stale_reason")
            ev["updated_at"] = file_src.get("updated_at")
    return {
        "ok": True, "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subscriptions": evaluated,
        "balances": bal,
        "unmetered": unmetered_providers([s["id"] for s in subs], tuple(b["id"] for b in bal if b.get("ok"))),
        "sources": [{k: file_src.get(k) for k in ("name", "path", "stale", "stale_reason", "errors")}] +
                   [{"name": s["source"], "subscription": s["id"]} for s in real],
        "zones": {"blue_max": lp.ZONE_BLUE_MAX, "green_max": lp.ZONE_GREEN_MAX,
                  "yellow_max": lp.ZONE_YELLOW_MAX},
    }
