#!/usr/bin/env python3
"""lib_quota_relay.py — the quota of plans whose meters live on another machine.

A plan is measured where its agent runs: the Codex session files, the key of the GLM plan, the balance
of a provider. A panel that runs on a server without any of that asks the machines instead: each one
sends its readings with bin/session-report.py --quotas, and the pages use them as if they were local.
Keys never travel, only percentages, reset hours and balances.

  <logs>/agent-sessions/<machine>/_quotas.json   {"at", "subscriptions", "balances"}

The freshest reading of a plan wins. A machine that stopped reporting leaves its last numbers on screen
marked as old, so nobody plans the day on them.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import lib_pacing_sources as ps
import lib_sessions as ls

FILE = "_quotas.json"
LOCAL_ONLY = ("agy-ponte",)  # english-ok: the queue's own readings already travel inside the queue
SILENT_AFTER_S = 900
MAX_ROWS = 40
MAX_CHARS = 200_000


def _parse(stamp) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _shared(sub: dict) -> bool:
    return bool(sub.get("source")) and not str(sub["source"]).startswith(LOCAL_ONLY)


def report(now: datetime | None = None) -> dict:
    """What this machine measures itself. Plans written by hand in the owner's file stay out."""
    pacing = ps.build(None, now)
    real = {s.get("subscription") for s in pacing["sources"] if s.get("subscription")}
    return {"subscriptions": [s for s in pacing["subscriptions"] if s.get("id") in real],
            "balances": [b for b in pacing["balances"] if b.get("ok")]}


def _rows(value) -> list[dict]:
    return [r for r in value if isinstance(r, dict) and isinstance(r.get("id"), str) and 0 < len(r["id"]) <= 60][:MAX_ROWS] if isinstance(value, list) else []


def save(logs_dir: Path, machine: str, doc: dict, now: datetime | None = None) -> dict:
    if not ls.MACHINE_RE.match(machine or "") or machine == ls.machine_name():
        raise ValueError("invalid machine name")
    clean = {"subscriptions": _rows(doc.get("subscriptions")), "balances": _rows(doc.get("balances"))}
    if len(json.dumps(clean)) > MAX_CHARS:
        raise ValueError("report too large")
    folder = ls.remote_dir(logs_dir) / machine
    folder.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ls._write(folder / FILE, {"at": stamp, **clean})
    return {"ok": True, "plans": len(clean["subscriptions"]), "balances": len(clean["balances"])}


def reports(logs_dir: Path) -> list[dict]:
    base = ls.remote_dir(logs_dir)
    out = []
    for path in sorted(base.glob(f"*/{FILE}")) if base.is_dir() else []:
        doc = ls._load(path)
        if _parse(doc.get("at")):
            out.append({"machine": path.parent.name, "at": doc["at"], "subscriptions": _rows(doc.get("subscriptions")), "balances": _rows(doc.get("balances"))})
    return out


def merge(pacing: dict, found: list[dict], now: datetime) -> dict:
    """The local readings plus the reported ones, one row per plan."""
    if not found:
        return pacing
    real = {s.get("subscription") for s in pacing["sources"] if s.get("subscription")}
    subs = {s["id"]: s for s in pacing["subscriptions"]}
    balances = {b["id"]: b for b in pacing["balances"]}
    sources = list(pacing["sources"])

    def when(row: dict, key: str) -> str:
        t = _parse(row.get(key))
        return t.astimezone(timezone.utc).isoformat() if t else ""

    for rep in found:
        old = (now - _parse(rep["at"])).total_seconds() > SILENT_AFTER_S
        note = f"{rep['machine']} parou de mandar a cota"  # english-ok: UI text
        for sub in rep["subscriptions"]:
            here = subs.get(sub["id"])
            row = {**sub, "machine": rep["machine"], **({"stale": True, "stale_reason": note} if old else {})}
            if here is None or sub["id"] not in real or bool(here.get("stale")) > bool(row.get("stale")) or (
                    bool(here.get("stale")) == bool(row.get("stale")) and when(row, "updated_at") > when(here, "updated_at")):
                subs[sub["id"]] = row
                real.add(sub["id"])
                sources = [s for s in sources if s.get("subscription") != sub["id"]] + [{"name": str(sub.get("source") or ""), "subscription": sub["id"], "machine": rep["machine"]}]
        for bal in rep["balances"]:
            here = balances.get(bal["id"])
            if here is None or not here.get("ok") or when(bal, "checked_at") > when(here, "checked_at"):
                balances[bal["id"]] = {**bal, "machine": rep["machine"], **({"stale": True, "stale_reason": note} if old else {})}
    have = {*subs, *(i for i, b in balances.items() if b.get("ok"))}
    return {**pacing, "subscriptions": list(subs.values()), "balances": list(balances.values()), "sources": sources,
            "unmetered": [u for u in pacing["unmetered"] if u.get("id") not in have]}


def build(logs_dir: Path, agy_queue: Path | None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    return merge(ps.build(agy_queue, now), reports(logs_dir), now)
