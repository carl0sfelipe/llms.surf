#!/usr/bin/env python3
"""lib_sessions.py — what an agent CLI is doing, read from the sessions it keeps on disk.

The queue's own log only has what the CLI printed, and an agent started outside the queue (a loose
service, a terminal) has no log at all. The CLI's session store has everything: the reasoning, each
tool call with its input and output, the plan and the answer. This module reads it, read-only, and
gives the panel one item per session plus its timeline.

Sources:
  opencode  ~/.local/share/opencode/opencode.db (ORACFIT_OPENCODE_DB), SQLite; tables session,
            message, part and todo. Verified with opencode 1.19.6.
  files     one JSON-lines transcript per session, where ORACFIT_TRANSCRIPTS says (lib_transcripts.py)
  remote    <logs-dir>/remote-sessions/<machine>/<session>.json — the same data sent by
            bin/session-report.py from another machine (POST /api/agent/session).

Item ids: `oc:<machine>:<session id>`. A session started by the queue carries the queue task name in
its prompt (the runner's temporary folder), so the panel can join the two instead of listing both.

Timeline event: {"ts", "kind", "text"} with kind request | thinking | call | text | error, plus
"tool", "status" and "detail" (the tail of the output) on calls.
"""
from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

ITEM_RE = re.compile(r"^oc:([a-z0-9][a-z0-9_-]{0,31}):([A-Za-z0-9_-]{4,64})$")
MACHINE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
QUEUE_TMP_RE = re.compile(r"/\.tmp-ponte/([A-Za-z0-9][A-Za-z0-9._-]{0,100})")  # english-ok: the queue runner's temporary folder
CARD_RE = re.compile(r"^\s*(?:cart(?:ao|\u00e3o)|card)\s*:\s*([a-z0-9][a-z0-9_-]{0,40})\s*[/#]\s*([A-Za-z0-9][A-Za-z0-9._-]{0,60})\s*$",
                     re.I | re.M)  # english-ok: the owner writes this line in Portuguese

LIST_HOURS = float(os.environ.get("ORACFIT_SESSIONS_HOURS", "72"))
LIST_CAP = 60
EVENT_CAP = 300
TEXT_CAP = 4000
DETAIL_CAP = 1200
# No sign of life for this long means the session died without closing; a tool call may be a long build.
QUIET_LIMIT_S = int(os.environ.get("ORACFIT_SESSION_QUIET_S", "1200"))
TOOL_LIMIT_S = int(os.environ.get("ORACFIT_SESSION_TOOL_QUIET_S", "5400"))
REMOTE_BODY_MAX = 2 * 1024 * 1024
REMOTE_KEEP_DAYS = 14

SECRET_RES = [
    re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{30,}|\bAKIA[A-Z0-9]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._~+/-]{16,}=*"),
    re.compile(r"(?i)((?:api[_-]?key|token|password|passwd|secret)[\"']?\s*[=:]\s*[\"']?)([^\s\"'&]{8,})"),
]


def redact(text) -> str:
    """Tool output can print a key; the panel never shows it."""
    out = str(text or "")
    for rx in SECRET_RES[:-1]:
        out = rx.sub("[key]", out)
    return SECRET_RES[-1].sub(r"\1[key]", out)


def clip(text, limit: int = TEXT_CAP) -> str:
    text = redact(text).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def tail(text, limit: int = DETAIL_CAP) -> str:
    text = redact(text).strip()
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


def machine_name() -> str:
    name = (os.environ.get("ORACFIT_MACHINE") or socket.gethostname() or "local").split(".")[0].lower()
    name = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-_")[:32]
    return name or "local"


def db_path() -> Path:
    return Path(os.environ.get("ORACFIT_OPENCODE_DB") or os.environ.get("ORACFIT_USAGE_DB")
                or Path.home() / ".local/share/opencode/opencode.db").expanduser()


