#!/usr/bin/env python3
"""lib_transcripts.py — agents that keep one JSON-lines transcript per session, the Claude Code format.

The same CLI also runs other models (a plan of another provider behind its API), often from a queue that
gives each task its own configuration folder. Nothing else records those sessions, so work that is going
on for hours looks like an idle plan. This reads the transcripts, read-only.

ORACFIT_TRANSCRIPTS lists where they are, as globs separated by spaces (off when empty):

    ORACFIT_TRANSCRIPTS="~/.claude/projects ~/Work/*/.cc/projects"

Each folder found holds <project>/<session>.jsonl. Items and timelines have the shape of lib_sessions.
"""
from __future__ import annotations

import glob
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

import lib_sessions as ls

HEAD_BYTES = 200_000
TAIL_BYTES = 600_000
TIMELINE_BYTES = 4_000_000
WRAPPER = re.compile(r"^\s*<(?:command-|local-command|system-reminder|task-notification)")
NAMES = {"glm": "glm", "kimi": "kimi", "deepseek": "deepseek"}


def files(cutoff: float) -> dict[str, tuple[Path, float]]:
    """session id -> (newest transcript, its mtime). A session continued elsewhere keeps the newest file."""
    out: dict[str, tuple[Path, float]] = {}
    for pattern in (os.environ.get("ORACFIT_TRANSCRIPTS") or "").split():
        for root in glob.glob(os.path.expanduser(pattern)):
            for path in Path(root).glob("*/*.jsonl"):
                if not ls.SESSION_RE.match(path.stem):
                    continue
                try:
                    at = path.stat().st_mtime
                except OSError:
                    continue
                if at >= cutoff and at > out.get(path.stem, (path, 0.0))[1]:
                    out[path.stem] = (path, at)
    return out


def _rows(path: Path, limit: int, end: bool) -> list[dict]:
    """The records in the first or last `limit` bytes; a line cut at the border is dropped."""
    size = path.stat().st_size
    with path.open("rb") as f:
        if end and size > limit:
            f.seek(size - limit)
            f.readline()
            raw = f.read()
        else:
            raw = f.read(limit)
            if size > limit:
                raw = raw[: raw.rfind(b"\n") + 1]
    out = []
    for line in raw.decode("utf-8", "replace").splitlines():
        rec = ls._doc(line)
        if rec.get("type") in ("user", "assistant") and not rec.get("isSidechain") and isinstance(rec.get("message"), dict):
            out.append(rec)
    return out


