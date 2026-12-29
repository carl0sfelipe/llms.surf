#!/usr/bin/env python3
"""lib_health.py — cached, non-blocking infrastructure health checks for the panel.

Checks three groups without ever stalling the HTTP request for long:
  - machines: local host (beelink), omarchy (tailscale health endpoint, optional public fallback),
    and the rented 4090 watchdog report (~/noel-4090/RELATORIO.md if present).
  - sites: the public services listed in servicos.toml (mosaico, type, serviciosahora, vagai,
    dev.repository.best, radar, superday, painel).

All probes run in parallel with a short timeout and results are cached in memory for CACHE_TTL
seconds so mobile refreshes stay fast and never hammer upstream hosts.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

CACHE_TTL = float(os.environ.get("ORACFIT_HEALTH_CACHE_TTL", "30"))
REFRESH_COOLDOWN = 5.0
TIMEOUT_S = float(os.environ.get("ORACFIT_HEALTH_TIMEOUT", "2.5"))
REPORT_MAX_CHARS = 4000
LOCAL_MACHINE = os.environ.get("ORACFIT_LOCAL_MACHINE", "beelink")

DEFAULT_SITES = (
    {"id": "mosaico", "label": "mosaico", "url": "https://mosaico.llms.surf"},
    {"id": "type", "label": "type", "url": "https://type.llms.surf"},
    {"id": "serviciosahora", "label": "serviciosahora", "url": "https://serviciosahora.online"},
    {"id": "vagai", "label": "vagai", "url": "https://vagai.tunnel.skin"},
    {"id": "repository-best", "label": "dev.repository.best", "url": "https://dev.repository.best"},
    {"id": "radar", "label": "radar", "url": "https://radar.tunnel.skin"},
    {"id": "superday", "label": "superday", "url": "https://superday.tunnel.skin"},
    {"id": "painel", "label": "painel", "url": "https://painel.tunnel.skin"},
)

DEFAULT_OMARCHY_URL = os.environ.get(
    "ORACFIT_OMARCHY_HEALTH_URL", "http://omarchy.tail4026d6.ts.net:4399/saude"
)
DEFAULT_OMARCHY_FALLBACK_URL = os.environ.get(
    "ORACFIT_OMARCHY_FALLBACK_URL", "https://term.tunnel.skin/"
)
DEFAULT_GPU_REPORT = os.environ.get(
    "ORACFIT_GPU_REPORT", str(Path.home() / "noel-4090" / "RELATORIO.md")
)

_lock = threading.Lock()
_cache: dict | None = None
_cache_ts: float = 0.0
_last_refresh_ts: float = 0.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mtime_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except OSError:
        return ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def configured_sites() -> list[dict]:
    raw = os.environ.get("ORACFIT_HEALTH_SITES_JSON")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                out = []
                for entry in parsed:
                    if isinstance(entry, dict) and entry.get("url") and entry.get("id"):
                        out.append({
                            "id": str(entry["id"]),
                            "label": str(entry.get("label") or entry["id"]),
                            "url": str(entry["url"]),
                        })
                if out:
                    return out
        except ValueError:
            pass
    return [dict(s) for s in DEFAULT_SITES]


def probe_http(url: str, timeout: float = TIMEOUT_S) -> dict:
    """Single HTTP probe without following redirects; 2xx/3xx/401 count as online."""
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"User-Agent": "llms-surf-panel-health/1.0", "Accept": "*/*"},
    )
    code: int | None = None
    error: str | None = None
    online = False
    try:
        with _opener.open(req, timeout=timeout) as resp:
            code = getattr(resp, "status", None) or resp.getcode()
            resp.read(64)
            online = (200 <= int(code) < 400) or int(code) == 401
    except urllib.error.HTTPError as exc:
        code = exc.code
        # Redirects (e.g. painel -> /login) and 401 mean the service is up and answering.
        online = (200 <= int(code) < 400) or int(code) == 401
        if not online:
            error = f"HTTP {code}"
    except TimeoutError:
        error = "timeout"
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
            error = "timeout"
        else:
            error = str(reason)[:80] or "unreachable"
    except Exception as exc:
        error = str(exc)[:80] or "error"
    latency_ms = int(round((time.monotonic() - t0) * 1000))
    return {
        "online": online,
        "status_code": int(code) if code is not None else None,
        "latency_ms": latency_ms,
        "error": error,
    }


def _check_local_machine(oracfit_root: Path | None = None) -> dict:
    root = str(oracfit_root or Path.home())
    free_gb = None
    try:
        free_gb = round(shutil.disk_usage(root).free / 1e9, 1)
    except OSError:
        pass
    load_1m = None
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        pass
    detail_parts = ["local"]
    if free_gb is not None:
        detail_parts.append(f"{free_gb} GB free")
    if load_1m is not None:
        detail_parts.append(f"load {load_1m}")
    return {
        "id": LOCAL_MACHINE,
        "label": LOCAL_MACHINE,
        "kind": "machine",
        "online": True,
        "status": "online",
        "free_gb": free_gb,
        "load_1m": load_1m,
        "latency_ms": 0,
        "detail": " · ".join(detail_parts),
    }


def _check_omarchy() -> dict:
    primary = os.environ.get("ORACFIT_OMARCHY_HEALTH_URL", DEFAULT_OMARCHY_URL)
    fallback = os.environ.get("ORACFIT_OMARCHY_FALLBACK_URL", DEFAULT_OMARCHY_FALLBACK_URL)
    res = probe_http(primary, timeout=TIMEOUT_S)
    via = "tailscale"
    if not res["online"] and fallback and fallback != primary:
        fb = probe_http(fallback, timeout=TIMEOUT_S)
        if fb["online"]:
            res = fb
            via = "tunnel"
    detail = f"{via} · {res['latency_ms']}ms" if res["online"] else (res["error"] or "offline")
    return {
        "id": "omarchy",
        "label": "omarchy",
        "kind": "machine",
        "online": res["online"],
        "status": "online" if res["online"] else "offline",
        "status_code": res["status_code"],
        "latency_ms": res["latency_ms"],
        "via": via if res["online"] else None,
        "error": res["error"],
        "detail": detail,
    }


def read_gpu_report(report_path: str | Path | None = None) -> dict:
    """Read the rented 4090 watchdog report if it exists. Never modifies or executes anything."""
    path = Path(report_path) if report_path is not None else Path(
        os.environ.get("ORACFIT_GPU_REPORT", DEFAULT_GPU_REPORT)
    )
    if not path.is_file():
        return {
            "id": "4090",
            "label": "4090 (rented)",
            "kind": "gpu",
            "present": False,
            "online": None,
            "status": "absent",
            "path": str(path),
            "updated_at": "",
            "summary": "No watchdog report yet",
            "report": "",
        }
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as exc:
        return {
            "id": "4090",
            "label": "4090 (rented)",
            "kind": "gpu",
            "present": False,
            "online": None,
            "status": "error",
            "path": str(path),
            "updated_at": "",
            "summary": str(exc)[:120],
            "report": "",
        }
    clipped = text if len(text) <= REPORT_MAX_CHARS else text[: REPORT_MAX_CHARS - 1] + "…"
    lines = [ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()]
    summary = lines[0][:160] if lines else "Report present (empty)"
    return {
        "id": "4090",
        "label": "4090 (rented)",
        "kind": "gpu",
        "present": True,
        "online": True,
        "status": "report",
        "path": str(path),
        "updated_at": _mtime_iso(path),
        "summary": summary,
        "report": clipped,
    }


def _run_checks(oracfit_root: Path | None = None) -> dict:
    sites = configured_sites()
    results_sites: dict[str, dict] = {}
    omarchy_res: dict | None = None

    with ThreadPoolExecutor(max_workers=max(2, len(sites) + 1)) as pool:
        futures = {pool.submit(probe_http, s["url"], TIMEOUT_S): ("site", s) for s in sites}
        futures[pool.submit(_check_omarchy)] = ("omarchy", None)
        for fut in as_completed(futures):
            kind, meta = futures[fut]
            try:
                res = fut.result()
            except Exception as exc:
                res = {"online": False, "status_code": None, "latency_ms": 0, "error": str(exc)[:80]}
            if kind == "omarchy":
                omarchy_res = res
            else:
                assert meta is not None
                results_sites[meta["id"]] = {
                    **meta,
                    **res,
                    "status": "online" if res["online"] else "offline",
                }

    ordered_sites = [results_sites[s["id"]] for s in sites if s["id"] in results_sites]
    local_res = _check_local_machine(oracfit_root)
    gpu_res = read_gpu_report()
    machines = [local_res]
    if omarchy_res is not None:
        machines.append(omarchy_res)
    machines.append(gpu_res)

    online_sites = sum(1 for s in ordered_sites if s["online"])
    return {
        "ok": True,
        "checked_at": _now_iso(),
        "cache_ttl_s": CACHE_TTL,
        "machines": machines,
        "gpu_4090": gpu_res,
        "sites": ordered_sites,
        "summary": {
            "sites_online": online_sites,
            "sites_total": len(ordered_sites),
            "sites_offline": len(ordered_sites) - online_sites,
        },
    }


def check(oracfit_root: Path | None = None, force: bool = False) -> dict:
    """Return cached health snapshot, refreshing if expired (or forced past cooldown)."""
    global _cache, _cache_ts, _last_refresh_ts
    now = time.monotonic()
    with _lock:
        if _cache is not None:
            age = now - _cache_ts
            if not force and age < CACHE_TTL:
                return {**_cache, "cached": True, "age_s": round(age, 1)}
            if force and (now - _last_refresh_ts) < REFRESH_COOLDOWN:
                return {**_cache, "cached": True, "age_s": round(age, 1)}
        _last_refresh_ts = now
    payload = _run_checks(oracfit_root)
    with _lock:
        _cache = payload
        _cache_ts = time.monotonic()
    return {**payload, "cached": False, "age_s": 0.0}


def clear_cache() -> None:
    """Reset in-memory cache (used by tests)."""
    global _cache, _cache_ts, _last_refresh_ts
    with _lock:
        _cache = None
        _cache_ts = 0.0
        _last_refresh_ts = 0.0
