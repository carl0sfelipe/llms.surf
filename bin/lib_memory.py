#!/usr/bin/env python3
"""lib_memory.py — the sessions and projects an AI Memory server knows, for the panel.

AI Memory (github.com/akitaonrails/ai-memory) records what every agent of every machine does, through
hooks. This module only reads it, over its read-only API (/api/v1), and gives the panel two things:

  sessions   one item per recent session, in the shape of lib_dispatches, id `mem:<session id>`: who,
             where, the first request, the last tool call, whether it still moves
  projects   the names the server has, so the owner can say which belong to which project

Settings, all outside the repository:
  ORACFIT_MEMORY_URL         e.g. http://127.0.0.1:49374; unset = this module is off
  ORACFIT_MEMORY_TOKEN_FILE  file with the bearer token; read at each sweep, never logged
  ORACFIT_HOME_MACHINES      which machine a home folder is on: "ana:laptop bia:server"

The server lists sessions per project and may have hundreds of projects, so a thread sweeps: all of
them every FULL_S, the ones that moved lately every BUSY_S. Pages only read the last sweep and never
wait for the network. Session text can hold private things: it goes only to the panel's owner,
redacted (lib_sessions.redact), and is never written to disk.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

import lib_sessions as ls

ID_RE = re.compile(r"^mem:([A-Za-z0-9-]{8,64})$")
FULL_S, BUSY_S = 600, 15
LIST_HOURS = ls.LIST_HOURS
BUSY_HOURS = 24
QUIET_S = 20 * 60
SESSIONS_PER_PROJECT = 30
LIST_CAP = 150
BODY_MAX = 8 * 1024 * 1024
WORKERS = 6
KINDS = "user-prompt,pre-tool-use,post-tool-use,notification,stop,session-end"
AGENT_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "antigravity-cli": "Antigravity", "gemini-cli": "Gemini"}
_lock = threading.Lock()
_state: dict = {"thread": None, "full_at": 0.0, "at": 0.0, "error": "", "projects": [], "sessions": {}, "busy": set(), "titles": {}, "last": {}}


class ServerError(RuntimeError):
    pass


def base_url() -> str:
    """The server's address, or "" when the module is off. Plain http only on this machine: the
    token would cross the network in the clear otherwise."""
    url = (os.environ.get("ORACFIT_MEMORY_URL") or "").rstrip("/")
    parts = urlparse(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    return url if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1") else ""


def _token() -> str:
    path = os.environ.get("ORACFIT_MEMORY_TOKEN_FILE") or ""
    try:
        return Path(path).expanduser().read_text(encoding="utf-8").strip() if path else ""
    except OSError as exc:
        raise ServerError(f"cannot read the token file: {exc.strerror}") from None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # a redirect must not carry the token to another host
        return None


def get(path: str, timeout: float = 15, **query):
    token = _token()
    url = f"{base_url()}/api/v1{path}" + (f"?{urlencode(query)}" if query else "")
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "llms-surf-panel", **({"Authorization": f"Bearer {token}"} if token else {})})
    # no proxy: the server is on this machine or on the owner's private network
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as res:
            return json.loads(res.read(BODY_MAX))
    except urllib.error.HTTPError as exc:
        raise ServerError({401: "the server refused the token", 403: "the server refused this address"}.get(exc.code, f"the server answered {exc.code}")) from None
    except (OSError, ValueError) as exc:
        raise ServerError(f"no answer from the server ({type(exc).__name__})") from None


def _scope(workspace: str, project: str) -> str:
    return f"/workspaces/{quote(workspace, safe='')}/projects/{quote(project, safe='')}"


def _ts(stamp) -> float:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def machine_of(cwd: str) -> str:
    homes = dict(p.split(":", 1) for p in (os.environ.get("ORACFIT_HOME_MACHINES") or "").split() if ":" in p)
    m = re.match(r"^/(?:home|Users)/([^/]+)", str(cwd or ""))
    return homes.get(m.group(1), "") if m else ""


# ── observations as events ───────────────────────────────────────────────────

def event(obs: dict) -> dict | None:
    kind, body = str(obs.get("kind") or ""), str(obs.get("body") or "").strip()
    title = str(obs.get("title") or "").strip()
    ts = _iso(_ts(obs.get("created_at")))
    if kind == "user-prompt":
        return {"ts": ts, "kind": "request", "text": ls.clip(body or title)} if body or title else None
    if kind in ("pre-tool-use", "post-tool-use"):
        # title `tool <family>` or `tool <family>: <name>`; body: `key: value` lines, then `---` and the output
        m = re.match(r"^tool ([\w-]+)(?:: (.+))?$", title)
        head, _, output = body.partition("\n---\n")
        fields = dict(re.findall(r"^([a-z_]+): (.*)$", head, flags=re.M))
        tool = (m.group(2) or fields.get("mcp_tool") or m.group(1)) if m else title or "tool"
        ev = {"ts": ts, "kind": "call", "tool": tool[:60], "status": "running" if kind == "pre-tool-use" else "completed",
              "text": ls.clip(fields.get("skill") or fields.get("subagent_type") or fields.get("mcp_server") or "", 300)}
        if fields.get("outcome") in ("error", "failure", "failed"):
            ev["status"] = "error"
        if output.strip():
            ev["detail"] = ls.tail(output)
        return ev
    if kind == "stop":
        return {"ts": ts, "kind": "text", "text": ls.clip(body)} if body else None
    if kind == "session-end":
        return {"ts": ts, "kind": "end", "text": "session ended"}
    if kind == "notification" and body:
        return {"ts": ts, "kind": "step", "text": ls.clip(body, 600)}
    return None


def events_of(observations: list[dict]) -> list[dict]:
    """In time order; a call that finished replaces its start, so nothing is counted twice."""
    out: list[dict] = []
    for ev in filter(None, map(event, observations)):
        if ev["kind"] == "call" and ev["status"] != "running":
            i = next((i for i in range(len(out) - 1, -1, -1) if out[i]["kind"] == "call" and out[i]["status"] == "running" and out[i]["tool"] == ev["tool"]), None)
            if i is not None:
                out[i] = {**ev, "ts": out[i]["ts"]}
                continue
        out.append(ev)
    return out


def observations(ses: dict, limit: int, order: str = "desc", kinds: str = KINDS) -> list[dict]:
    doc = get(f"{_scope(ses['workspace'], ses['project'])}/sessions/{ses['session_id']}/observations", limit=limit, order=order, kinds=kinds, body_max_chars=4000)
    rows = [o for o in doc.get("observations") or [] if isinstance(o, dict)]
    return rows if order == "asc" else rows[::-1]


# ── the sweep ────────────────────────────────────────────────────────────────

def _sessions(project: dict) -> list[dict]:
    doc = get(f"{_scope(project['workspace'], project['name'])}/sessions", limit=SESSIONS_PER_PROJECT, include_open="true")
    out = []
    for s in doc.get("sessions") or []:
        sid = str(s.get("session_id") or "")
        if ID_RE.match(f"mem:{sid}") and s.get("observation_count"):
            out.append({"session_id": sid, "workspace": project["workspace"], "project": project["name"], "cwd": str(s.get("cwd") or ""), "agent": str(s.get("agent_kind") or ""),
                        "started_at": s.get("started_at") or "", "ended_at": s.get("ended_at") or "", "count": int(s["observation_count"])})
    return out


def _first_line(text: str) -> str:
    """The request in one line: hooks put context blocks in front of what the person wrote."""
    text = re.sub(r"<([a-z][\w-]*)[^>]*>.*?</\1>", " ", text, flags=re.S)
    return next((ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip()), "")


def _look(ses: dict) -> None:
    """The title (once per session) and what it did last (only when its count moved)."""
    sid = ses["session_id"]
    if not _state["titles"].get(sid):
        first = observations(ses, 1, "asc", "user-prompt")
        _state["titles"][sid] = ls.clip(_first_line(str(first[0].get("body") or first[0].get("title") or "")), 200) if first else ""
    known = _state["last"].get(sid)
    if known is None or known["count"] != ses["count"]:
        rows = observations(ses, 30)
        events = events_of(rows)
        _state["last"][sid] = {"count": ses["count"], "at": _ts(rows[-1].get("created_at")) if rows else _ts(ses["started_at"]),
                               "now": ls.summarize(events)}


def sweep(now: float | None = None) -> None:
    now = time.time() if now is None else now
    full = now - _state["full_at"] >= FULL_S
    if full:
        rows = get("/projects")
        _state["projects"] = [{"workspace": str(p.get("workspace_name") or ""), "name": str(p.get("project_name") or ""), "pages": p.get("page_count") or 0,
                               "updated_at": p.get("last_updated") or ""} for p in rows if isinstance(p, dict) and p.get("project_name")]
    wanted = [p for p in _state["projects"] if full or (p["workspace"], p["name"]) in _state["busy"]]
    since = now - LIST_HOURS * 3600
    found: dict[str, dict] = {} if full else {k: s for k, s in _state["sessions"].items() if (s["workspace"], s["project"]) not in _state["busy"]}

    def quiet(call, arg):
        try:
            return call(arg)
        except ServerError as exc:  # one project that fails must not hide the others
            return exc

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(lambda p: quiet(_sessions, p), wanted))
        if wanted and all(isinstance(a, ServerError) for a in answers):
            raise answers[0]
        recent = []
        for ses in (s for a in answers if isinstance(a, list) for s in a):
            known = _state["last"].get(ses["session_id"])
            end = max(_ts(ses["ended_at"]), _ts(ses["started_at"]), known["at"] if known else 0.0)
            # an open session that started long ago may still move: look at it once to know
            if end >= since or (not ses["ended_at"] and known is None):
                recent.append(ses)
        list(pool.map(lambda s: quiet(_look, s), recent))
    for ses in recent:
        last = _state["last"].get(ses["session_id"])
        if last is None or last["at"] < since:
            continue
        have = found.get(ses["session_id"])  # a session that changed folder is in two projects: keep where it did more
        if have is None or have["count"] <= ses["count"]:
            found[ses["session_id"]] = {**ses, "at": last["at"], "now": last["now"], "title": _state["titles"].get(ses["session_id"], "")}
    with _lock:
        _state["sessions"] = found
        _state["busy"] = {(s["workspace"], s["project"]) for s in found.values() if s["at"] >= now - BUSY_HOURS * 3600}
        _state.update({"at": now, "error": "", **({"full_at": now} if full else {})})


def _loop() -> None:
    while base_url():
        try:
            sweep()
        except ServerError as exc:
            _state["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 — a surprise in the answer must not end the thread
            _state["error"] = f"{type(exc).__name__}"
            print(f"memory sweep failed: {type(exc).__name__}", flush=True)
        time.sleep(BUSY_S)
    _state["thread"] = None


def start() -> None:
    with _lock:
        if base_url() and _state["thread"] is None:
            _state["thread"] = threading.Thread(target=_loop, name="memory-sweep", daemon=True)
            _state["thread"].start()


# ── what the panel reads ─────────────────────────────────────────────────────

def item(ses: dict, now: float) -> dict:
    alive = not ses["ended_at"] and now - ses["at"] <= QUIET_S
    machine = machine_of(ses["cwd"])
    said = ses["now"]["last_text"]
    return {"id": f"mem:{ses['session_id']}", "session_id": ses["session_id"], "title": ses["title"] or ses["project"], "agent": ses["agent"],
            "executor": AGENT_NAMES.get(ses["agent"], ses["agent"]), "machine": machine, "model": "", "provider": "", "source": "memory", "task": "",
            "state": "running" if alive else "done", "stale": False, "summary": ls.clip(said["text"], 600) if said and not alive else "",
            "created_at": _iso(_ts(ses["started_at"])), "started_at": _iso(_ts(ses["started_at"])), "updated_at": _iso(ses["at"]), "last_sign_at": _iso(ses["at"]),
            "steps": [], "thinking": [], "run_id": "", "card_ref": None, "folder": ses["cwd"], "memory_project": ses["project"],
            "last_thought": None, "last_call": ses["now"]["last_call"], "last_text": said}


def read(now: float | None = None) -> dict:
    """{"on", "at", "error", "items"}, from the last sweep."""
    now = time.time() if now is None else now
    if not base_url():
        return {"on": False, "at": "", "error": "", "items": []}
    start()
    with _lock:
        rows = sorted(_state["sessions"].values(), key=lambda s: s["at"], reverse=True)[:LIST_CAP]
        at, error = _state["at"], _state["error"]
    return {"on": True, "at": _iso(at) if at else "", "error": error, "items": [item(s, now) for s in rows]}


def projects() -> list[dict]:
    return list(_state["projects"]) if base_url() else []


def timeline(item_id: str) -> dict | None:
    m = ID_RE.match(item_id or "")
    ses = _state["sessions"].get(m.group(1)) if m and base_url() else None
    if ses is None:
        return None
    try:
        rows = observations(ses, 200)
    except ServerError:
        return None
    events = events_of(rows)
    request = next((e["text"] for e in events if e["kind"] == "request"), ses["title"])
    said = next((e["text"] for e in reversed(events) if e["kind"] == "text"), "")
    return {"events": events, "now": ls.summarize(events), "request": request, "response": said, "truncated": ses["count"] > len(rows)}
