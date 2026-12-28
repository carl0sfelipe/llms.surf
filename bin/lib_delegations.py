#!/usr/bin/env python3
"""lib_delegations.py — one to-do list of every delegation, for the panel and the MCP connector.

A delegation is one piece of work handed to an agent. The owner wants to open the panel and see,
for each one: title, agent/model, state (queued, running, done, failed), its steps and when things
happened. Three sources feed the list, each declared by name (rule 38: a missing source is shown
as missing, it never silently disappears):

  store      <logs-dir>/delegations.jsonl — append-only records written by the MCP connector
             (bin/lib_mcp.py): an agent that works elsewhere (a cloud chat, a thread) calls
             track/step/finish; `delegate` starts a real llms.surf dispatch and records it here.
  dispatch   <logs-dir>/events.jsonl — for a delegation that started a dispatch, its run is
             matched by task name and its events become steps (attempts, oracle, thinking).
  agy-ponte  a checkout of the git queue that runs the Antigravity CLI, one queue per machine (`tarefas/*.md` in,  english-ok: queue paths
             `respostas/<name>.json|.md|.erro.txt` out; `tarefas-<machine>/` + `respostas-<machine>/` for other  english-ok: queue paths
             machines; `_status.json` marks running tasks, `_cota.json` the quota left; english-ok: queue paths). READ-ONLY: this module never writes there.

Record format (one JSON object per line, v=1):
  {"v":1,"ts":"…Z","op":"create","id":"d-…","title":"…","agent":"…","model":"…","source":"mcp",
   "task":"<dispatch task name, optional>"}
  {"v":1,"ts":"…Z","op":"step","id":"d-…","text":"…","kind":"step|thinking"}
  {"v":1,"ts":"…Z","op":"state","id":"d-…","state":"queued|running|done|failed","summary":"…"}
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # loaded by path in some tests
import lib_sessions  # noqa: E402

STATES = ("queued", "running", "done", "failed")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,180}$")
AGY_DEFAULT_MODEL = os.environ.get("AGY_MODELO", "gemini-helium-high")  # english-ok: the queue's env var
AGY_DEFAULT_EXECUTOR = "antigravity"
# The model each queue executor runs when the task names none (the Beelink wrappers' defaults).
QUEUE_EXECUTOR_MODELS = {"glm": "glm-5.3-flash", "deepseek": "deepseek-flash", "go": "deepseek-v4.1-flash",
                         "dsh": "deepseek-flash", "browser-use": "deepseek-flash"}
# Who bills and serves the call, by model prefix, then by executor.
PROVIDER_LABELS = {"zai-coding": "Z.ai (plano Coding)", "opencode-go-key": "OpenCode Go", "deepseek": "DeepSeek API"}
EXECUTOR_PROVIDERS = {"glm": "Z.ai (plano Coding)", "go": "OpenCode Go", "antigravity": "Google (Antigravity)",
                      "copilot": "GitHub Copilot"}
MAX_TEXT = 4000
MAX_BODY = 16000
MAX_STEPS = 200
THINKING_TAIL = 40

_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id() -> str:
    return "d-" + time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)


def _clip(text, limit: int = MAX_TEXT) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def store_path(logs_dir: Path) -> Path:
    return Path(logs_dir) / "delegations.jsonl"


def append(logs_dir: Path, record: dict) -> dict:
    """Append one record; `ts` and `v` are filled in. Returns the record as written."""
    rec = {"v": 1, "ts": now_iso(), **record}
    path = store_path(logs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    with _lock:
        with path.open("a", encoding="utf-8") as f:
            f.write(line)
    return rec


def create(logs_dir: Path, title: str, agent: str, model: str = "", source: str = "mcp",
           task: str = "", state: str = "queued", card: dict | None = None) -> dict:
    title = _clip(title, 200).strip()
    if not title:
        raise ValueError("title is required")
    if state not in STATES:
        raise ValueError(f"state must be one of {', '.join(STATES)}")
    did = new_id()
    rec = {"op": "create", "id": did, "title": title, "agent": _clip(agent, 80),
           "model": _clip(model, 120), "source": source, "task": task}
    if card:
        rec["card"] = card
    append(logs_dir, rec)
    append(logs_dir, {"op": "state", "id": did, "state": state})
    return {"id": did}


def add_step(logs_dir: Path, did: str, text: str, kind: str = "step") -> None:
    if kind not in ("step", "thinking"):
        raise ValueError("kind must be step or thinking")
    text = _clip(text).strip()
    if not text:
        raise ValueError("text is required")
    append(logs_dir, {"op": "step", "id": did, "text": text, "kind": kind})


def set_state(logs_dir: Path, did: str, state: str, summary: str = "") -> None:
    if state not in STATES:
        raise ValueError(f"state must be one of {', '.join(STATES)}")
    rec = {"op": "state", "id": did, "state": state}
    if summary:
        rec["summary"] = _clip(summary)
    append(logs_dir, rec)


def _read_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue  # a torn last line while a writer appends: skip, never crash the panel
                if isinstance(doc, dict):
                    out.append(doc)
    except OSError:
        pass
    return out


def fold_store(records: list[dict]) -> dict[str, dict]:
    items: dict[str, dict] = {}
    order = 0
    for rec in records:
        did = str(rec.get("id", ""))
        op = rec.get("op")
        ts = rec.get("ts", "")
        if op == "create":
            items[did] = {
                "id": did, "title": rec.get("title", ""), "agent": rec.get("agent", ""),
                "model": rec.get("model", ""), "source": rec.get("source", "mcp"),
                "task": rec.get("task", ""), "state": "queued", "summary": "",
                "created_at": ts, "updated_at": ts, "steps": [], "thinking": [], "run_id": "",
            }
            if isinstance(rec.get("card"), dict):
                items[did]["card_ref"] = rec["card"]
            continue
        item = items.get(did)
        if item is None:
            continue
        item["updated_at"] = ts
        if op == "link":
            if rec.get("task"):
                item["task"] = str(rec["task"])
            if rec.get("session_id"):
                item["session_id"] = str(rec["session_id"])
        elif op == "step":
            order += 1  # several notes may share one second: keep the order they were written in
            entry = {"ts": ts, "seq": order, "text": rec.get("text", "")}
            if rec.get("kind") == "thinking":
                item["thinking"].append(entry)
            else:
                item["steps"].append(entry)
        elif op == "state" and rec.get("state") in STATES:
            if rec["state"] != item["state"]:
                order += 1
                item["steps"].append({"ts": ts, "seq": order, "text": f"state: {rec['state']}"})
            item["state"] = rec["state"]
            if rec.get("summary"):
                item["summary"] = rec["summary"]
    for item in items.values():
        item["steps"] = item["steps"][-MAX_STEPS:]
        item["thinking"] = item["thinking"][-THINKING_TAIL:]
    return items


def merge_dispatch_events(items: dict[str, dict], events: list[dict]) -> None:
    """Delegations that started a dispatch get their run's events as steps and thinking."""
    by_task = {it["task"]: it for it in items.values() if it.get("task")}
    if not by_task:
        return
    run_owner: dict[str, dict] = {}
    for ev in events:
        rid = str(ev.get("run_id", ""))
        etype = ev.get("type")
        ts = ev.get("ts", "")
        if etype == "run_started":
            item = by_task.get(str(ev.get("task", "")))
            if item is not None and ts >= item["created_at"][:19]:
                run_owner[rid] = item
                item["run_id"] = rid
                if item["state"] == "queued":
                    item["state"] = "running"
                item["steps"].append({"ts": ts, "text": f"run started ({ev.get('mode', '?')}, "
                                                        f"{ev.get('model_id', '?')})"})
            continue
        item = run_owner.get(rid)
        if item is None:
            continue
        item["updated_at"] = max(item["updated_at"], ts)
        if etype == "attempt_started":
            item["steps"].append({"ts": ts, "text": f"attempt {ev.get('attempt', '?')} started"})
        elif etype == "oracle_result":
            verdict = "passed" if str(ev.get("exit")) == "0" else f"failed (exit {ev.get('exit')})"
            item["steps"].append({"ts": ts, "text": f"oracle {verdict}"})
        elif etype in ("thinking", "tool_call"):
            text = ev.get("detail") or ev.get("text") or ev.get("tool") or ""
            if text:
                item["thinking"].append({"ts": ts, "text": _clip(text, 600)})
        elif etype == "run_finished":
            ok = ev.get("status") in ("pass", "success")  # dispatch-escalate.sh says success
            # a run paused on a question to the owner is waiting for an answer, not lost
            paused = ev.get("status") == "owner_question"
            item["state"] = "done" if ok else ("queued" if paused else "failed")
            item["steps"].append({"ts": ts, "text": "waiting for the owner's answer" if paused
                                  else f"run finished: {ev.get('status', '?')}"})
    for item in by_task.values():
        item["thinking"] = item["thinking"][-THINKING_TAIL:]
        item["steps"] = item["steps"][-MAX_STEPS:]


