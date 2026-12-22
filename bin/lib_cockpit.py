#!/usr/bin/env python3
"""lib_cockpit.py — the owner's cockpit: what runs now, for how long, and the RTX 3090's state.

The "doing now" block needs two honest answers per executor and for the GPU: what it is doing and
for how long. Both come from real observations, never invented numbers:

  store      <logs>/delegations.jsonl — delegations whose state is "running" (start/step times).
  dispatch   <logs>/events.jsonl — runs with run_started and no run_finished (the runner is alive).
  agy-ponte  <queue>/<machine>/respostas*/_status.json — tasks the Antigravity queue marks running,
             with their real start and their live events for "what it does now".

A "running" entry whose last update is too old is reported as "unknown", not "running": a runner
that died without closing its run must never look alive (the sensor must not lie about life).

The GPU is tracked as busy / idle / unknown. "idle" starts counting at the first valid observation
that confirms no use; activity restarts the count. Because the panel only samples, the "since" of a
state is a lower bound, and an observation gap (a stale or failed probe, or a fresh panel process)
is reported explicitly instead of being silently bridged.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import lib_delegations as dl
import lib_objectives
import lib_pacing as lp
import lib_pacing_sources as ps

RUN_STALE_AFTER_S = 12 * 3600  # a "running" entry with no update this long is unknown, not alive
RUNNING_STATE, UNKNOWN_STATE = "running", "unknown"
BUSY_STATE, IDLE_STATE = "busy", "idle"
GPU_ID = "rtx3090"
GPU_LABEL = "RTX 3090 (noel-gpu)"
DOING_MAX = 600


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(stamp) -> datetime | None:
    return lp.parse_time(stamp)


def _clip(text, limit: int = DOING_MAX) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _age(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds >= 3600:
        return f"last update {int(seconds // 3600)} h ago"
    if seconds >= 60:
        return f"last update {int(seconds // 60)} min ago"
    return f"last update {int(seconds)} s ago"


def _freshness(last_activity_at: str, now: datetime) -> tuple[str, bool, str | None]:
    """A running entry is "running" only while its last update is recent; otherwise "unknown"."""
    last = _parse(last_activity_at)
    if last is None:
        return UNKNOWN_STATE, True, "no update time"
    age = (now - last).total_seconds()
    if age > RUN_STALE_AFTER_S:
        return UNKNOWN_STATE, True, _age(age)
    return RUNNING_STATE, False, None


def _is_meta(text: str) -> bool:
    return (text.startswith("state: ") or text.startswith("run started")
            or text.startswith("run finished") or text.startswith("started on")
            or text.startswith("queued on") or text.startswith("oracle ")
            or text.startswith("attempt ") or text.startswith("answered"))


def _started_at(item: dict) -> str:
    """The real start: the first step that marks the item as running."""
    for step in item.get("steps") or []:
        if not isinstance(step, dict):
            continue
        text = str(step.get("text") or "")
        if text == "state: running" or text.startswith("run started") or text.startswith("started on"):
            return str(step.get("ts") or "")
    return str(item.get("created_at") or "")


def _doing(item: dict) -> tuple[str, str, str]:
    """(text, kind, ts) of the last thing the executor did, newest live source first."""
    tail = [e for e in (item.get("live_tail") or []) if isinstance(e, dict)]
    for last in reversed(tail):
        text = str(last.get("text") or "").strip()
        if text:
            return _clip(text), str(last.get("kind") or "live"), str(last.get("ts") or "")
    for last in reversed([e for e in (item.get("thinking") or []) if isinstance(e, dict)]):
        text = str(last.get("text") or "").strip()
        if text:
            return _clip(text), "thinking", str(last.get("ts") or "")
    for last in reversed([e for e in (item.get("steps") or []) if isinstance(e, dict)]):
        text = str(last.get("text") or "").strip()
        if text and not _is_meta(text):
            return _clip(text), "step", str(last.get("ts") or "")
    return "", "", ""


def _source_of(item: dict) -> str:
    src = str(item.get("source") or "")
    if src.startswith("agy-ponte"):
        return "agy-ponte"
    if src in ("store", "mcp"):
        return "store"
    return src or "store"


def _entry(item: dict, now: datetime) -> dict:
    doing_text, doing_kind, doing_ts = _doing(item)
    started = _started_at(item)
    if _source_of(item) == "agy-ponte" and doing_ts:
        last_activity = doing_ts
    else:
        last_activity = str(item.get("updated_at") or "")
    if not last_activity:
        last_activity = started
    state, stale, reason = _freshness(last_activity, now)
    start_dt = _parse(started)
    duration = (now - start_dt).total_seconds() if start_dt is not None else None
    return {
        "id": str(item.get("id") or ""),
        "executor": str(item.get("agent") or item.get("model") or "dispatch"),
        "title": str(item.get("title") or item.get("task") or item.get("id") or ""),
        "doing": doing_text, "doing_kind": doing_kind,
        "started_at": started, "last_activity_at": last_activity,
        "duration_seconds": round(duration, 1) if duration is not None and duration >= 0 else None,
        "state": state, "stale": stale, "stale_reason": reason,
        "source": _source_of(item),
    }


def _dispatch_doing(ev: dict) -> tuple[str, str]:
    text = str(ev.get("detail") or ev.get("text") or ev.get("tool") or "").strip()
    if text:
        kind = "tool" if ev.get("type") == "tool_call" else (
            "thinking" if ev.get("type") == "thinking" else "step")
        return _clip(text), kind
    if ev.get("type") == "run_started":
        return f"run started ({ev.get('mode', '?')})", "step"
    return "", ""


def _active_dispatch_runs(logs_dir: Path, now: datetime) -> list[dict]:
    """Runs that started and never finished, with their last activity; a torn line never crashes."""
    started: dict[str, dict] = {}
    last_activity: dict[str, dict] = {}
    for ev in dl._read_jsonl(Path(logs_dir) / "events.jsonl"):
        rid = str(ev.get("run_id") or "")
        if not rid:
            continue
        etype = ev.get("type")
        if etype == "run_started":
            started[rid] = ev
            last_activity[rid] = ev
        elif etype == "run_finished":
            started.pop(rid, None)
            last_activity.pop(rid, None)
        elif rid in started and etype in ("thinking", "tool_call", "attempt_started", "oracle_result"):
            last_activity[rid] = ev
    out: list[dict] = []
    for rid, start_ev in started.items():
        last = last_activity.get(rid) or start_ev
        doing_text, doing_kind = _dispatch_doing(last)
        started_at = str(start_ev.get("ts") or "")
        last_at = str(last.get("ts") or "") or started_at
        state, stale, reason = _freshness(last_at, now)
        start_dt = _parse(started_at)
        duration = (now - start_dt).total_seconds() if start_dt is not None else None
        out.append({
            "id": rid, "executor": str(start_ev.get("model_id") or "dispatch"),
            "title": str(start_ev.get("task") or start_ev.get("mode") or rid),
            "task": str(start_ev.get("task") or ""),
            "doing": doing_text, "doing_kind": doing_kind,
            "started_at": started_at, "last_activity_at": last_at,
            "duration_seconds": round(duration, 1) if duration is not None and duration >= 0 else None,
            "state": state, "stale": stale, "stale_reason": reason,
            "source": "dispatch",
        })
    return out


def running_entries(logs_dir: Path, agy_queue: Path | None = None,
                    now: datetime | None = None) -> list[dict]:
    """Every executor that is doing something now, from the three declared sources, deduplicated."""
    now = now or datetime.now(timezone.utc)
    items = dl.build(Path(logs_dir), agy_queue)["items"]
    entries: list[dict] = []
    covered_tasks: set[str] = set()
    for item in items:
        if item.get("state") != "running":
            continue
        entries.append(_entry(item, now))
        if item.get("task"):
            covered_tasks.add(str(item["task"]))
    for run in _active_dispatch_runs(Path(logs_dir), now):
        if run.get("task") and run["task"] in covered_tasks:
            continue  # this run is already folded into its store delegation
        run.pop("task", None)
        entries.append(run)
    entries.sort(key=lambda e: str(e.get("started_at") or ""))
    return entries


class GpuActivity:
    """Tracks the RTX 3090's current state and how long it has been observed in it.

    - "busy"/"idle" only come from a fresh reading (busy True/False and not stale).
    - The state's "since" is the first observation of the current state in this observation run;
      because the panel only samples, it is a lower bound and that is reported explicitly.
    - A stale or unavailable reading yields "unknown" and ends the current count; the next fresh
      reading restarts it, so an observation gap is never silently bridged.
    """

    def __init__(self) -> None:
        self._state: str | None = None  # None | "busy" | "idle"
        self._since: datetime | None = None
        self._lower_bound = False

    def update(self, reading: dict | None, now: datetime) -> dict:
        reading = reading if isinstance(reading, dict) else {}
        busy = reading.get("busy")
        stale = bool(reading.get("stale"))
        checked = _parse(reading.get("checked_at"))
        if stale or busy is None:
            self._state = None
            self._since = None
            self._lower_bound = False
            return self._snapshot(UNKNOWN_STATE, busy, reading, now)
        new_state = BUSY_STATE if busy else IDLE_STATE
        if self._state != new_state:
            self._state = new_state
            self._since = checked or now
            self._lower_bound = True
        return self._snapshot(new_state, busy, reading, now)

    def _snapshot(self, state: str, busy, reading: dict, now: datetime) -> dict:
        since = self._since if state != UNKNOWN_STATE else None
        duration = (now - since).total_seconds() if since is not None else None
        return {
            "id": GPU_ID, "label": GPU_LABEL, "state": state, "busy": busy,
            "utilization_pct": reading.get("utilization_pct"),
            "processes": reading.get("processes"),
            "since": _iso(since) if since is not None else None,
            "duration_seconds": round(duration, 1) if duration is not None and duration >= 0 else None,
            "since_lower_bound": bool(self._lower_bound),
            "checked_at": reading.get("checked_at"),
            "stale": bool(reading.get("stale")),
            "stale_reason": reading.get("stale_reason"),
        }


_gpu = GpuActivity()


def activity(logs_dir: Path, agy_queue: Path | None = None, now: datetime | None = None,
             gpu_reading=None) -> dict:
    """Everything that is doing something now: executors (with duration) and the GPU."""
    now = now or datetime.now(timezone.utc)
    running = running_entries(Path(logs_dir), agy_queue, now)
    if gpu_reading is None:
        gpu_reading = ps.gpu_reading
    gpu = _gpu.update(gpu_reading(now), now)
    return {"ok": True, "now": _iso(now), "running": running, "gpu": gpu}


# ── Waste: work lost to permission, timeout, quota and silent stops ─────────
# The cockpit lists what was lost, not just what runs now. Two append-only JSONL
# logs carry the evidence, both read tolerantly (a torn last line is skipped):
#
#   store      <logs>/delegations.jsonl — a delegation closed "failed", or still "running" with no
#              update for longer than the documented ceiling (a silent stop, see below).
#   outcomes   <queue>/<answers>*/_despachos.jsonl — one outcome per queue dispatch, written by  # english-ok: the queue's own log filename
#              the queue collector (task, executor, state, error and time).
#
# A failure is classified ONLY from text evidence in the record; anything without a provable cause
# stays "unidentified" ("cause not identified"). A silent stop is a structural signal, not a text
# match: an in-progress entry whose last update is older than SILENT_STOP_AFTER_S.

WASTE_PERMISSION = "permission"
WASTE_TIMEOUT = "timeout"
WASTE_QUOTA = "quota"
WASTE_SILENT_STOP = "silent_stop"
WASTE_UNIDENTIFIED = "unidentified"
WASTE_KINDS = (WASTE_PERMISSION, WASTE_TIMEOUT, WASTE_QUOTA, WASTE_SILENT_STOP, WASTE_UNIDENTIFIED)

SILENT_STOP_AFTER_S = 1800  # the documented dispatch ceiling (DISPATCH_TIMEOUT, 30 min)
WASTE_EVENT_MAX = 240
OUTCOMES_FILE = "_despachos.jsonl"  # english-ok: the queue's own log filename

# english-ok-begin: strings matched against log text the queue and the runners write, in any language
_TIMEOUT_EVIDENCE = ("timeout", "timed out", "timed-out", "stopped after", "exit 124", "watchdog")
_PERMISSION_EVIDENCE = ("permission denied", "not permitted", "access denied",
                        "operation not permitted", "external_directory", "auto-rejecting", "eacces",
                        "permissão", "sem permissão", "recusada", "recusou", "não permitido")
_QUOTA_EVIDENCE = ("quota", "rate limit", "rate-limited", "too many requests", "429",
                   "insufficient balance", "exhausted", "cota", "sem saldo", "esgotada", "esgotado")
# english-ok-end


def _classify_failure(text: str) -> str:
    """The cause evidenced by the failure text, or WASTE_UNIDENTIFIED when none is proven."""
    low = (text or "").lower()
    if not low:
        return WASTE_UNIDENTIFIED
    if any(e in low for e in _PERMISSION_EVIDENCE):
        return WASTE_PERMISSION
    if any(e in low for e in _TIMEOUT_EVIDENCE):
        return WASTE_TIMEOUT
    if any(e in low for e in _QUOTA_EVIDENCE):
        return WASTE_QUOTA
    return WASTE_UNIDENTIFIED


def _store_evidence(item: dict) -> str:
    """Summary plus the last few steps, for classification; the summary alone may be empty."""
    parts = [str(item.get("summary") or "").strip()]
    steps = [s for s in (item.get("steps") or []) if isinstance(s, dict)]
    for step in reversed(steps[-10:]):
        parts.append(str(step.get("text") or "").strip())
    return " ".join(p for p in parts if p)[:2000]


def _store_event(item: dict) -> str:
    """The short event to show for checking: the summary, else the last recorded step."""
    text = str(item.get("summary") or "").strip()
    if not text:
        steps = [s for s in (item.get("steps") or []) if isinstance(s, dict)]
        for step in reversed(steps):
            text = str(step.get("text") or "").strip()
            if text:
                break
    return _clip(text, WASTE_EVENT_MAX)


def _silent_phrase(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds >= 3600:
        return f"{int(seconds // 3600)} h"
    if seconds >= 60:
        return f"{int(seconds // 60)} min"
    return f"{int(seconds)} s"


def _store_waste(item: dict, kind: str) -> dict:
    executor = str(item.get("agent") or item.get("model") or "dispatch")
    task = str(item.get("task") or item.get("title") or item.get("id") or "")
    return {"kind": kind, "event": _store_event(item), "executor": executor,
            "task": task, "at": str(item.get("updated_at") or ""), "source": "store"}


def _silent_stop(item: dict, now: datetime) -> dict | None:
    """A "running" entry with no update past the documented ceiling is a silent stop."""
    last = _parse(item.get("updated_at"))
    if last is None:
        return None
    age = (now - last).total_seconds()
    if age <= SILENT_STOP_AFTER_S:
        return None
    return {**_store_waste(item, WASTE_SILENT_STOP),
            "event": f"in progress, no update for {_silent_phrase(age)}"}


# english-ok-begin: field names of the queue's outcome log, read leniently (the queue writes them in Portuguese)
_OUTCOME_TS_KEYS = ("ts", "t", "time", "timestamp", "hora", "when")
_OUTCOME_TASK_KEYS = ("task", "tarefa", "name", "nome", "id", "spec")
_OUTCOME_EXECUTOR_KEYS = ("executor", "agent", "model", "modelo", "engine", "runner")
_OUTCOME_STATE_KEYS = ("state", "status", "estado", "result", "outcome")
_OUTCOME_ERROR_KEYS = ("error", "erro", "message", "mensagem", "detail", "cause", "causa",
                       "reason", "motivo", "summary", "resumo")
_OUTCOME_FAILURE_STATES = ("fail", "failed", "error", "erro", "timeout", "blocked", "quota", "falha")
# english-ok-end


def _pick(rec: dict, keys) -> str:
    for key in keys:
        value = rec.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _outcome_waste(rec: dict, machine: str) -> dict | None:
    """One queue-dispatch outcome as a waste item, or None when it is a success or has no signal."""
    if not isinstance(rec, dict):
        return None
    state = _pick(rec, _OUTCOME_STATE_KEYS).lower()
    error = _pick(rec, _OUTCOME_ERROR_KEYS)
    if not error and not any(s in state for s in _OUTCOME_FAILURE_STATES):
        return None
    evidence = error or state
    return {"kind": _classify_failure(evidence), "event": _clip(evidence, WASTE_EVENT_MAX),
            "executor": _pick(rec, _OUTCOME_EXECUTOR_KEYS) or "unknown",
            "task": _pick(rec, _OUTCOME_TASK_KEYS), "at": _pick(rec, _OUTCOME_TS_KEYS),
            "source": "outcomes", "machine": machine}


def wastes(logs_dir: Path, agy_queue: Path | None = None,
           now: datetime | None = None) -> dict:
    """Lost work from the real logs, grouped by cause, for checking against each record.

    Returns {"ok": True, "now", "items", "by_kind"}. Each item keeps kind, event, executor, task,
    at and source, so every entry can be found back in delegations.jsonl or the outcome log.
    """
    now = now or datetime.now(timezone.utc)
    items: list[dict] = []
    for item in dl.build(Path(logs_dir))["items"]:
        state = item.get("state")
        if state == "failed":
            items.append(_store_waste(item, _classify_failure(_store_evidence(item))))
        elif state == "running":
            stopped = _silent_stop(item, now)
            if stopped is not None:
                items.append(stopped)
    if agy_queue is not None:
        for machine, _tasks, answers in dl.agy_queues(Path(agy_queue)):
            for rec in dl._read_jsonl(answers / OUTCOMES_FILE):
                waste = _outcome_waste(rec, machine)
                if waste is not None:
                    items.append(waste)
    items.sort(key=lambda w: (w.get("at") or ""), reverse=True)
    by_kind = {k: [w for w in items if w["kind"] == k] for k in WASTE_KINDS}
    return {"ok": True, "now": _iso(now), "items": items, "by_kind": by_kind}


def snapshot(logs_dir: Path, agy_queue: Path | None = None, now: datetime | None = None,
             gpu_reading=None) -> dict:
    """The owner's aggregated read contract: everything the cockpit shows in one payload.

    `GET /api/gui/cockpit` returns this. It reuses the existing readers and never re-derives their
    rules nor talks to any service itself — quotas/balances/no-meter plans come from
    lib_pacing_sources.build, activity and the GPU from activity(), objectives from
    lib_objectives.build and wastes from wastes(). Freshness/error stays per source: each quota and
    balance carries its own `stale`/`stale_reason` or `ok`/`error`, the GPU carries `stale`/`error`,
    objectives carry `ok`/`present`/`error`, and the pacing `sources` list is passed through.
    """
    now = now or datetime.now(timezone.utc)
    pacing = ps.build(agy_queue, now)
    act = activity(logs_dir, agy_queue, now, gpu_reading)
    objectives = lib_objectives.build(agy_queue, logs_dir)
    waste = wastes(logs_dir, agy_queue, now)
    return {
        "ok": True,
        "updated_at": _iso(now),
        "quotas": pacing["subscriptions"],
        "balances": pacing["balances"],
        "unmetered": pacing["unmetered"],
        "activity": act["running"],
        "gpu": act["gpu"],
        "objectives": objectives,
        "wastes": waste["items"],
        "wastes_by_kind": waste["by_kind"],
        "sources": pacing["sources"],
    }