def _iso(ms) -> str:
    try:
        return datetime.fromtimestamp(float(ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _doc(raw) -> dict:
    try:
        doc = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def card_ref(text) -> dict | None:
    """The line `Card: <board>/<card>` in a task or a prompt says which card the work belongs to."""
    m = CARD_RE.search(str(text or ""))
    return {"board": m.group(1).lower(), "id": m.group(2)} if m else None


def _connect() -> sqlite3.Connection | None:
    path = db_path()
    if not path.is_file():
        return None
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return con


# ── one part of a message -> one event ───────────────────────────────────────

def _call_text(tool: str, state: dict) -> str:
    given = state.get("input") if isinstance(state.get("input"), dict) else {}
    for key in ("command", "filePath", "file_path", "path", "pattern", "url", "query", "description", "prompt"):
        if given.get(key):
            return str(given[key])
    return str(state.get("title") or "") or (json.dumps(given, ensure_ascii=False) if given else tool)


def part_event(role: str, created_ms, data: dict) -> dict | None:
    kind = data.get("type")
    times = data.get("time") if isinstance(data.get("time"), dict) else {}
    ts = _iso(times.get("start") or created_ms)
    if kind == "reasoning":
        text = clip(data.get("text"))
        return {"ts": ts, "kind": "thinking", "text": text} if text else None
    if kind == "text":
        text = clip(data.get("text"))
        if not text or data.get("synthetic"):
            return None
        return {"ts": ts, "kind": "request" if role == "user" else "text", "text": text}
    if kind == "tool":
        state = data.get("state") if isinstance(data.get("state"), dict) else {}
        when = state.get("time") if isinstance(state.get("time"), dict) else {}
        tool = str(data.get("tool") or "tool")
        ev = {"ts": _iso(when.get("start") or created_ms), "kind": "call", "tool": tool,
              "status": str(state.get("status") or ""), "text": clip(_call_text(tool, state), 1500)}
        if when.get("start") and when.get("end"):
            ev["seconds"] = round((float(when["end"]) - float(when["start"])) / 1000, 1)
        out = state.get("error") or state.get("output")
        if out:
            ev["detail"] = tail(out)
        return ev
    if kind in ("retry", "error"):
        err = data.get("error")
        return {"ts": ts, "kind": "error", "text": clip(err if isinstance(err, str) else json.dumps(err, ensure_ascii=False), 600)}
    return None


def summarize(events: list[dict], plan: list[dict] | None = None) -> dict:
    """What the owner opens a dispatch for: the last thought, the last call, what is already done."""
    thought = next((e for e in reversed(events) if e["kind"] == "thinking"), None)
    said = next((e for e in reversed(events) if e["kind"] == "text"), None)
    call = next((e for e in reversed(events) if e["kind"] == "call"), None)
    files: list[str] = []
    finished = failed = 0
    for ev in events:
        if ev["kind"] != "call":
            continue
        if ev.get("status") in ("completed", "", None):
            finished += 1
        elif ev.get("status") == "error":
            failed += 1
        if str(ev.get("tool")).lower() in ("write", "edit", "patch", "multiedit", "apply_patch") and ev.get("status") != "error":
            name = ev["text"].splitlines()[0][:300] if ev["text"] else ""
            if name and name not in files:
                files.append(name)
    return {"last_thought": thought, "last_text": said, "last_call": call, "files": files[-40:],
            "calls_done": finished, "calls_failed": failed, "plan": plan or []}


# ── opencode ─────────────────────────────────────────────────────────────────

def _session_state(last_msg: dict, last_part: dict, updated_ms: float, now_ms: float) -> tuple[str, bool, str]:
    """(state, stale, error). A session that went quiet without finishing is failed + stale."""
    error = last_msg.get("error")
    if error:
        detail = error.get("data", {}).get("message") if isinstance(error, dict) and isinstance(error.get("data"), dict) else None
        return "failed", False, clip(detail or (error.get("name") if isinstance(error, dict) else error), 300)
    times = last_msg.get("time") if isinstance(last_msg.get("time"), dict) else {}
    if last_msg.get("role") == "assistant" and times.get("completed") and last_msg.get("finish") not in (None, "tool-calls", "unknown"):
        return "done", False, ""
    state = last_part.get("state") if isinstance(last_part.get("state"), dict) else {}
    limit = TOOL_LIMIT_S if last_part.get("type") == "tool" and state.get("status") == "running" else QUIET_LIMIT_S
    if (now_ms - updated_ms) / 1000 > limit:
        return "failed", True, ""
    return "running", False, ""


def _item(con: sqlite3.Connection, row: sqlite3.Row, machine: str, now_ms: float) -> dict:
    sid = row["id"]
    first = con.execute("SELECT p.data FROM part p JOIN message m ON m.id = p.message_id WHERE p.session_id = ? "
                        "AND json_extract(m.data,'$.role') = 'user' AND json_extract(p.data,'$.type') = 'text' "
                        "ORDER BY p.time_created, p.id LIMIT 1", (sid,)).fetchone()
    prompt = str(_doc(first["data"]).get("text") or "") if first else ""
    msg = con.execute("SELECT data FROM message WHERE session_id = ? ORDER BY time_created DESC, id DESC LIMIT 1", (sid,)).fetchone()
    parts = con.execute("SELECT p.time_created, p.time_updated, p.data, json_extract(m.data,'$.role') AS role FROM part p "
                        "JOIN message m ON m.id = p.message_id WHERE p.session_id = ? ORDER BY p.time_created DESC, p.id DESC LIMIT 40",
                        (sid,)).fetchall()
    updated = max([float(row["time_updated"] or 0)] + [float(p["time_updated"] or 0) for p in parts[:1]])
    state, stale, error = _session_state(_doc(msg["data"]) if msg else {}, _doc(parts[0]["data"]) if parts else {}, updated, now_ms)
    events = [e for e in (part_event(p["role"], p["time_created"], _doc(p["data"])) for p in reversed(parts)) if e]
    now = summarize(events)
    model = _doc(row["model"])
    queue = QUEUE_TMP_RE.search(prompt)
    title = str(row["title"] or "").strip()
    if not title or title.lower().startswith("new session"):
        title = next((ln.strip().lstrip("#").strip() for ln in prompt.strip().strip('"').splitlines() if ln.strip()), sid)
    said = now["last_text"]
    return {
        "id": f"oc:{machine}:{sid}", "session_id": sid, "title": clip(title, 200), "agent": f"opencode@{machine}",
        "executor": "opencode", "machine": machine, "source": "opencode",
        "model": "/".join(x for x in (str(model.get("providerID") or ""), str(model.get("id") or "")) if x),
        "provider": str(model.get("providerID") or ""), "task": "", "queue_task": queue.group(1).rstrip(".") if queue else "",
        "card_ref": card_ref(prompt), "state": state, "stale": stale,
        "summary": error or (clip(said["text"], 600) if said and state == "done" else ""),
        "created_at": _iso(row["time_created"]), "started_at": _iso(row["time_created"]), "updated_at": _iso(updated),
        "steps": [], "thinking": [], "run_id": "", "folder": str(row["directory"] or ""),
        "last_thought": now["last_thought"], "last_call": now["last_call"], "last_text": said,
        "usage": {"input": row["tokens_input"], "output": row["tokens_output"], "reasoning": row["tokens_reasoning"],
                  "cost": row["cost"]},
    }


_COLUMNS = "id, parent_id, title, directory, model, cost, tokens_input, tokens_output, tokens_reasoning, time_created, time_updated"


def local_sessions(hours: float | None = None, cap: int = LIST_CAP, now: float | None = None) -> dict:
    """Every session of this machine, newest first: the database's and the transcripts'."""
    import lib_transcripts  # here, because it uses this module
    out = _database_sessions(hours, cap, now)
    more = lib_transcripts.items(LIST_HOURS if hours is None else hours, cap, now)
    if more:
        out["items"] = sorted(out["items"] + more, key=lambda it: it["updated_at"], reverse=True)[:cap]
    return out


def _database_sessions(hours: float | None = None, cap: int = LIST_CAP, now: float | None = None) -> dict:
    """{"present", "path", "error", "items"} for the opencode sessions of this machine, newest first.
    Sub-agent sessions (parent_id) are left out: their parent shows them as one call."""
    path = db_path()
    out = {"present": path.is_file(), "path": str(path), "error": "", "items": []}
    if not out["present"]:
        return out
    now_ms = (now if now is not None else time.time()) * 1000
    cutoff = now_ms - (LIST_HOURS if hours is None else hours) * 3600 * 1000
    machine = machine_name()
    try:
        con = _connect()
        try:
            rows = con.execute(f"SELECT {_COLUMNS} FROM session WHERE parent_id IS NULL AND time_updated > ? "
                               "ORDER BY time_updated DESC LIMIT ?", (cutoff, cap)).fetchall()
            out["items"] = [_item(con, r, machine, now_ms) for r in rows]
        finally:
            con.close()
    except sqlite3.Error as exc:  # an old or locked database is declared on the page, never fatal
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def local_timeline(session_id: str, cap: int = EVENT_CAP) -> dict | None:
    import lib_transcripts
    found = _database_timeline(session_id, cap)
    return found if found is not None or not SESSION_RE.match(session_id or "") else lib_transcripts.timeline(session_id, cap)


def _database_timeline(session_id: str, cap: int = EVENT_CAP) -> dict | None:
    """{"events", "now", "request", "response"} of one local session, or None when it is not there."""
    if not SESSION_RE.match(session_id or ""):
        return None
    try:
        con = _connect()
        if con is None:
            return None
        try:
            if con.execute("SELECT 1 FROM session WHERE id = ?", (session_id,)).fetchone() is None:
                return None
            total = con.execute("SELECT COUNT(*) FROM part WHERE session_id = ?", (session_id,)).fetchone()[0]
            rows = con.execute("SELECT p.time_created, p.data, json_extract(m.data,'$.role') AS role FROM part p "
                               "JOIN message m ON m.id = p.message_id WHERE p.session_id = ? "
                               "ORDER BY p.time_created DESC, p.id DESC LIMIT ?", (session_id, cap)).fetchall()
            first = con.execute("SELECT p.data FROM part p JOIN message m ON m.id = p.message_id WHERE p.session_id = ? "
                                "AND json_extract(m.data,'$.role') = 'user' AND json_extract(p.data,'$.type') = 'text' "
                                "ORDER BY p.time_created, p.id LIMIT 1", (session_id,)).fetchone()
            try:
                todo = con.execute("SELECT content, status FROM todo WHERE session_id = ? ORDER BY position", (session_id,)).fetchall()
            except sqlite3.Error:
                todo = []
        finally:
            con.close()
    except sqlite3.Error:
        return None
    events = [e for e in (part_event(r["role"], r["time_created"], _doc(r["data"])) for r in reversed(rows)) if e]
    plan = [{"text": clip(t["content"], 300), "status": {"completed": "done", "in_progress": "doing"}.get(t["status"], str(t["status"] or "todo"))}
            for t in todo]
    now = summarize(events, plan)
    said = now["last_text"]
    return {"events": events, "now": now, "truncated": total > cap,
            "request": clip(_doc(first["data"]).get("text"), 16000) if first else "",
            "response": said["text"] if said else ""}


# ── sessions sent by other machines ──────────────────────────────────────────

def remote_dir(logs_dir: Path) -> Path:
    return Path(logs_dir) / "remote-sessions"


def save_remote(logs_dir: Path, body: dict, now: float | None = None) -> dict:
    """Store one report. Only known fields are kept; ids and the machine name are checked, because
    they become a file name."""
    machine = str(body.get("machine") or "")
    if not MACHINE_RE.match(machine):
        raise ValueError("invalid machine name")
    if machine == machine_name():
        raise ValueError("this machine is read directly; report only from another one")
    folder = remote_dir(logs_dir) / machine
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(now if now is not None else time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    item = body.get("item")
    if item is None:  # a heartbeat: the machine is alive and has nothing new
        _write(folder / "_alive.json", {"at": stamp})
        return {"ok": True, "alive": machine}
    if not isinstance(item, dict) or not SESSION_RE.match(str(item.get("session_id") or "")):
        raise ValueError("invalid session")
    sid = str(item["session_id"])
    if item.get("state") not in ("running", "done", "failed"):
        raise ValueError("invalid state")
    keep = {k: item.get(k) for k in ("title", "agent", "executor", "model", "provider", "queue_task", "card_ref", "state", "stale",
                                     "summary", "created_at", "started_at", "updated_at", "folder", "last_thought", "last_call",
                                     "last_text", "usage")}
    ref = keep.get("card_ref")
    if not (isinstance(ref, dict) and card_ref(f"card: {ref.get('board')}/{ref.get('id')}")):
        keep["card_ref"] = None
    keep.update({"id": f"oc:{machine}:{sid}", "session_id": sid, "machine": machine, "source": "opencode", "task": "",
                 "steps": [], "thinking": [], "run_id": "", "title": clip(keep.get("title"), 200)})
    events = [e for e in body.get("events") or [] if isinstance(e, dict) and e.get("kind") in ("request", "thinking", "call", "text", "error")]
    clean = [{k: (clip(e[k]) if isinstance(e[k], str) else e[k]) for k in ("ts", "kind", "text", "tool", "status", "detail", "seconds") if k in e}
             for e in events[-EVENT_CAP:]]
    plan = [{"text": clip(p.get("text"), 300), "status": str(p.get("status") or "")[:20]} for p in body.get("plan") or [] if isinstance(p, dict)][:60]
    _write(folder / f"{sid}.json", {"received_at": stamp, "item": keep, "events": clean, "plan": plan,
                                    "request": clip(body.get("request"), 16000), "truncated": bool(body.get("truncated"))})
    _write(folder / "_alive.json", {"at": stamp})
    _prune(folder)
    return {"ok": True, "id": keep["id"]}


def _write(path: Path, doc: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _prune(folder: Path) -> None:
    limit = time.time() - REMOTE_KEEP_DAYS * 86400
    for path in folder.glob("*.json"):
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            pass


def _load(path: Path) -> dict:
    try:
        return _doc(path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def _age(stamp, now: float) -> float:
    try:
        return now - datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")


def remote_sessions(logs_dir: Path, now: float | None = None) -> list[dict]:
    """One entry per reporting machine: {"machine", "at", "silent", "items"}."""
    now = now if now is not None else time.time()
    out = []
    base = remote_dir(logs_dir)
    if not base.is_dir():
        return out
    for folder in sorted(p for p in base.iterdir() if p.is_dir() and MACHINE_RE.match(p.name)):
        at = str(_load(folder / "_alive.json").get("at") or "")
        silent = _age(at, now) > QUIET_LIMIT_S
        items = []
        for path in folder.glob("*.json"):
            item = _load(path).get("item")
            if path.name.startswith("_") or not isinstance(item, dict):
                continue
            if _age(item.get("updated_at"), now) > LIST_HOURS * 3600:
                continue
            if item.get("state") == "running" and silent:
                item = {**item, "state": "failed", "stale": True}
            items.append(item)
        items.sort(key=lambda i: str(i.get("updated_at") or ""), reverse=True)
        out.append({"machine": folder.name, "at": at, "silent": silent, "items": items[:LIST_CAP]})
    return out


def timeline(logs_dir: Path, item_id: str) -> dict | None:
    """The timeline behind `oc:<machine>:<session>`, local database first, then what was reported."""
    m = ITEM_RE.match(item_id or "")
    if not m:
        return None
    machine, sid = m.group(1), m.group(2)
    if machine == machine_name():
        found = local_timeline(sid)
        if found is not None:
            return found
    doc = _load(remote_dir(logs_dir) / machine / f"{sid}.json")
    if not doc:
        return None
    events = doc.get("events") or []
    now = summarize(events, doc.get("plan") or [])
    said = now["last_text"]
    return {"events": events, "now": now, "truncated": bool(doc.get("truncated")), "request": str(doc.get("request") or ""),
            "response": said["text"] if said else "", "received_at": doc.get("received_at")}