def _mtime_iso(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        return ""


def _to_utc(stamp) -> str:
    """'2026-12-21T13:47:47-0300' (the queue's local time) -> '2026-12-21T16:47:47Z'; also epoch seconds."""
    if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and 1e9 < stamp < 1e11:
        return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not isinstance(stamp, str) or not stamp:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(stamp.replace("Z", "+0000"), fmt).astimezone(
                timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
    return stamp


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


# english-ok-begin: the queue writes these directory, file and key names in Portuguese
TASKS = "tarefas"
ANSWERS = "respostas"
ERROR_SUFFIX = ".erro.txt"
HEADER_MODEL = "modelo:"
HEADER_FOLDER = "pasta:"
HEADER_EXECUTOR = "executor:"
HEADER_TIME = "tempo:"
HEADER_ALLOW = "libera:"
PREAMBLE_STARTS = ("responda em", "responda ")  # the queue's fixed preamble line, not a title
ST_RUNNING, ST_QUEUE, ST_NAME, ST_START = "rodando", "fila", "nome", "inicio"
QUOTA_LEFT, QUOTA_MAX_NOW, QUOTA_PAUSE, QUOTA_RESET_5H, QUOTA_REASON = (
    "restante_pct", "maximo_agora", "pausa_ate", "renova_5h", "motivo")
QUOTA_WEEKLY, QUOTA_5H, QUOTA_RESET_WEEKLY, QUOTA_TOKENS_7D, QUOTA_UPDATED, QUOTA_SOURCE = (
    "semanal_pct", "cinco_horas_pct", "renova_semanal", "tokens_7_dias", "atualizado_em", "fonte")
# english-ok-end
DEFAULT_MACHINE = os.environ.get("ORACFIT_AGY_DEFAULT_MACHINE", "omarchy")


def agy_queues(base_dir: Path) -> list[tuple[str, Path, Path]]:
    """(machine, tasks dir, answers dir) for every queue in a checkout of the Antigravity queue.
    No suffix is the default machine; `<tasks>-<machine>` pairs with `<answers>-<machine>`."""
    base_dir = Path(base_dir)
    out: list[tuple[str, Path, Path]] = []
    if (base_dir / TASKS).is_dir():
        out.append((DEFAULT_MACHINE, base_dir / TASKS, base_dir / ANSWERS))
    for tasks in sorted(base_dir.glob(TASKS + "-*")):
        machine = tasks.name[len(TASKS) + 1:]
        if tasks.is_dir() and re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", machine):
            out.append((machine, tasks, base_dir / f"{ANSWERS}-{machine}"))
    return out


def read_agy_quota(answers_dir: Path) -> dict | None:
    """The queue's own quota file (what is left before spending stops), or None."""
    doc = _read_json(Path(answers_dir) / "_cota.json")
    if not doc:
        return None
    return {
        "left_pct": doc.get(QUOTA_LEFT),
        "weekly_pct": doc.get(QUOTA_WEEKLY),
        "five_hour_pct": doc.get(QUOTA_5H),
        "max_parallel_now": doc.get(QUOTA_MAX_NOW),
        "paused_until": _to_utc(doc.get(QUOTA_PAUSE)),
        "reason": doc.get(QUOTA_REASON),
        "resets_5h": _to_utc(doc.get(QUOTA_RESET_5H)),
        "resets_weekly": _to_utc(doc.get(QUOTA_RESET_WEEKLY)),
        "tokens_7d": doc.get(QUOTA_TOKENS_7D),
        "updated_at": _to_utc(doc.get(QUOTA_UPDATED)),
        "source": doc.get(QUOTA_SOURCE),
    }


def _task_name_title(name: str) -> str:
    """'141-cauda-longa-noel' -> '141 · cauda longa noel' (the queue file name says what the task is)."""
    num, _, rest = name.partition("-")
    words = (rest or name).replace("-", " ").replace("_", " ").strip()
    return f"{num} · {words}" if rest and num[:1].isdigit() else words


def read_agy_queue(queue_dir: Path, machine: str | None = None,
                   tasks_dir: Path | None = None, answers_dir: Path | None = None,
                   include_body: bool = False) -> list[dict]:
    """One Antigravity queue as to-do items. Reads only; the queue itself is never touched."""
    machine = machine or DEFAULT_MACHINE
    tasks_dir = Path(tasks_dir) if tasks_dir else Path(queue_dir) / TASKS
    answers_dir = Path(answers_dir) if answers_dir else Path(queue_dir) / ANSWERS
    items: list[dict] = []
    if not tasks_dir.is_dir():
        return items
    silence = _read_json(answers_dir / "_silence.json").get("tasks")
    silence = silence if isinstance(silence, dict) else {}
    status = _read_json(answers_dir / "_status.json")
    running = {}
    active = status.get(ST_RUNNING)
    for entry in active if isinstance(active, list) else []:
        if isinstance(entry, dict) and entry.get(ST_NAME):
            running[str(entry[ST_NAME])] = _to_utc(entry.get(ST_START))
    for spec in sorted(tasks_dir.glob("*.md")):
        name = spec.stem
        if name.startswith("_"):
            continue
        try:
            lines = spec.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        model, folder, executor, body = "", "", "", []
        header = True
        for line in lines:
            if header and line.startswith(HEADER_MODEL):
                model = line.split(":", 1)[1].strip() or model
                continue
            if header and line.startswith(HEADER_FOLDER):
                folder = line.split(":", 1)[1].strip()
                continue
            if header and line.startswith(HEADER_EXECUTOR):
                executor = line.split(":", 1)[1].strip().lower()
                continue
            if header and line.startswith((HEADER_TIME, HEADER_ALLOW)):
                continue
            header = False
            body.append(line)
        executor = executor or AGY_DEFAULT_EXECUTOR
        model = model or QUEUE_EXECUTOR_MODELS.get(executor, AGY_DEFAULT_MODEL)
        first = next((ln.strip().lstrip("#").strip() for ln in body if ln.strip()), name)
        if first.lower().startswith(PREAMBLE_STARTS):
            first = _task_name_title(name)
        answer_json = answers_dir / f"{name}.json"
        answer_md = answers_dir / f"{name}.md"
        error_txt = answers_dir / f"{name}{ERROR_SUFFIX}"
        created = _mtime_iso(spec)
        steps = [{"ts": created, "text": f"queued on {machine}" +
                  (f" (folder {folder})" if folder else "")}]
        state, summary, updated = "queued", "", created
        usage: dict = {}
        duration_s: float | None = None
        full_response = ""
        if error_txt.is_file():
            state, updated = "failed", _mtime_iso(error_txt)
            err_body = error_txt.read_text(encoding="utf-8", errors="replace")
            summary = _clip(err_body, 600)
            full_response = _clip(err_body, MAX_BODY)
            steps.append({"ts": updated, "text": "failed (error file written by the queue)"})
        elif answer_json.is_file():
            state, updated = "done", _mtime_iso(answer_json)
            doc = _read_json(answer_json)
            updated = _to_utc(doc.get("ponte_fim")) or updated
            usage = doc.get("usage") or {}
            dur = doc.get("duration_seconds")
            if isinstance(dur, (int, float)):
                duration_s = round(float(dur), 1)
            steps.append({"ts": updated, "text": "answered" +
                          (f" in {duration_s}s" if duration_s is not None else "")})
            text = doc.get("response")
            if not text and answer_md.is_file():
                text = answer_md.read_text(encoding="utf-8", errors="replace")
            summary = _clip(text or "", 600)
            full_response = _clip(text or "", MAX_BODY)
        elif name in running:
            state = "running"
            updated = running[name] or created
            steps.append({"ts": updated, "text": f"started on {machine}"})
        item = {
            "id": f"agy:{machine}:{name}", "title": _clip(first, 200),
            "agent": f"{executor}@{machine}", "machine": machine,
            "executor": executor, "model": model, "source": "agy-ponte", "task": name, "state": state,
            "summary": summary, "created_at": created, "updated_at": updated,
            "steps": steps, "thinking": [], "run_id": "", "usage": usage,
            "folder": folder, "duration_seconds": duration_s,
        }
        item["provider"] = PROVIDER_LABELS.get(model.split("/", 1)[0]) or EXECUTOR_PROVIDERS.get(executor, "")
        sample = silence.get(name)
        if state == "running" and isinstance(sample, dict):
            # one sample per minute from bin/silence-watch.py, run by the queue
            item["silence"] = {k: sample.get(k) for k in
                               ("state", "silent_seconds", "waiting_on", "limit", "retries")}
        live = live_path(answers_dir, name)
        item["live"] = live.is_file()
        item["card_ref"] = lib_sessions.card_ref("\n".join(body[:60]))
        if state == "running" and item["live"]:
            item["live_tail"] = live_tail(live)
        if include_body:
            item["request"] = _clip("\n".join(body).strip(), MAX_BODY)
            item["response"] = full_response
        items.append(item)
    return items


# Live events the queue runner writes while a task runs: <answers dir>/<name>.live.jsonl, one JSON
# object per line. Field names are read leniently (English or the queue's Portuguese) so the panel
# keeps working while the runner's format settles.
# english-ok-begin: the queue's own field and type names
LIVE_TS_KEYS = ("t", "ts", "hora", "time", "timestamp")
LIVE_KIND_KEYS = ("tipo", "type", "kind")
LIVE_TEXT_KEYS = ("conteudo", "conte\u00fado", "content", "texto", "text", "detail", "message")
LIVE_KINDS = {
    "pensamento": "thinking", "thinking": "thinking", "thought": "thinking", "reasoning": "thinking",
    "ferramenta": "tool", "tool": "tool", "tool_call": "tool", "tool_use": "tool",
    "comando": "command", "command": "command", "bash": "command", "shell": "command",
    "arquivo": "file", "file": "file", "edit": "file", "write": "file",
    "texto": "text", "text": "text", "resposta": "text", "response": "text", "message": "text",
    "erro": "error", "error": "error",
    "inicio": "start", "start": "start", "fim": "end", "end": "end",
    "plano": "plan", "plan": "plan", "resultado": "result", "result": "result",
    "saida": "text", "outro": "text",
}
# english-ok-end
LIVE_MAX_BYTES = 256 * 1024
LIVE_MAX_EVENTS = 500


def live_path(answers_dir: Path, name: str) -> Path:
    return Path(answers_dir) / f"{name}.live.jsonl"


def parse_live_line(line: str) -> dict | None:
    try:
        doc = json.loads(line)
    except ValueError:
        return {"ts": "", "kind": "text", "text": _clip(line.strip(), 2000)}  # plain output line
    if not isinstance(doc, dict):
        return {"ts": "", "kind": "text", "text": _clip(str(doc), 2000)}
    ts = next((doc[k] for k in LIVE_TS_KEYS if doc.get(k)), "")
    kind_raw = str(next((doc[k] for k in LIVE_KIND_KEYS if doc.get(k)), "text")).lower()
    text = next((doc[k] for k in LIVE_TEXT_KEYS if doc.get(k) not in (None, "")), "")
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    return {"ts": _to_utc(ts) if isinstance(ts, str) else "", "kind": LIVE_KINDS.get(kind_raw, "text"),
            "text": _clip(text, 2000)}


def read_live(path: Path, offset: int = 0) -> dict:
    """Events after byte `offset` (only whole lines). Returns events, the next offset, presence.
    A first read (offset 0) of a big file starts at its last LIVE_MAX_BYTES."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return {"present": False, "events": [], "offset": 0}
    if offset < 0 or offset > size:
        offset = 0  # the file was replaced or truncated: start over
    start = offset if offset else max(0, size - LIVE_MAX_BYTES)
    with path.open("rb") as f:
        f.seek(start)
        chunk = f.read(LIVE_MAX_BYTES)
    if start > 0 and offset == 0:
        cut = chunk.find(b"\n")  # the first line is partial when starting mid-file
        if cut < 0:
            return {"present": True, "events": [], "offset": start}
        start += cut + 1
        chunk = chunk[cut + 1:]
    end = chunk.rfind(b"\n")
    whole = chunk[: end + 1] if end >= 0 else b""
    events = [ev for ev in (parse_live_line(raw) for raw in whole.decode("utf-8", "replace").splitlines()
                            if raw.strip()) if ev]
    return {"present": True, "events": events[-LIVE_MAX_EVENTS:], "offset": start + len(whole)}


def live_tail(path: Path, n: int = 3) -> list[dict]:
    """The last few live events of a task, for the running cards on the home page."""
    path = Path(path)
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - 16384))
            data = f.read()
    except OSError:
        return []
    lines = data.decode("utf-8", "replace").splitlines()[1 if size > 16384 else 0:]
    out = [ev for ev in (parse_live_line(ln) for ln in lines if ln.strip())
           if ev and ev["kind"] not in ("result", "start")]  # tool output is noise on a card
    return out[-n:]


_ORDER = {"running": 0, "queued": 1, "failed": 2, "done": 3}


def build(logs_dir: Path, agy_queue: Path | None = None, include_body: bool = False) -> dict:
    """The whole list, newest first inside each state, plus the declared sources."""
    logs_dir = Path(logs_dir)
    store = store_path(logs_dir)
    events = logs_dir / "events.jsonl"
    items = fold_store(_read_jsonl(store))
    merge_dispatch_events(items, _read_jsonl(events))
    merged = list(items.values())
    if include_body:
        for it in merged:
            it.setdefault("request", it.get("title", ""))
            it.setdefault("response", it.get("summary", ""))
    sources = [
        {"name": "store", "path": str(store), "present": store.is_file()},
        {"name": "dispatch", "path": str(events), "present": events.is_file()},
    ]
    queues = agy_queues(Path(agy_queue)) if agy_queue is not None else []
    for machine, tasks_dir, answers_dir in queues:
        sources.append({"name": f"agy-ponte ({machine})", "path": str(tasks_dir),
                        "present": True, "machine": machine,
                        "quota": read_agy_quota(answers_dir)})
        merged.extend(read_agy_queue(Path(agy_queue), machine, tasks_dir, answers_dir,
                                     include_body=include_body))
    if agy_queue is not None and not queues:
        sources.append({"name": "agy-ponte", "path": str(agy_queue), "present": False})
    elif agy_queue is None:
        sources.append({"name": "agy-ponte", "path": None, "present": False,
                        "hint": "start the panel with --agy-queue DIR (or ORACFIT_AGY_QUEUE)"})
    merged.sort(key=lambda it: it.get("updated_at") or "", reverse=True)
    merged.sort(key=lambda it: _ORDER.get(it.get("state"), 9))
    counts = {s: sum(1 for it in merged if it.get("state") == s) for s in STATES}
    return {"ok": True, "items": merged, "counts": counts, "sources": sources}


def get(logs_dir: Path, did: str, agy_queue: Path | None = None) -> dict | None:
    for item in build(logs_dir, agy_queue, include_body=True)["items"]:
        if item["id"] == did:
            return item
    return None
