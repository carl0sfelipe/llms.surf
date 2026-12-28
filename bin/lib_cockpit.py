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

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

import lib_delegations as dl
import lib_objectives
import lib_pace_alerts
import lib_pacing as lp
import lib_pacing_sources as ps
import lib_quota_relay

# A "running" entry with no update this long is unknown, not alive. The waste list uses the same limit,
# so one screen never says "running" and "silent stop" about the same work.
RUN_STALE_AFTER_S = 1800
QUEUE_STALE_AFTER_S = 12 * 3600  # the queue between machines reports only at the start and at the end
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


def _freshness(last_activity_at: str, now: datetime, limit_s: float = RUN_STALE_AFTER_S) -> tuple[str, bool, str | None]:
    """A running entry is "running" only while its last update is recent; otherwise "unknown"."""
    last = _parse(last_activity_at)
    if last is None:
        return UNKNOWN_STATE, True, "no update time"
    age = (now - last).total_seconds()
    if age > limit_s:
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
    state, stale, reason = _freshness(last_activity, now, QUEUE_STALE_AFTER_S if _source_of(item) == "agy-ponte" else RUN_STALE_AFTER_S)
    start_dt = _parse(started)
    duration = (now - start_dt).total_seconds() if start_dt is not None else None
    return {
        "id": str(item.get("id") or ""),
        "executor": str(item.get("agent") or item.get("model") or "dispatch"),
        "model": str(item.get("model") or ""),
        "provider": str(item.get("provider") or ""), "silence": item.get("silence"),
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

SILENT_STOP_AFTER_S = RUN_STALE_AFTER_S  # the documented dispatch ceiling (DISPATCH_TIMEOUT, 30 min)
WASTE_EVENT_MAX = 240
OUTCOMES_FILE = "_despachos.jsonl"  # english-ok: the queue's own log filename

# english-ok-begin: strings matched against log text the queue and the runners write, in any language
_TIMEOUT_EVIDENCE = ("timeout", "timed out", "timed-out", "stopped after", "exit 124", "watchdog")
_PERMISSION_EVIDENCE = ("permission denied", "not permitted", "access denied",
                        "operation not permitted", "external_directory", "auto-rejecting", "eacces",
                        "permissão", "sem permissão", "recusada", "recusou", "não permitido")
_QUOTA_EVIDENCE = ("quota", "rate limit", "rate-limited", "too many requests",
                   "insufficient balance", "exhausted", "cota", "sem saldo", "esgotada", "esgotado")
# english-ok-end


HTTP_429 = re.compile(r"(?<![\d.,])429(?![\d]|[.,]\d)")  # the status code, not digits of a token count or a cost


def _classify_failure(text: str) -> str:
    """The cause evidenced by the failure text, or WASTE_UNIDENTIFIED when none is proven."""
    low = (text or "").lower()
    if not low:
        return WASTE_UNIDENTIFIED
    if any(e in low for e in _PERMISSION_EVIDENCE):
        return WASTE_PERMISSION
    if any(e in low for e in _TIMEOUT_EVIDENCE):
        return WASTE_TIMEOUT
    if any(e in low for e in _QUOTA_EVIDENCE) or HTTP_429.search(low):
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
_OUTCOME_TS_KEYS = ("ts", "t", "time", "timestamp", "hora", "when", "fim", "inicio")
_OUTCOME_TASK_KEYS = ("task", "tarefa", "name", "nome", "id", "spec")
_OUTCOME_EXECUTOR_KEYS = ("executor", "agent", "model", "modelo", "engine", "runner")
_OUTCOME_STATE_KEYS = ("state", "status", "estado", "result", "outcome", "resultado")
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


def _outcome_error_file(answers: Path | None, task: str) -> str:
    """The queue writes the cause next to the answer, not in the outcome line."""
    if answers is None or not task or "/" in task:
        return ""
    try:
        text = (answers / f"{task}.erro.txt").read_text(encoding="utf-8", errors="replace")  # english-ok: the queue's file name
    except OSError:
        return ""
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _outcome_waste(rec: dict, machine: str, answers: Path | None = None) -> dict | None:
    """One queue-dispatch outcome as a waste item, or None when it is a success or has no signal."""
    if not isinstance(rec, dict):
        return None
    state = _pick(rec, _OUTCOME_STATE_KEYS).lower()
    error = _pick(rec, _OUTCOME_ERROR_KEYS)
    if not error and not any(s in state for s in _OUTCOME_FAILURE_STATES):
        return None
    evidence = error or _outcome_error_file(answers, _pick(rec, _OUTCOME_TASK_KEYS)) or state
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
                waste = _outcome_waste(rec, machine, answers)
                if waste is not None:
                    items.append(waste)
    items.sort(key=lambda w: (w.get("at") or ""), reverse=True)
    by_kind = {k: [w for w in items if w["kind"] == k] for k in WASTE_KINDS}
    return {"ok": True, "now": _iso(now), "items": items, "by_kind": by_kind}


# ── one row per executor: model, % used, burn per hour, when it runs dry, reset, tasks ──────
# The owner's first question is "who is working, on what model, and how fast is each plan being
# spent". Each row joins what the readers above already measured; nothing here calls a service.
EXECUTORS_FILE = Path(__file__).resolve().parent.parent / "data" / "executors.json"
BALANCE_RATE_LOOKBACK_H = 6.0
BALANCE_SAMPLE_SOURCE = "balance"


def executor_specs(path: Path | None = None) -> list[dict]:
    """The configured executors; a missing or broken file gives an empty list, never a crash."""
    try:
        import json
        doc = json.loads(Path(path or EXECUTORS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc.get("executors") if isinstance(doc, dict) else None
    return [r for r in rows or [] if isinstance(r, dict) and r.get("id")]


def _codex_model() -> str:
    """The model the Codex CLI is configured to use (~/.codex/config.toml `model = "..."`)."""
    try:
        text = (ps.codex_home() / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "model" and value.strip():
            return value.strip().strip('"').strip("'")
    return ""


def _matches(entry: dict, names: list[str]) -> bool:
    raw = " ".join(str(entry.get(k) or "") for k in ("executor", "agent")).lower()
    tokens = {raw.strip()} | {t for t in raw.replace("@", " ").replace("/", " ").split() if t}
    return any(n.lower() in tokens or raw.startswith(n.lower() + "@") for n in names)


def _machine_of(entry: dict) -> str:
    """The queue names a worker executor@machine; without the @ the machine is not known."""
    for key in ("executor", "agent"):
        _, at, machine = str(entry.get(key) or "").partition("@")
        if at:
            return machine.strip().lower().split("/")[0]
    return ""


def _running_part(entries: list[dict]) -> dict:
    return {"running": [{"title": a.get("title"), "doing": a.get("doing"), "state": a.get("state"),
                         "duration_seconds": a.get("duration_seconds")} for a in entries],
            "running_count": len(entries)}


def _balance_rate(balance: dict, now: datetime) -> float | None:
    """Money spent per hour, from balance samples taken since the last top-up (estimated)."""
    total = balance.get("total")
    try:
        total = float(total)
    except (TypeError, ValueError):
        return None
    points = ps._record_sample(BALANCE_SAMPLE_SOURCE, str(balance.get("id") or ""), -total, "", now)
    start = 0
    for i in range(1, len(points)):
        if points[i][1] < points[i - 1][1]:  # the balance went up: a top-up starts a new run
            start = i
    run = points[start:]
    if len(run) < 2:
        return None
    t_now, spent_now = run[-1]
    for t, spent in run:
        hours = (t_now - t).total_seconds() / 3600
        if hours <= BALANCE_RATE_LOOKBACK_H:
            return None if hours < 10 / 60 else max(0.0, (spent_now - spent) / hours)
    return None


def _window_row(w: dict) -> dict:
    limit = w.get("limit") or 0
    burn = (w["v_now"] / limit * 100) if (w.get("v_now") is not None and limit) else None
    return {"label": w.get("label"), "used_pct": round(w["used_pct"] * 100, 1) if w.get("used_pct") is not None else None,
            "burn_pct_per_hour": round(burn, 2) if burn is not None else None,
            "reset_at": w.get("reset_at"), "eta_hours": w.get("eta_hours"),
            "dry_before_reset": bool(w.get("dry_before_reset")), "reset_passed": bool(w.get("reset_passed")),
            "estimated": bool(w.get("estimated_rate")), "extra_resets": int(w.get("extra_resets") or 0)}


def _eta_at(now: datetime, hours) -> str | None:
    if hours is None:
        return None
    from datetime import timedelta
    return _iso(now + timedelta(hours=float(hours)))


# What the pace says to do next, from the governing window's zone (lib_pacing): spend more when the
# plan would reset with quota left, hold in the sweet spot, brake when it would run dry first.
PACE_ADVICE = {"blue": "accelerate", "green": "hold", "nitro": "hold", "yellow": "brake", "red": "brake_now"}


def _advice(sub: dict, row: dict) -> str:
    if sub.get("exhausted") or row.get("exhausted"):
        # an exhausted window the owner can refill with an extra reset is not a wait
        full = [w for w in sub.get("windows") or [] if w.get("exhausted")]
        if full and all((w.get("extra_resets") or 0) > 0 for w in full):
            return "use_extra_reset"
        return "wait_reset"
    if sub.get("agent_blocked"):
        return "stop"
    alert = row.get("pace_alert") or {}
    if alert.get("kind") in ("brake", "save"):  # the zone counts an extra reset as quota at hand; the alert does not
        return lib_pace_alerts.ADVICE[alert["kind"]]
    return PACE_ADVICE.get(str(sub.get("zone") or ""), "measuring")


def _quota_row(base: dict, sub: dict, now: datetime) -> dict:
    windows = sub.get("windows") or []
    gov = next((w for w in windows if w.get("window_id") == sub.get("governing_window")), None)
    # the row's headline is the window closest to running out: exhausted first, then most used
    head = max(windows, key=lambda w: (bool(w.get("exhausted")), w.get("used_pct") or -1), default=gov)
    head = gov if (gov and gov.get("dry_before_reset") and not (head or {}).get("exhausted")) else head
    row = dict(base)
    row.update({"kind": "quota", "source_id": sub.get("id"), "label": sub.get("label") if base.get("quota", "").endswith("-") else base["label"],
                "windows": [_window_row(w) for w in windows],
                "updated_at": sub.get("updated_at"), "stale": bool(sub.get("stale")),
                "stale_reason": sub.get("stale_reason"), "zone": sub.get("zone"),
                "exhausted": bool(sub.get("exhausted")), "alert": sub.get("alert")})
    if head:
        h = _window_row(head)
        row.update({"used_pct": h["used_pct"], "window": h["label"], "burn_pct_per_hour": h["burn_pct_per_hour"],
                    "reset_at": h["reset_at"], "dry_before_reset": h["dry_before_reset"],
                    "eta_at": None if head.get("exhausted") else _eta_at(now, head.get("eta_hours")),
                    "estimated": h["estimated"], "extra_resets": h["extra_resets"]})
    row["pace_alert"] = lib_pace_alerts.for_subscription(sub, now)
    row["advice"] = _advice(sub, row)
    return row


# Consumption: when did this executor last use quota or money, and is that a problem now.
IDLE_ALERT_S = 30 * 60  # GLM's weekly window moves in whole percents: shorter limits would cry wolf


def last_use_path() -> Path:
    return ps.samples_path().with_name("last-use.json")


def track_use(rows: list[dict], now: datetime) -> None:
    """Set `last_use_at` / `watched_since` on each metered row, comparing with the previous reading.

    A window whose reset changed starts over, so a reset is never read as consumption nor as a stop.
    """
    path = last_use_path()
    try:
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    for row in rows:
        if row.get("no_reading") or row.get("stale"):
            readings = {}
        elif row.get("kind") == "quota":
            readings = {str(w.get("label")): [w.get("reset_at"), w["used_pct"]]
                        for w in row.get("windows") or [] if w.get("used_pct") is not None}
        elif row.get("kind") == "balance" and row.get("balance") is not None:
            readings = {"balance": [None, -float(row["balance"])]}
        else:
            continue
        key = str(row.get("source_id") or row["id"])
        old = seen.get(key) if isinstance(seen.get(key), dict) else {}
        before = old.get("readings") or {}
        used = any(name in before and value > before[name][1]
                   and _same_cycle(before[name][0], reset) for name, (reset, value) in readings.items())
        entry = {"readings": {**before, **readings}, "since": old.get("since") or _iso(now),
                 "last_use_at": _iso(now) if used else old.get("last_use_at")}
        seen[key] = entry
        row["last_use_at"], row["watched_since"] = entry["last_use_at"], entry["since"]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(json.dumps(seen), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _same_cycle(a, b) -> bool:
    """Some sources recompute the reset on each reading: a few minutes apart is the same cycle."""
    ta, tb = _parse(a), _parse(b)
    return a == b or (ta is not None and tb is not None and abs((ta - tb).total_seconds()) < 600)


def use_alert(row: dict, now: datetime) -> dict | None:
    """`stuck`: a task runs but nothing is consumed. `idle`: nothing runs and quota will be lost at reset."""
    since = _parse(row.get("last_use_at")) or _parse(row.get("watched_since"))
    if since is None or row.get("stale") or row.get("exhausted"):
        return None
    quiet = (now - since).total_seconds()
    if quiet < IDLE_ALERT_S:
        return None
    if row.get("running_count"):
        # a task that just started has not had time to move the meter
        oldest = max((r.get("duration_seconds") or 0) for r in row["running"])
        return {"kind": "stuck", "quiet_seconds": int(quiet)} if oldest >= IDLE_ALERT_S else None
    if row.get("kind") == "quota" and row.get("advice") == "accelerate":
        return {"kind": "idle", "quiet_seconds": int(quiet)}
    return None


def executors(snap: dict, now: datetime | None = None, specs: list[dict] | None = None) -> list[dict]:
    """One row per configured executor, joining quotas, balances, no-meter plans, the GPU and tasks."""
    now = now or datetime.now(timezone.utc)
    specs = executor_specs() if specs is None else specs
    quotas = snap.get("quotas") or []
    balances = {str(b.get("id")): b for b in snap.get("balances") or []}
    unmetered = {str(u.get("id")): u for u in snap.get("unmetered") or []}
    activity = snap.get("activity") or []
    rows: list[dict] = []
    for spec in specs:
        names = [str(n) for n in spec.get("match") or []] + [str(spec["id"])]
        running = [a for a in activity if _matches(a, names)]
        model = str(spec.get("model") or "")
        if spec["id"] == "codex":
            model = _codex_model() or model
        live_models = [str(a.get("model")) for a in running if a.get("model")]
        base = {"id": str(spec["id"]), "label": str(spec.get("label") or spec["id"]),
                "model": live_models[-1] if live_models else model,
                **_running_part(running), "kind": "none", "quota": str(spec.get("quota") or "")}
        if spec.get("quota"):
            qid = str(spec["quota"])
            subs = [q for q in quotas if (q.get("id") == qid or (qid.endswith("-") and str(q.get("id", "")).startswith(qid)))]
            if subs:
                for sub in subs:
                    machine = str(sub.get("id", ""))[len(qid):].lower() if qid.endswith("-") else ""
                    mine = [a for a in running if not machine or _machine_of(a) in ("", machine)]
                    rows.append(_quota_row({**base, **_running_part(mine)}, sub, now))
                continue
            base.update({"kind": "quota", "no_reading": True})
        elif spec.get("balance"):
            b = balances.get(str(spec["balance"]))
            if b and b.get("ok"):
                rate = _balance_rate(b, now)
                try:
                    total = float(b.get("total"))
                except (TypeError, ValueError):
                    total = None
                base.update({"kind": "balance", "balance": total, "currency": b.get("currency"),
                             "available": bool(b.get("available")), "updated_at": b.get("checked_at"),
                             "spend_per_hour": round(rate, 4) if rate is not None else None,
                             "eta_at": _eta_at(now, total / rate) if (rate and total is not None) else None,
                             "estimated": True})
            else:
                base.update({"kind": "balance", "no_reading": True,
                             "stale_reason": (b or {}).get("error") or "sem leitura do saldo"})  # english-ok: UI text
        elif spec.get("unmetered"):
            u = unmetered.get(str(spec["unmetered"]))
            base.update({"kind": "unmetered", "plan": (u or {}).get("quota", "")})
        elif spec.get("gpu"):
            g = snap.get("gpu") or {}
            base.update({"kind": "gpu", "state": g.get("state"), "utilization_pct": g.get("utilization_pct"),
                         "processes": g.get("processes"), "updated_at": g.get("checked_at"),
                         "stale": bool(g.get("stale")), "stale_reason": g.get("stale_reason")})
        rows.append(base)
    track_use(rows, now)
    for row in rows:
        row["use_alert"] = use_alert(row, now)
    return rows


def start_sampler(logs_dir: Path, agy_queue: Path | None) -> threading.Thread | None:
    """Read the quotas every ORACFIT_QUOTA_SAMPLE_S seconds even with no page open, so "last used at"
    is a measurement and not the time somebody looked. Off unless the variable is set (60 or more)."""
    try:
        every = float(os.environ.get("ORACFIT_QUOTA_SAMPLE_S") or 0)
    except ValueError:
        every = 0
    if every < 60:
        return None

    def loop() -> None:
        pause = threading.Event()
        while True:
            try:
                snapshot(logs_dir, agy_queue)
            except Exception as exc:  # noqa: BLE001 — a failed reading must not end the sampling
                print(f"quota sampler: {type(exc).__name__}: {exc}", flush=True)
            pause.wait(every)

    thread = threading.Thread(target=loop, name="quota-sampler", daemon=True)
    thread.start()
    return thread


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
    pacing = lib_quota_relay.build(logs_dir, agy_queue, now)
    act = activity(logs_dir, agy_queue, now, gpu_reading)
    objectives = lib_objectives.build(agy_queue, logs_dir)
    waste = wastes(logs_dir, agy_queue, now)
    snap = {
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
    try:
        snap["executors"] = executors(snap, now)
    except Exception as exc:  # noqa: BLE001 - a row bug must not blank the rest of the cockpit
        snap["executors"] = []
        snap["executors_error"] = f"{type(exc).__name__}: {exc}"
    return snap
