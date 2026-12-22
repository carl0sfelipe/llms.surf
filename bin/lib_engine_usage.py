#!/usr/bin/env python3
"""lib_engine_usage.py — engine usage telemetry for the panel.

Every pay-per-use engine run is recorded as one line in engine-usage.jsonl
(~/.local/share/llms-surf/engine-usage.jsonl, directory created 0700) by bin/engine-shim.py and
bin/llms-delegate.py. The panel endpoint /api/gui/engine-usage reads it back and adds up, per
engine and model: executions, tokens, cache hits, cost, success and the average time.

The recorded line: {"ts", "engine", "model", "cwd", "seconds", "exit", "input", "output",
"reasoning", "cache_read", "cache_write", "cost"}. cache_read is the DeepSeek prompt-cache hit
(the engine event's tokens.cache.read); the cache hit rate is cache_read / (cache_read + input).

The Antigravity queue bridge records its own dispatches in <answers dir>/_despachos.jsonl (one
line per dispatch: {"ts", "engine", "exit"}). It has no token meter, so it only contributes the
count and the success rate, never tokens or cost. A key is never read, printed or stored here.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICES_FILE = ROOT / "data" / "engine-prices.json"

ENGINE_LABELS = {
    "ds": "DeepSeek API",
    "deepseek": "DeepSeek API",
    "go": "OpenCode Go",
    "glm": "GLM Coding Plan",
    "dsh": "DeepSeek Harness",
    "copilot": "GitHub Copilot",
}

_lock = threading.Lock()


def usage_path() -> Path:
    """~/.local/share/llms-surf/engine-usage.jsonl (XDG_DATA_HOME overrides the prefix)."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "llms-surf" / "engine-usage.jsonl"


def append(record: dict) -> None:
    """Append one usage line, creating the directory 0700. Never raises on disk trouble."""
    path = usage_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _lock:
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def new_totals() -> dict:
    return {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0,
            "cost": 0.0}


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def add_event(totals: dict, event) -> None:
    """Sum the `tokens` and `cost` fields of one engine event into totals (mutates)."""
    if isinstance(event, dict):
        for key, value in event.items():
            if key == "tokens" and isinstance(value, dict):
                for k in ("input", "output", "reasoning"):
                    v = value.get(k)
                    if _is_num(v):
                        totals[k] = totals.get(k, 0) + int(v)
                cache = value.get("cache")
                if isinstance(cache, dict):
                    for k in ("read", "write"):
                        v = cache.get(k)
                        if _is_num(v):
                            totals["cache_" + k] = totals.get("cache_" + k, 0) + int(v)
            elif key == "cost" and _is_num(value):
                totals["cost"] = totals.get("cost", 0.0) + float(value)
            elif key == "cost" and isinstance(value, dict) and _is_num(value.get("total")):
                totals["cost"] = totals.get("cost", 0.0) + float(value["total"])
            elif isinstance(value, (dict, list)):
                add_event(totals, value)
    elif isinstance(event, list):
        for value in event:
            add_event(totals, value)


def read_records() -> list[dict]:
    path = usage_path()
    out: list[dict] = []
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue  # a torn last line while a writer appends: skip, never crash the panel
        if isinstance(doc, dict):
            out.append(doc)
    return out


def _parse_ts(value) -> datetime | None:
    if _is_num(value):
        return datetime.fromtimestamp(float(value), timezone.utc)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _num(value) -> float | None:
    return float(value) if _is_num(value) else None


def label_for(engine: str) -> str:
    return ENGINE_LABELS.get(engine, engine)


def _bridge_success(doc: dict) -> bool:
    exit_v = doc.get("exit")
    if _is_num(exit_v):
        return exit_v == 0
    ok = doc.get("ok")
    if isinstance(ok, bool):
        return ok
    status = str(doc.get("status") or doc.get("sucesso") or "").lower()  # english-ok: bridge status key
    if status in ("ok", "success", "done", "sucesso", "pass", "true", "1"):  # english-ok: bridge values
        return True
    if status in ("fail", "failed", "error", "erro", "false", "0"):  # english-ok: bridge values
        return False
    return True  # a record without a failure signal counts as ran


def bridge_rows(agy_queue: Path | None) -> list[dict]:
    """One {engine, ok, ts} per line of every queue's _despachos.jsonl."""
    if agy_queue is None:
        return []
    import lib_delegations as dl
    out: list[dict] = []
    for _machine, _tasks, answers in dl.agy_queues(Path(agy_queue)):
        path = answers / "_despachos.jsonl"
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if not isinstance(doc, dict):
                continue
            engine = str(doc.get("engine") or doc.get("executor") or doc.get("modelo") or "")  # english-ok: bridge key
            if not engine:
                continue
            out.append({"engine": engine, "ok": _bridge_success(doc), "ts": doc.get("ts", "")})
    return out


