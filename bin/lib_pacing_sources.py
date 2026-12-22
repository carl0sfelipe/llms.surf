#!/usr/bin/env python3
"""lib_pacing_sources.py — where the cockpit's subscription telemetry comes from.

1. The owner's JSON (contract in lib_pacing.py): ORACFIT_SUBSCRIPTIONS, else
   ~/.config/llms-surf/subscriptions.json. Without it, data/subscriptions.example.json is shown and
   labelled as an example; its times are shifted so the example always looks current.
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
import shlex
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import lib_delegations as dl
import lib_pacing as lp

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "data" / "subscriptions.example.json"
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


def _shift_example(doc: dict, now: datetime) -> dict:
    """Move every time in the example by the same amount, so updated_at is now."""
    base = lp.parse_time(doc.get("updated_at"))
    if base is None:
        return doc
    delta = now - base
    doc = json.loads(json.dumps(doc))
    doc["updated_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for sub in doc.get("subscriptions") or []:
        for w in sub.get("windows") or []:
            t = lp.parse_time(w.get("reset_at"))
            if t is not None:
                w["reset_at"] = (t + delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    return doc


def read_file_source(now: datetime) -> dict:
    path = owner_file()
    example = not path.is_file()
    if example:
        try:
            doc = _shift_example(json.loads(EXAMPLE.read_text(encoding="utf-8")), now)
        except (OSError, ValueError) as exc:
            return {"name": "example", "path": str(EXAMPLE), "example": True, "subscriptions": [],
                    "errors": [str(exc)], "stale": True, "stale_reason": str(exc)}
        subs, errors = lp.validate(doc)
        for s in subs:
            s["source"] = "example"
        return {"name": "example", "path": str(EXAMPLE), "example": True, "subscriptions": subs,
                "errors": errors, "stale": False, "stale_reason": None, "owner_path": str(path)}
    src = _sources.setdefault(str(path), lp.TelemetrySource(path))
    out = src.read(now)
    for s in out["subscriptions"]:
        s.setdefault("source", "file")
    return {"name": "file", "path": str(path), "example": False, **out}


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
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        rows = []
    cutoff = now - timedelta(hours=HISTORY_HOURS)
    rows = [r for r in rows if (lp.parse_time(r.get("t")) or cutoff) > cutoff]
    mine = [r for r in rows if r.get("src") == source and r.get("w") == wid and r.get("reset") == reset_at]
    if not mine or (now - lp.parse_time(mine[-1]["t"])).total_seconds() >= 240 or mine[-1].get("used") != used:
        rows.append({"src": source, "w": wid, "reset": reset_at, "used": used,
                     "t": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(r) + "\n" for r in rows[-2000:]), encoding="utf-8")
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


# ── GitHub Copilot ───────────────────────────────────────────────────────────
# `gh api copilot_internal/user` reports the plan quota:
# quota_snapshots.premium_interactions {percent_remaining, remaining, entitlement} and
# quota_reset_date. There is no rate in the answer, so the burn rate is estimated from local samples
# (like GLM). When `gh` is missing or fails, the cockpit shows "sem medidor" instead.
COPILOT_CACHE_S = 5 * 60
_copilot_cache: dict[str, tuple[float, dict | None]] = {}


def _copilot_reset(value) -> datetime | None:
    t = _to_reset(value)
    if t is not None:
        return t
    if isinstance(value, str):
        try:
            return datetime.strptime(value.strip()[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def copilot_quota(now: datetime) -> dict | None:
    """The raw quota_snapshots.premium_interactions document, or None when gh has no reading."""
    hit = _copilot_cache.get("copilot")
    if hit and time.monotonic() - hit[0] < COPILOT_CACHE_S:
        return hit[1]
    cmd = os.environ.get("ORACFIT_COPILOT_CMD")
    argv = shlex.split(cmd) if cmd else ["gh", "api", "copilot_internal/user"]
    doc: dict | None = None
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, dict):
                snap = parsed.get("quota_snapshots", {})
                if isinstance(snap, dict) and isinstance(snap.get("premium_interactions"), dict):
                    doc = parsed
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError, ValueError):
        doc = None
    _copilot_cache["copilot"] = (time.monotonic(), doc)
    return doc


def copilot_subscriptions(now: datetime) -> list[dict]:
    doc = copilot_quota(now)
    if doc is None:
        return []
    snap = doc["quota_snapshots"]["premium_interactions"]
    pct = snap.get("percent_remaining")
    reset = _copilot_reset(doc.get("quota_reset_date") or snap.get("quota_reset_date"))
    if not isinstance(pct, (int, float)) or isinstance(pct, bool) or reset is None:
        return []
    used = round(max(0.0, min(100.0, 100.0 - float(pct))), 2)
    reset_iso = reset.strftime("%Y-%m-%dT%H:%M:%SZ")
    points = _record_sample("copilot", "interactions", used, reset_iso, now)
    rate = _sampled_rate(points, 24.0)
    w = {"window_id": "interactions", "label": "Interações", "limit": 100, "used": used,  # english-ok: UI label
         "reset_at": reset_iso, "rate_estimated": True}
    if rate is not None:
        w["burn_rate_24h"] = round(rate * 24, 4)
    remaining = snap.get("remaining")
    entitlement = snap.get("entitlement")
    sub = {"id": "copilot", "label": "GitHub Copilot", "provider": "github", "tier": "TIER_2_WORK",
           "policy": "PACE_TO_RESET", "unit": "pct", "reserve_pct": 0.05, "agent_cutoff_pct": 0.95,
           "windows": [w], "source": "copilot", "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    if isinstance(remaining, (int, float)) and not isinstance(remaining, bool):
        sub["remaining"] = remaining
    if isinstance(entitlement, (int, float)) and not isinstance(entitlement, bool):
        sub["entitlement"] = entitlement
    return [sub]


# ── quota alerts (yellow > 80%, red 100% or balance exhausted) ───────────────
BRT = timezone(timedelta(hours=-3))


def reset_hhmm(reset_at) -> str | None:
    """The reset time in Brasilia (UTC-3), e.g. '10:37', for the alert banner."""
    t = lp.parse_time(reset_at)
    return t.astimezone(BRT).strftime("%H:%M") if t is not None else None


def alerts(evaluated: list[dict], bal: list[dict]) -> list[dict]:
    out: list[dict] = []
    for s in evaluated:
        for w in s.get("windows") or []:
            used_pct = w.get("used_pct")
            if used_pct is None:
                continue
            if used_pct >= 1.0:
                level = "red"
            elif used_pct > 0.8:
                level = "yellow"
            else:
                continue
            out.append({"level": level, "executor": s.get("label", s.get("id", "")),
                        "window": w.get("label", w.get("window_id", "")),
                        "used_pct": round(used_pct * 100, 1), "reset_at": w.get("reset_at"),
                        "reset_hhmm": reset_hhmm(w.get("reset_at"))})
    for b in bal:
        if not b.get("ok"):
            continue
        total = lp._num(b.get("total"))
        if not b.get("available") or (total is not None and total <= 0):
            out.append({"level": "red", "executor": b.get("label", "DeepSeek"), "window": "saldo",  # english-ok: UI label
                        "used_pct": 100, "reset_at": None, "reset_hhmm": None,
                        "balance_exhausted": True})
    return out


def unmetered_providers(sub_ids: list[str], skip: tuple[str, ...] = ()) -> list[dict]:
    """Providers from data/providers.json with no subscription in the cockpit yet."""
    try:
        import lib_secrets
        provs = lib_secrets.providers()
    except Exception:  # noqa: BLE001 - the cockpit must still render without this list
        return []
    out = []
    for p in provs:
        pid = str(p.get("id", ""))
        if pid in skip or any(sid == pid or sid.startswith(pid + "-") for sid in sub_ids):
            continue
        quota = p.get("quota", "")
        if not quota and (p.get("limit") or p.get("renews")):
            quota = " · ".join(x for x in (p.get("limit"), ("renova " + p["renews"]) if p.get("renews") else "") if x)  # english-ok: UI text
        out.append({"id": pid, "label": p.get("label", pid), "quota": quota})
    return out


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
        elif raw.get("source") in ("zai-quota", "copilot"):
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = False
            ev["stale_reason"] = None
        elif raw.get("source") == "codex-sessions":
            age = (now - upd).total_seconds() if upd else None
            ev["updated_at"] = raw.get("updated_at")
            ev["stale"] = age is None or age > CODEX_STALE_AFTER_S
            ev["stale_reason"] = None if not ev["stale"] else (
                f"última leitura do Codex há {int((age or 0) // 3600)} h (só muda quando o Codex roda)")  # english-ok: UI text
        else:
            ev["stale"] = bool(file_src.get("stale"))
            ev["stale_reason"] = file_src.get("stale_reason")
            ev["updated_at"] = file_src.get("updated_at") if not file_src.get("example") else None
        ev["example"] = raw.get("source") == "example"
        for extra in ("remaining", "entitlement"):
            if raw.get(extra) is not None:
                ev[extra] = raw[extra]
    unmetered = unmetered_providers([s["id"] for s in subs], tuple(b["id"] for b in bal if b.get("ok")))
    if "copilot" not in real_ids and not any(u["id"] == "copilot" for u in unmetered):
        unmetered.append({"id": "copilot", "label": "GitHub Copilot", "quota": "sem medidor"})  # english-ok: UI text
    return {
        "ok": True, "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "subscriptions": evaluated,
        "balances": bal,
        "unmetered": unmetered,
        "alerts": alerts(evaluated, bal),
        "sources": [{k: file_src.get(k) for k in ("name", "path", "example", "stale", "stale_reason",
                                                    "errors", "owner_path")}] +
                   [{"name": s["source"], "subscription": s["id"]} for s in real],
        "zones": {"blue_max": lp.ZONE_BLUE_MAX, "green_max": lp.ZONE_GREEN_MAX,
                  "yellow_max": lp.ZONE_YELLOW_MAX},
    }
