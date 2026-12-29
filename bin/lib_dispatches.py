#!/usr/bin/env python3
"""lib_dispatches.py — the one list of dispatches that every page of the panel reads.

Before this module each page read its own source: the dispatches page only the ledger of the old
runner, the delegations page only the queue and the connector, the live page only events.jsonl. Work
handed over in one place never showed in the others, and the dispatches page kept showing runs from
months ago because the current agents do not write to that ledger.

`build` joins every source into one item shape (the one of lib_delegations), once per piece of work:

  store, dispatch, agy-ponte  what lib_delegations already lists
  run        runs of events.jsonl that no delegation started (`run:<run id>`)
  ledger     ledger/ledger.jsonl, escalate-ledger.jsonl, batch-ledger.jsonl (`led:<hash>`)
  opencode   sessions of this machine and of the ones that report (lib_sessions, `oc:<machine>:<id>`)
  memory     sessions an AI Memory server recorded, of every agent and machine (lib_memory, `mem:<id>`)
  ready      tasks written and parked in the queue's reserve folder (`ready:<machine>:<name>`): nothing
             runs them until they are started

A queue task and the session it opened are one item: the session gives the reasoning and the calls.
Items carry `card` when a board card is linked to them (lib_board) and `project` (lib_projects).
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import lib_archive
import lib_board
import lib_delegations as dl
import lib_memory
import lib_objectives
import lib_projects
import lib_sessions as ls

READY = "prontas"  # english-ok: the queue's reserve folder
READY_ID_RE = re.compile(r"^ready:([a-z0-9][a-z0-9_-]{0,31}):([A-Za-z0-9][A-Za-z0-9._-]{0,100})$")
# english-ok-begin: the queue's outcome log and its keys
OUTCOMES = "_despachos.jsonl"
O_NAME, O_MODEL, O_START, O_END, O_SECONDS = "nome", "modelo", "inicio", "fim", "segundos"
# english-ok-end
QUEUE_SILENT_S = 6 * 3600
RUN_QUIET_S = 2 * 3600
CACHE_TTL_S = 1.5
ORDER = {"running": 0, "queued": 1, "ready": 2, "failed": 3, "done": 3}
_cache: dict[tuple, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def _ts(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc(stamp) -> str:
    value = _ts(stamp)
    return _iso(value) if value is not None else str(stamp or "")


def ready_dirs(agy_queue: Path | None) -> list[tuple[str, Path]]:
    if agy_queue is None:
        return []
    return [(machine, tasks.parent / tasks.name.replace(dl.TASKS, READY, 1)) for machine, tasks, _ in dl.agy_queues(Path(agy_queue))]


# ── each extra source as items ───────────────────────────────────────────────

def _blank(item_id: str, **kw) -> dict:
    return {"id": item_id, "title": "", "agent": "", "executor": "", "machine": "", "model": "", "provider": "", "source": "",
            "task": "", "state": "done", "stale": False, "summary": "", "created_at": "", "started_at": "", "updated_at": "",
            "steps": [], "thinking": [], "run_id": "", "card_ref": None, **kw}


def _event(ev: dict) -> dict | None:
    kind, ts = ev.get("type"), _utc(ev.get("ts"))
    if kind == "thinking":
        text = ls.clip(ev.get("detail") or ev.get("text"))
        return {"ts": ts, "kind": "thinking", "text": text} if text else None
    if kind == "tool_call":
        return {"ts": ts, "kind": "call", "tool": str(ev.get("tool") or "tool"), "status": "completed",
                "text": ls.clip(ev.get("detail") or ev.get("text") or ev.get("tool"), 1500)}
    if kind == "attempt_started":
        return {"ts": ts, "kind": "step", "text": f"attempt {ev.get('attempt', '?')} started"}
    if kind == "oracle_result":
        return {"ts": ts, "kind": "step", "text": "oracle passed" if str(ev.get("exit")) == "0" else f"oracle failed (exit {ev.get('exit')})"}
    if kind == "run_finished":
        return {"ts": ts, "kind": "end", "text": f"run finished: {ev.get('status', '?')}"}
    return None


def run_items(events: list[dict], linked: set[str], now: float) -> list[dict]:
    """Runs of events.jsonl that no delegation owns."""
    runs: dict[str, dict] = {}
    for ev in events:
        rid = str(ev.get("run_id") or "")
        if not rid or rid in linked:
            continue
        ts = _utc(ev.get("ts"))
        if ev.get("type") == "run_started":
            mode = str(ev.get("mode") or "")
            runs[rid] = _blank(f"run:{rid}", title=str(ev.get("task") or rid), agent=mode or "oracfit", executor=mode or "oracfit",
                               model=str(ev.get("model_id") or ""), source="run", task=str(ev.get("task") or ""), state="running",
                               created_at=ts, started_at=ts, updated_at=ts, run_id=rid)
            continue
        item = runs.get(rid)
        if item is None:
            continue
        item["updated_at"] = max(item["updated_at"], ts)
        entry = _event(ev)
        if entry and entry["kind"] == "thinking":
            item["last_thought"] = entry
        elif entry and entry["kind"] == "call":
            item["last_call"] = entry
        if ev.get("type") == "run_finished":
            status = ev.get("status")
            item["state"] = "done" if status in ("pass", "success") else ("queued" if status == "owner_question" else "failed")
            item["summary"] = "" if item["state"] == "done" else str(status or "")
    for item in runs.values():
        age = now - (_ts(item["updated_at"]) or 0)
        if item["state"] == "running" and age > RUN_QUIET_S:
            item["state"], item["stale"] = "failed", True
    return list(runs.values())


def ledger_id(kind: str, row: dict) -> str:
    key = f"{kind}:{row.get('task_name') or row.get('run_id')}:{row.get('started_at') or row.get('ts')}:{row.get('attempt') or ''}"
    return "led:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def ledger_items(root: Path, logs_dir: Path) -> tuple[list[dict], list[dict]]:
    """(items, declared sources) of the three files the old runner writes when a dispatch ends."""
    out: list[dict] = []
    declared = []
    for kind, path in (("ledger", Path(root) / "ledger" / "ledger.jsonl"), ("escalate", Path(logs_dir) / "escalate-ledger.jsonl"),
                       ("batch", Path(logs_dir) / "batch-ledger.jsonl")):
        rows = [r for r in dl._read_jsonl(path) if "schema" not in r]
        declared.append({"name": kind, "path": str(path), "present": path.is_file()})
        for r in rows:
            if kind == "ledger":
                if not r.get("task_name"):
                    continue
                model = r["model"].get("id") if isinstance(r.get("model"), dict) else r.get("model")
                verdict = str(r.get("oracle_status") or "")
                ok = verdict == "passou" or (verdict == "sem-oraculo" and str(r.get("runner_exit")) == "0")  # english-ok: values the ledger writes
                start, seconds = _utc(r.get("started_at")), r.get("duration_seconds")
                end = _utc(r.get("finished_at")) or start
                usage = {"input": r.get("tokens_input"), "output": r.get("tokens_output"), "reasoning": r.get("tokens_reasoning"), "cost": r.get("cost_usd")}
                out.append(_blank(ledger_id(kind, r), title=str(r["task_name"]), task=str(r["task_name"]), source="ledger",
                                  agent=str(r.get("runner") or "dispatch"), executor=str(r.get("runner") or "dispatch"), model=str(model or ""),
                                  provider=str(r.get("provider_efetivo") or ""), state="done" if ok else "failed",  # english-ok: ledger key
                                  summary="" if ok else f"oracle: {verdict or '?'}, runner exit: {r.get('runner_exit')}",
                                  created_at=start, started_at=start, updated_at=end, duration_seconds=seconds, usage=usage,
                                  session_id=str(r.get("session_id") or ""), log_file=str(r.get("log_file") or ""),
                                  folder=str(r.get("workdir") or "")))
            elif kind == "escalate":
                ok, ts = r.get("result") in ("success", "already-passing"), _utc(r.get("ts"))
                out.append(_blank(ledger_id(kind, r), title=str(r.get("task_name") or "?"), task=str(r.get("task_name") or ""), source="ledger",
                                  agent="escalate", executor="escalate", model=str(r.get("model") or r.get("tier") or ""),
                                  state="done" if ok else "failed", summary=str(r.get("result") or ""), created_at=ts, started_at=ts,
                                  updated_at=ts, duration_seconds=r.get("duration_s")))
            else:
                ts, total, good = _utc(r.get("ts")), r.get("total"), r.get("ok")
                members = [i for i in r.get("items") or [] if isinstance(i, dict)]
                out.append(_blank(ledger_id(kind, r), title=str(r.get("run_id") or "batch"), task=str(r.get("run_id") or ""), source="ledger",
                                  agent="batch", executor="batch", state="done" if total is not None and good == total else "failed",
                                  summary=f"{good}/{total} ok" if total is not None else "", created_at=ts, started_at=ts, updated_at=ts,
                                  duration_seconds=r.get("total_s"),
                                  steps=[{"ts": ts, "text": f"{i.get('task')}: {i.get('result')}"} for i in members][:100]))
    return out, declared


def ready_items(agy_queue: Path | None) -> list[dict]:
    """Tasks parked in the reserve: written, not started. Same header as a queue task."""
    out = []
    for machine, folder in ready_dirs(agy_queue):
        if not folder.is_dir():
            continue
        for it in dl.read_agy_queue(folder.parent, machine, folder, folder / ".none", include_body=False):
            out.append({**it, "id": f"ready:{machine}:{it['task']}", "source": "ready", "state": "ready", "steps": [], "live": False})
    return out


def _outcomes(answers: Path) -> dict[str, dict]:
    return {str(r.get(O_NAME)): r for r in dl._read_jsonl(answers / OUTCOMES) if r.get(O_NAME)}


def _enrich_queue(items: list[dict], agy_queue: Path | None) -> None:
    """Real start and end from the queue's outcome log (file times lie after a fresh clone), and the
    last thought and call from the live log."""
    if agy_queue is None:
        return
    by_machine = {m: (answers, _outcomes(answers)) for m, _tasks, answers in dl.agy_queues(Path(agy_queue))}
    for it in items:
        if it.get("source") != "agy-ponte" or it.get("machine") not in by_machine:
            continue
        answers, outcomes = by_machine[it["machine"]]
        rec = outcomes.get(str(it.get("task")))
        if it["state"] == "running":
            it["started_at"] = it["updated_at"]
        if rec and it["state"] in ("done", "failed"):
            it["started_at"], it["updated_at"] = _utc(rec.get(O_START)), _utc(rec.get(O_END)) or it["updated_at"]
            if it.get("duration_seconds") is None:
                it["duration_seconds"] = rec.get(O_SECONDS)
        if it["state"] == "running" and it.get("live"):
            for ev in [e for raw in dl.live_tail(dl.live_path(answers, it["task"]), 40) for e in _live_events(raw)]:
                slot = {"thinking": "last_thought", "call": "last_call", "text": "last_text"}.get(ev["kind"])
                if slot and not ev.get("count_only"):
                    it[slot] = ev
                it["last_sign_at"] = ev["ts"] or it.get("last_sign_at")


CALL_MARKS = ((re.compile(r"^\$ "), "bash"), (re.compile(r"^\u2190 (?:Write|Edit|Patch|Update) "), "write"), (re.compile(r"^\u2192 Read "), "read"),
              (re.compile(r"^% (?=Web)"), "web"), (re.compile(r"^[\u2192\u2190\u2731*%|>\u2699] "), "tool"))


def _live_events(ev: dict) -> list[dict]:
    """One line of the queue's live log in the shape of session events. The runner of the opencode
    executors writes plain text, with a mark in front of each tool call: the marks become calls."""
    kind, text = ev.get("kind"), str(ev.get("text") or "").strip()
    ts = ev.get("ts") or ""
    if not text:
        return []
    if kind == "thinking":
        # the Antigravity CLI only says how many tokens it thought, never the thought itself
        return [{"ts": ts, "kind": "thinking", "text": ls.clip(text), "count_only": bool(re.match(r"^pensou \d+ tokens", text))}]  # english-ok: text the queue runner writes
    if kind in ("error", "plan", "start", "end", "result"):
        return [{"ts": ts, "kind": kind, "text": ls.clip(text)}]
    out: list[dict] = []
    fallback = {"command": "bash", "file": "write", "tool": "tool"}.get(str(kind))
    for line in ([text] if fallback else text.splitlines()):
        for mark, tool in CALL_MARKS:
            if mark.match(line):
                out.append({"ts": ts, "kind": "call", "tool": tool, "status": "completed", "text": ls.clip(mark.sub("", line), 1500)})
                break
        else:
            if fallback:
                out.append({"ts": ts, "kind": "call", "tool": fallback, "status": "completed", "text": ls.clip(line, 1500)})
            elif out and out[-1]["kind"] == "text":
                out[-1]["text"] += "\n" + ls.clip(line)
            elif line.strip():
                out.append({"ts": ts, "kind": "text", "text": ls.clip(line)})
    return out


def _join_sessions(items: list[dict], sessions: list[dict]) -> list[dict]:
    """Give each queue task, delegation or ledger row the session it opened; return the loose ones."""
    by_task: dict[tuple[str, str], dict] = {}
    by_session: dict[str, dict] = {}
    for it in items:
        if it.get("source") == "agy-ponte":
            by_task[(str(it.get("machine")), str(it.get("task")))] = it
        if it.get("session_id"):
            by_session[str(it["session_id"])] = it
    loose = []
    for ses in sessions:  # newest first, so a task that ran twice keeps its last session
        owner = by_task.get((ses["machine"], ses.get("queue_task") or "")) or by_session.get(ses["session_id"])
        if owner is None:
            loose.append(ses)
            continue
        if owner.get("session_item"):
            continue
        owner["session_item"] = ses["id"]
        for key in ("last_thought", "last_call", "last_text"):
            if ses.get(key):
                owner[key] = ses[key]
        owner["card_ref"] = owner.get("card_ref") or ses.get("card_ref")
        if owner["state"] == "running":
            owner["last_sign_at"] = max(str(owner.get("last_sign_at") or ""), ses["updated_at"])
    return loose


def _join_memory(items: list[dict], recorded: list[dict]) -> list[dict]:
    """Sessions of the AI Memory server that no other source shows. The same OpenCode session read from
    its own database says more (thoughts, commands), so that one stays."""
    by_session = {str(it.get("session_id")) for it in items if it.get("session_id")}
    seen = [(str(it.get("folder")), _ts(it.get("started_at"))) for it in items if it.get("source") == "opencode"]
    out = []
    for ses in recorded:
        start = _ts(ses["started_at"])
        twin = ses["agent"] == "opencode" and any(f == ses["folder"] and at is not None and start is not None and abs(at - start) < 90 for f, at in seen)
        if ses["session_id"] not in by_session and not twin:
            out.append(ses)
    return out


def _drop_covered(ledger: list[dict], items: list[dict]) -> list[dict]:
    """A run and the ledger rows of its attempts are the same work: keep the run, which has the timeline."""
    spans: dict[str, list[tuple[float, float]]] = {}
    for it in items:
        if it.get("run_id") and it.get("task"):
            start, end = _ts(it.get("started_at") or it.get("created_at")), _ts(it.get("updated_at"))
            if start is not None and end is not None:
                spans.setdefault(str(it["task"]), []).append((start - 5, end + 60))
    out = []
    for row in ledger:
        at = _ts(row.get("started_at"))
        covered = at is not None and any(
            (row["task"] == task or str(row["task"]).startswith(task + "-")) and any(a <= at <= b for a, b in ranges)
            for task, ranges in spans.items())
        if not covered:
            out.append(row)
    return out


def queue_health(sources: list[dict], agy_queue: Path | None, now: float) -> list[dict]:
    """When each queue last gave a sign. A queue that stopped looks exactly like an empty one, so the
    pages say it out loud instead of showing "nothing running"."""
    out = []
    if agy_queue is None:
        return out
    for machine, _tasks, answers in dl.agy_queues(Path(agy_queue)):
        stamps = [_ts(dl._to_utc(dl._read_json(answers / name).get(dl.QUOTA_UPDATED))) for name in ("_cota.json", "_status.json")]  # english-ok: queue files
        stamps = [s for s in stamps if s]
        last = max(stamps) if stamps else None
        out.append({"machine": machine, "last_sign_at": _iso(last) if last else "",
                    "silent": last is None or now - last > QUEUE_SILENT_S,
                    "silent_seconds": round(now - last) if last else None})
    return out


# ── the list ─────────────────────────────────────────────────────────────────

def _build(root: Path, logs_dir: Path, agy_queue: Path | None, now: float) -> dict:
    base = dl.build(logs_dir, agy_queue)
    items = base["items"]
    _enrich_queue(items, agy_queue)
    linked = {str(it.get("run_id")) for it in items if it.get("run_id")}
    items = items + run_items(dl._read_jsonl(Path(logs_dir) / "events.jsonl"), linked, now)
    ledger, ledger_sources = ledger_items(root, logs_dir)
    items += _drop_covered(ledger, items)
    local = ls.local_sessions(now=now)
    remote = ls.remote_sessions(logs_dir, now=now)
    sessions = local["items"] + [it for machine in remote for it in machine["items"]]
    items += _join_sessions(items, sessions)
    memory = lib_memory.read(now)
    items += _join_memory(items, memory["items"])
    items += ready_items(agy_queue)
    lib_board.attach_cards(logs_dir, items)
    lib_projects.attach(lib_projects.registry(logs_dir, lib_board.titles(logs_dir)), items)
    gone, task_fronts = lib_archive.Archive(logs_dir), lib_objectives.task_fronts(agy_queue)
    for it in items:
        it["archived"] = gone.dispatch(it, task_fronts.get(str(it.get("task")), []) if it.get("source") in ("agy-ponte", "ready") else ())
    items.sort(key=lambda it: str(it.get("updated_at") or ""), reverse=True)
    items.sort(key=lambda it: ORDER.get(str(it.get("state")), 9))
    sources = base["sources"] + ledger_sources + [
        {"name": f"opencode ({ls.machine_name()})", "path": local["path"], "present": local["present"], "error": local["error"]}]
    sources += [{"name": f"opencode ({m['machine']})", "path": None, "present": True, "last_sign_at": m["at"], "silent": m["silent"]} for m in remote]
    if memory["on"]:
        sources.append({"name": "ai-memory", "path": None, "present": bool(memory["at"]), "last_sign_at": memory["at"], "error": memory["error"]})
    counts = {s: sum(1 for it in items if it.get("state") == s and not it["archived"]) for s in (*dl.STATES, "ready")}
    counts["archived"] = sum(1 for it in items if it["archived"])
    return {"ok": True, "items": items, "counts": counts, "sources": sources, "queues": queue_health(sources, agy_queue, now),
            "now": _iso(now)}


def build(root: Path, logs_dir: Path, agy_queue: Path | None = None, fresh: bool = False) -> dict:
    """The whole list. Several pages poll it every few seconds, so one answer serves them for CACHE_TTL_S."""
    key = (str(root), str(logs_dir), str(agy_queue))
    if not fresh:
        with _cache_lock:
            hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
            return hit[1]
    data = _build(Path(root), Path(logs_dir), agy_queue, time.time())
    with _cache_lock:
        _cache[key] = (time.monotonic(), data)
    return data


def forget() -> None:
    """After a write the next read must show it, on every page."""
    with _cache_lock:
        _cache.clear()


def find(root: Path, logs_dir: Path, agy_queue: Path | None, item_id: str) -> dict | None:
    return next((it for it in build(root, logs_dir, agy_queue)["items"] if it["id"] == item_id), None)


# ── one item with everything ─────────────────────────────────────────────────

def _log_tail(path: str) -> str:
    """The end of a dispatch log named by the ledger; only a .log inside a .dispatch/logs folder."""
    if not path:
        return ""
    real = Path(path).expanduser().resolve()
    if real.suffix != ".log" or real.parent.name != "logs" or real.parent.parent.name != ".dispatch" or not real.is_file():
        return ""
    with real.open("rb") as f:
        f.seek(max(0, real.stat().st_size - 24000))
        return ls.clip(f.read().decode("utf-8", "replace"), 16000)


def _plan(events: list[dict]) -> list[dict]:
    """The last plan the Antigravity CLI printed: `x done | > doing | o todo` with the queue's marks."""
    last = next((e["text"] for e in reversed(events) if e["kind"] == "plan"), "")
    marks = {"\u2713": "done", "\u25b6": "doing", "\u25cb": "todo"}
    return [{"status": marks[p.strip()[0]], "text": p.strip()[1:].strip()} for p in last.split(" | ") if p.strip() and p.strip()[0] in marks]