def prices() -> dict:
    try:
        doc = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    return doc if isinstance(doc, dict) else {}


def _price_pair(engine: str) -> tuple[float | None, float | None]:
    p = (prices().get("engines") or {}).get(engine) or {}
    if not isinstance(p, dict):
        return None, None
    return _num(p.get("input_usd_per_1m")), _num(p.get("cache_read_usd_per_1m"))


def _has_prices(engine: str) -> bool:
    inp, cr = _price_pair(engine)
    return inp is not None and cr is not None


def savings_usd(engine: str, cache_read: int) -> float | None:
    """What the fixed-prefix cache saved: cache tokens billed at the cache-read rate, not the input
    rate. None when data/engine-prices.json has no price for this engine."""
    input_price, cache_price = _price_pair(engine)
    if input_price is None or cache_price is None:
        return None
    return cache_read / 1e6 * (input_price - cache_price)


def _acc() -> dict:
    return {"executions": 0, "success": 0, "seconds": 0.0, "input": 0, "output": 0,
            "reasoning": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}


def _row(engine: str, model: str, acc: dict) -> dict:
    n = acc["executions"]
    denom = acc["cache_read"] + acc["input"]
    return {
        "engine": engine, "model": model, "label": label_for(engine),
        "executions": n, "success": acc["success"],
        "success_pct": round(100.0 * acc["success"] / n, 1) if n else None,
        "tokens": acc["input"] + acc["output"] + acc["reasoning"],
        "input": acc["input"], "output": acc["output"], "reasoning": acc["reasoning"],
        "cache_read": acc["cache_read"], "cache_write": acc["cache_write"],
        "cache_hit_rate": round(acc["cache_read"] / denom, 4) if denom else None,
        "cost": round(acc["cost"], 6),
        "avg_seconds": round(acc["seconds"] / n, 1) if n else None,
        "savings_usd": round(savings_usd(engine, acc["cache_read"]), 6)
        if savings_usd(engine, acc["cache_read"]) is not None else None,
    }


def build(agy_queue: Path | None, days: int = 7, now: datetime | None = None) -> dict:
    """The /api/gui/engine-usage payload: per (engine, model) rows plus a one-line-per-executor view."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    groups: dict[tuple[str, str], dict] = {}
    for rec in read_records():
        ts = _parse_ts(rec.get("ts"))
        if ts is not None and ts < cutoff:
            continue
        engine = str(rec.get("engine") or "unknown")
        model = str(rec.get("model") or "")
        acc = groups.setdefault((engine, model), _acc())
        acc["executions"] += 1
        exit_v = rec.get("exit")
        if exit_v is None or exit_v == 0 or exit_v == "0":
            acc["success"] += 1
        acc["seconds"] += _num(rec.get("seconds")) or 0.0
        acc["input"] += int(_num(rec.get("input")) or 0)
        acc["output"] += int(_num(rec.get("output")) or 0)
        acc["reasoning"] += int(_num(rec.get("reasoning")) or 0)
        acc["cache_read"] += int(_num(rec.get("cache_read")) or 0)
        acc["cache_write"] += int(_num(rec.get("cache_write")) or 0)
        acc["cost"] += _num(rec.get("cost")) or 0.0
    rows = [_row(e, m, a) for (e, m), a in sorted(groups.items())]

    bridge: dict[str, dict] = {}
    for r in bridge_rows(agy_queue):
        ts = _parse_ts(r.get("ts"))
        if ts is not None and ts < cutoff:
            continue
        b = bridge.setdefault(r["engine"], {"executions": 0, "success": 0})
        b["executions"] += 1
        if r["ok"]:
            b["success"] += 1

    exec_acc: dict[str, dict] = {}
    for (engine, _model), acc in groups.items():
        dst = exec_acc.setdefault(engine, _acc())
        for k in ("executions", "success", "input", "output", "reasoning", "cache_read",
                  "cache_write"):
            dst[k] += acc[k]
        dst["seconds"] += acc["seconds"]
        dst["cost"] += acc["cost"]
    for engine, b in bridge.items():
        dst = exec_acc.setdefault(engine, _acc())
        dst["executions"] += b["executions"]
        dst["success"] += b["success"]
    executors = [_row(e, "", a) for e, a in sorted(exec_acc.items())]

    price_doc = prices()
    any_price = any(_has_prices(e) for e in exec_acc) or any(
        _has_prices(e) for e, _m in groups)
    return {
        "ok": True, "days": days,
        "rows": rows, "executors": executors,
        "bridge": [{"engine": k, **v} for k, v in sorted(bridge.items())],
        "prices_filled": any_price,
        "prices_note": str(price_doc.get("note") or ""),
        "sources": [
            {"name": "engine-usage", "path": str(usage_path()), "present": usage_path().is_file()},
            {"name": "agy-ponte", "path": str(agy_queue) if agy_queue else None,
             "present": agy_queue is not None},
        ],
    }