def _seconds(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _iso(stamp) -> str:
    t = _seconds(stamp)
    return ls._iso(t * 1000) if t is not None else ""


def _blocks(rec: dict) -> list[dict]:
    content = rec["message"].get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _output(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, list):
        return "\n".join(str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return str(content or "")


def events_of(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(events, plan). The output of a call comes in a later record and is joined to it by id."""
    events: list[dict] = []
    plan: list[dict] = []
    open_calls: dict[str, tuple[dict, float | None]] = {}
    for rec in rows:
        ts, user = _iso(rec.get("timestamp")), rec["type"] == "user"
        for b in _blocks(rec):
            kind = b.get("type")
            if kind == "tool_result":
                call, begun = open_calls.pop(str(b.get("tool_use_id")), (None, None))
                if call is not None:
                    call["status"] = "error" if b.get("is_error") else "completed"
                    over = _seconds(rec.get("timestamp"))
                    if begun and over:
                        call["seconds"] = round(over - begun, 1)
                    out = _output(b)
                    if out:
                        call["detail"] = ls.tail(out)
            elif kind == "tool_use":
                given = b.get("input") if isinstance(b.get("input"), dict) else {}
                tool = str(b.get("name") or "tool")
                if tool == "TodoWrite" and isinstance(given.get("todos"), list):  # english-ok: the tool's own field
                    plan = [{"text": ls.clip(t.get("content"), 300), "status": {"completed": "done", "in_progress": "doing"}.get(t.get("status"), "todo")}
                            for t in given["todos"] if isinstance(t, dict)]  # english-ok: same
                call = {"ts": ts, "kind": "call", "tool": tool, "status": "running", "text": ls.clip(ls._call_text(tool, {"input": given}), 1500)}
                open_calls[str(b.get("id"))] = (call, _seconds(rec.get("timestamp")))
                events.append(call)
            elif kind == "thinking":
                text = ls.clip(b.get("thinking"))
                if text:
                    events.append({"ts": ts, "kind": "thinking", "text": text})
            elif kind == "text":
                text = str(b.get("text") or "")
                if not text.strip() or rec.get("isMeta") or (user and WRAPPER.match(text)):
                    continue
                failed = bool(rec.get("isApiErrorMessage"))
                events.append({"ts": ts, "kind": "error" if failed else "request" if user else "text", "text": ls.clip(text)})
    return events, plan


def _state(rows: list[dict], at: float, now: float) -> tuple[str, bool]:
    last = rows[-1] if rows else {}
    message = last.get("message") or {}
    if last.get("isApiErrorMessage"):
        return "failed", False
    if last.get("type") == "assistant" and message.get("stop_reason") in ("end_turn", "stop_sequence"):
        return "done", False
    pending = last.get("type") == "assistant" and any(b.get("type") == "tool_use" for b in _blocks(last))
    return ("failed", True) if now - at > (ls.TOOL_LIMIT_S if pending else ls.QUIET_LIMIT_S) else ("running", False)


def _request(path: Path) -> tuple[str, dict]:
    rows = _rows(path, HEAD_BYTES, end=False)
    for rec in rows:
        if rec["type"] == "user" and not rec.get("isMeta"):
            for b in _blocks(rec):
                text = str(b.get("text") or "")
                if b.get("type") == "text" and text.strip() and not WRAPPER.match(text):
                    return text, rec
    return "", rows[0] if rows else {}


def title_of(prompt: str) -> str:
    """The first sentence of the work. A queue may put its rules first and the work after a line TASK."""
    lines = prompt.splitlines()
    marks = [i for i, line in enumerate(lines) if line.strip().strip("#: ").upper() == "TASK"]
    lines = lines[marks[-1] + 1:] if marks and any(x.strip() for x in lines[marks[-1] + 1:]) else lines
    first = next((x.strip().lstrip("#").strip() for x in lines if x.strip()), "")
    short = re.split(r"(?<=[.!?:])\s", first, maxsplit=1)[0]
    return ls.clip(short if len(short) > 15 else first, 160)


def item(sid: str, path: Path, at: float, now: float) -> dict | None:
    rows = _rows(path, TAIL_BYTES, end=True)
    if not rows:
        return None
    prompt, first = _request(path)
    events, plan = events_of(rows)
    seen = ls.summarize(events, plan)
    model = next((str(r["message"].get("model")) for r in reversed(rows) if r["type"] == "assistant" and r["message"].get("model") not in (None, "", "<synthetic>")), "")
    machine, (state, stale) = ls.machine_name(), _state(rows, at, now)
    said, begun = seen["last_text"], _iso(first.get("timestamp")) or ls._iso(at * 1000)
    error = next((e["text"] for e in reversed(events) if e["kind"] == "error"), "") if state == "failed" and not stale else ""
    return {"id": f"oc:{machine}:{sid}", "session_id": sid, "title": title_of(prompt) or sid, "agent": f"claude-code@{machine}",
            "executor": next((v for k, v in NAMES.items() if model.lower().startswith(k)), "claude-code"), "machine": machine, "source": "opencode",
            "model": model, "provider": "", "task": "", "queue_task": "", "card_ref": ls.card_ref(prompt), "state": state, "stale": stale,
            "summary": ls.clip(error, 300) or (ls.clip(said["text"], 600) if said and state == "done" else ""),
            "created_at": begun, "started_at": begun, "updated_at": ls._iso(at * 1000), "steps": [], "thinking": [], "run_id": "",
            "folder": str(first.get("cwd") or rows[-1].get("cwd") or ""), "last_thought": seen["last_thought"], "last_call": seen["last_call"],
            "last_text": said, "usage": {}}


def items(hours: float, cap: int, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    newest = sorted(files(now - hours * 3600).items(), key=lambda kv: kv[1][1], reverse=True)[:cap]
    out = []
    for sid, (path, at) in newest:
        try:
            one = item(sid, path, at, now)
        except (OSError, ValueError, TypeError, AttributeError):  # one odd transcript must not hide the others
            continue
        if one:
            out.append(one)
    return out


def timeline(sid: str, cap: int) -> dict | None:
    found = files(0).get(sid)
    if not found:
        return None
    path = found[0]
    try:
        events, plan = events_of(_rows(path, TIMELINE_BYTES, end=True))
        prompt = _request(path)[0]
        cut = path.stat().st_size > TIMELINE_BYTES or len(events) > cap
    except OSError:
        return None
    events = events[-cap:]
    now = ls.summarize(events, plan)
    return {"events": events, "now": now, "truncated": cut, "request": ls.clip(prompt, 16000), "response": now["last_text"]["text"] if now["last_text"] else ""}