def detail(root: Path, logs_dir: Path, agy_queue: Path | None, item_id: str) -> dict | None:
    """The item plus `events` (its timeline), `now` (last thought, last call, what is done), `request`
    and `response`. The best source wins: the agent's own session, then the queue's live log, then
    the recorded steps."""
    item = find(root, logs_dir, agy_queue, item_id)
    if item is None:
        return None
    item = dict(item)
    events: list[dict] = []
    plan: list[dict] = []
    session = None
    if item["source"] == "opencode":
        session = ls.timeline(logs_dir, item["id"])
    elif item["source"] == "memory":
        session = lib_memory.timeline(item["id"])
    elif item.get("session_item"):
        session = ls.timeline(logs_dir, item["session_item"])
    elif item.get("session_id"):
        session = ls.local_timeline(item["session_id"])
    if item["source"] in ("agy-ponte", "ready"):
        full = _queue_body(agy_queue, item)
        item["request"], item["response"] = full.get("request", ""), full.get("response", "")
    if session and session["events"]:
        events, plan = session["events"], session["now"]["plan"]
        item["request"] = item.get("request") or session["request"]
        item["response"] = item.get("response") or (session["response"] if item["state"] != "running" else "")
        item["truncated"] = session.get("truncated", False)
        origin = "session"
    elif item["source"] == "agy-ponte" and item.get("live"):
        answers = next(a for m, _t, a in dl.agy_queues(Path(agy_queue)) if m == item["machine"])
        live = dl.read_live(dl.live_path(answers, item["task"]))
        events = [e for raw in live["events"] for e in _live_events(raw)][-ls.EVENT_CAP:]
        plan, origin = _plan(events), "live"
    else:
        origin = "steps"
        if item.get("run_id"):
            raw = [ev for ev in dl._read_jsonl(Path(logs_dir) / "events.jsonl") if str(ev.get("run_id")) == item["run_id"]]
            events = [e for e in map(_event, raw) if e]
        if item["source"] in ("mcp", "llms-delegate") or not events:
            notes = [{"ts": s.get("ts") or "", "kind": "call" if str(s.get("text", "")).startswith("tool ") else "step", "seq": s.get("seq", 0),
                      "text": ls.clip(str(s.get("text", "")).removeprefix("tool ")), "tool": "", "status": "completed"} for s in item.get("steps") or []]
            notes += [{"ts": t.get("ts") or "", "kind": "thinking", "seq": t.get("seq", 0), "text": ls.clip(t.get("text"))} for t in item.get("thinking") or []]
            own = {(e["ts"], e["text"]) for e in events}
            events += [n for n in notes if (n["ts"], n["text"]) not in own]
            events.sort(key=lambda e: (e["ts"], e.get("seq", 0)))
        log = _log_tail(item.get("log_file") or "")
        if log:
            item["log_tail"] = log
        events = events[-ls.EVENT_CAP:]
    item.setdefault("request", item.get("title", ""))
    item.setdefault("response", item.get("summary", ""))
    now = ls.summarize(events, plan)
    if now["last_thought"] and now["last_thought"].get("count_only"):
        real = next((e for e in reversed(events) if e["kind"] == "thinking" and not e.get("count_only")), None)
        now["last_thought"], now["thought_hidden"] = real, real is None
    item.update({"events": events, "now": now, "events_from": origin})
    item.pop("log_file", None)
    return item


def _queue_body(agy_queue: Path | None, item: dict) -> dict:
    ready = item["source"] == "ready"
    for machine, tasks, answers in dl.agy_queues(Path(agy_queue)) if agy_queue else []:
        if machine != item["machine"]:
            continue
        folder = dict(ready_dirs(agy_queue))[machine] if ready else tasks
        found = dl.read_agy_queue(folder.parent, machine, folder, folder / ".none" if ready else answers, include_body=True)
        return next((it for it in found if it["task"] == item["task"]), {})
    return {}


def revision(item: dict) -> str:
    """Changes when anything the page draws changes, so an unchanged poll costs a few bytes."""
    return hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]
