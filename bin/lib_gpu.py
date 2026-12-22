#!/usr/bin/env python3
"""lib_gpu.py — the local RTX 3090 card for the cockpit.

GET /api/gui/gpu reads the 3090 over ssh: `ssh -F ~/.ssh/config.d/noel-gpu -o BatchMode=yes -o
ConnectTimeout=5 <host> nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total
--format=csv,noheader,nounits` and the compute apps with
`--query-compute-apps=pid,process_name,used_memory`. Host by ORACFIT_GPU_SSH (default noel-gpu);
tests replace ssh with ORACFIT_GPU_SSH_CMD. One sample per read goes to
~/.cache/llms-surf/gpu-samples.jsonl; the idle time is how long the utilization has stayed under
5%. The whole read is cached for 30 s. Only amounts and process names are kept, never a key.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

CACHE_S = 30.0
IDLE_UTIL = 5.0
TIMEOUT_S = 10.0
SAMPLES_MAX = 20000
HISTORY_HOURS = 26

_cache: dict[str, tuple[float, dict]] = {}


def _now_iso(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ssh_prefix() -> list[str]:
    cmd = os.environ.get("ORACFIT_GPU_SSH_CMD")
    if cmd:
        return shlex.split(cmd)
    host = os.environ.get("ORACFIT_GPU_SSH", "noel-gpu")
    config = str(Path.home() / ".ssh" / "config.d" / "noel-gpu")
    return ["ssh", "-F", config, "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host]


def _run(query: list[str]) -> tuple[str | None, str | None]:
    cmd = _ssh_prefix() + ["nvidia-smi"] + query
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
    except FileNotFoundError:
        return None, f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return None, "timed out"
    except OSError as exc:
        return None, str(exc)[:80]
    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:120]
    return proc.stdout, None


def _parse_gpu(out: str) -> tuple[str, float | None, int | None, int | None]:
    line = out.strip().splitlines()[0] if out.strip() else ""
    parts = [p.strip() for p in line.split(",")]
    name = parts[0] if parts else ""
    util = None
    if len(parts) > 1 and parts[1]:
        try:
            util = float(parts[1])
        except ValueError:
            util = None
    mem_used = None
    mem_total = None
    if len(parts) > 2 and parts[2].isdigit():
        mem_used = int(parts[2])
    if len(parts) > 3 and parts[3].isdigit():
        mem_total = int(parts[3])
    return name, util, mem_used, mem_total


def _parse_apps(out: str) -> list[dict]:
    procs = []
    for line in out.strip().splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            procs.append({"pid": parts[0], "name": parts[1], "used_memory": parts[2]})
    return procs


def samples_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "llms-surf" / "gpu-samples.jsonl"


def _record_sample(util: float | None, mem_used: int | None, mem_total: int | None,
                   procs: list[dict], now: datetime) -> list[tuple[datetime, float | None]]:
    path = samples_path()
    rows: list[dict] = []
    try:
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        rows = []
    cutoff = now - timedelta(hours=HISTORY_HOURS)
    rows = [r for r in rows if (parse_ts(r.get("ts")) or cutoff) >= cutoff]
    rows.append({"ts": _now_iso(now), "utilization": util, "memory_used": mem_used,
                 "memory_total": mem_total, "processes": procs})
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows[-SAMPLES_MAX:]), encoding="utf-8")
    except OSError:
        pass
    return [(parse_ts(r.get("ts")), r.get("utilization")) for r in rows
            if parse_ts(r.get("ts")) is not None]


def parse_ts(value) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), timezone.utc)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def idle_seconds(samples: list[tuple[datetime, float | None]], now: datetime) -> float | None:
    """How long the utilization has stayed under IDLE_UTIL, from the observed samples."""
    if not samples:
        return None
    newest_util = samples[-1][1]
    if newest_util is not None and newest_util >= IDLE_UTIL:
        return 0.0
    last_busy = None
    for ts, util in reversed(samples):
        if util is not None and util >= IDLE_UTIL:
            last_busy = ts
            break
    if last_busy is None:
        last_busy = samples[0][0]
    return max(0.0, (now - last_busy).total_seconds())


def sample(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    hit = _cache.get("gpu")
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    gpu_out, err = _run(["--query-gpu=name,utilization.gpu,memory.used,memory.total",
                         "--format=csv,noheader,nounits"])
    apps_out, apps_err = _run(["--query-compute-apps=pid,process_name,used_memory",
                               "--format=csv,noheader,nounits"])
    if err or gpu_out is None:
        res = {"ok": False, "connected": False, "label": "3090",
               "error": err or apps_err or "no answer", "checked_at": _now_iso(now)}
        _cache["gpu"] = (time.monotonic(), res)
        return res
    name, util, mem_used, mem_total = _parse_gpu(gpu_out)
    procs = _parse_apps(apps_out)
    samples = _record_sample(util, mem_used, mem_total, procs, now)
    idle_s = idle_seconds(samples, now)
    res = {
        "ok": True, "connected": True, "label": "3090", "name": name,
        "utilization": util, "memory_used": mem_used, "memory_total": mem_total,
        "processes": procs, "idle_seconds": int(idle_s) if idle_s is not None else None,
        "checked_at": _now_iso(now),
    }
    _cache["gpu"] = (time.monotonic(), res)
    return res


def clear_cache() -> None:
    _cache.clear()
