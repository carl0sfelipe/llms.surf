#!/usr/bin/env python3
"""lib_fronts.py — the owner's plans as fronts, and what waits for the owner.

A front is one plan of objetivos.yml (lib_objectives). Queue tasks reach a front through the plan tasks
that name them in `delegacoes`; a media file reaches it through the number at the start of its name
(lib_media). Queue tasks that no plan names go to one separate card (NO_FRONT_ID).

Per front: what runs now (with the last live event), what came out last (answers and media, newest
first), and how many items wait for the owner.

"Waiting for the owner" counts two things, each from a declared source:
  media   files with no decision for their sha256 (lib_media)
  reply   tasks that stopped on a question for the owner: a queue answer whose last line is a question,
          or an oracfit run paused with status owner_question (events.jsonl)

Read-only.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import lib_archive
import lib_board
import lib_delegations as dl
import lib_media
import lib_objectives as lo
import lib_votes

NO_FRONT_ID = "__nofront__"
LATEST_CAP = 8
REPLY_CAP = 20
EXCERPT = 240
QUESTION_MAX = 600
RUN_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
QUESTION_KEY = "pergunta:"  # english-ok: key the dispatch runtime writes in the question file


def _iso(stamp) -> str:
    """Any ISO stamp the sources write -> '…Z', so rows from different sources sort together."""
    text = str(stamp or "")
    if not text:
        return ""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(
            timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return text


MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def _clip(text, limit: int = EXCERPT) -> str:
    """A readable excerpt: markdown links keep their text, emphasis marks go, whitespace collapses."""
    flat = " ".join(MD_LINK.sub(r"\1", str(text or "")).replace("`", "").replace("**", "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _started_at(item: dict) -> str:
    for step in item.get("steps") or []:
        if str(step.get("text", "")).startswith("started on"):
            return str(step.get("ts") or "")
    return ""


def _task_row(item: dict) -> dict:
    return {
        "id": item["id"], "name": str(item.get("task") or ""), "title": str(item.get("title") or ""),
        "machine": str(item.get("machine") or ""), "state": str(item.get("state") or ""),
        "updated_at": str(item.get("updated_at") or ""), "href": "task.html?id=" + quote(item["id"], safe=""),
    }


def _run_row(item: dict) -> dict:
    """A running task with its last live event (what the agent did a moment ago)."""
    tail = [e for e in (item.get("live_tail") or []) if isinstance(e, dict)]
    last = tail[-1] if tail else {}
    row = _task_row(item)
    row.update({
        "started_at": _started_at(item),
        "live": str(last.get("text") or ""), "live_kind": str(last.get("kind") or ""),
        "live_ts": str(last.get("ts") or ""),
    })
    return row


def _answer_row(item: dict) -> dict:
    row = _task_row(item)
    row.update({"type": "answer", "ts": _iso(item.get("updated_at")),
                "excerpt": _clip(item.get("response") or item.get("summary"))})
    return row


def _media_row(media: dict) -> dict:
    return {
        "type": "media", "id": media["path"], "name": media["name"], "kind": media["kind"],
        "state": media["state"], "size": media["size"], "ts": media["updated_at"],
        "href": "media.html?file=" + quote(media["path"], safe=""), "url": media["url"],
    }


def _question_text(logs_dir: Path, run_id: str) -> str:
    if not RUN_ID.match(run_id):
        return ""
    try:
        with (logs_dir / "inbox" / f"{run_id}.question.md").open(encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith(QUESTION_KEY):
                    return line[len(QUESTION_KEY):].strip()[:QUESTION_MAX]
    except OSError:
        pass
    return ""


def paused_runs(logs_dir: Path) -> list[dict]:
    """oracfit runs whose latest event is run_finished with status owner_question: the run asked the
    owner one question and stopped; it goes on with `oracfit resume <run_id> "<answer>"`."""
    latest: dict[str, dict] = {}
    for ev in lib_media.read_jsonl(Path(logs_dir) / "events.jsonl"):
        rid = str(ev.get("run_id") or "")
        etype = ev.get("type")
        if not rid:
            continue
        if etype == "run_started":
            latest[rid] = {"task": str(ev.get("task") or ""), "status": "started", "ts": _iso(ev.get("ts"))}
        elif etype == "run_finished" and rid in latest:
            latest[rid].update(status=str(ev.get("status") or ""), ts=_iso(ev.get("ts")))
    out: list[dict] = []
    for rid, rec in latest.items():
        if rec["status"] == "owner_question":
            out.append({
                "source": "oracfit", "id": rid, "name": rid, "title": rec["task"] or rid, "machine": "",
                "text": _question_text(Path(logs_dir), rid), "ts": rec["ts"], "href": "index.html",
            })
    return out


# The queue asks every agent to end with one of these lines, so the question is the line above, and a
# task that says it stopped is a question too.
CLOSING_LINE = re.compile(r"^TAREFA CONCLU[I\u00cd]DA\W*$", re.I)  # english-ok: line the queue asks for
STOPPED_LINE = re.compile(r"^TAREFA PARADA\s*:\s*(.+)$", re.I)  # english-ok: line the queue asks for


def question_of(text) -> str:
    """What the answer leaves for the owner: its last line when it asks, or why the task stopped."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    while lines and CLOSING_LINE.match(lines[-1].strip("*` ")):
        lines.pop()
    if not lines:
        return ""
    stopped = STOPPED_LINE.match(lines[-1].strip("*` "))
    if stopped:
        return stopped.group(1)
    return lines[-1] if lines[-1].endswith("?") else ""


def reply_rows(logs_dir: Path, items: list[dict], agy_queue: Path | None = None) -> list[dict]:
    """Tasks that stopped on a question for the owner, newest first, without the ones let go."""
    out: list[dict] = []
    gone, task_fronts = lib_archive.Archive(logs_dir), lo.task_fronts(agy_queue)
    for item in items:
        if item.get("source") != "agy-ponte" or item.get("state") != "done":
            continue
        question = question_of(item.get("response"))
        if question and not gone.dispatch(item, task_fronts.get(str(item.get("task")), [])):
            row = _task_row(item)
            row.update({"source": "agy-ponte", "text": question[:QUESTION_MAX], "ts": _iso(item.get("updated_at"))})
            out.append(row)
    out.extend(r for r in paused_runs(logs_dir) if not gone.has(f"dispatch:run:{r['id']}", r["ts"]))
    out.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    return out


def _card(front_id: str, title: str, members: list[dict], media_items: list[dict],
          replies: list[dict], extra: dict) -> dict:
    ids = {it["id"] for it in members}
    running = [_run_row(it) for it in members if it.get("state") == "running"]
    queued = [_task_row(it) for it in members if it.get("state") == "queued" and not it.get("archived")]
    failed = [_task_row(it) for it in members if it.get("state") == "failed" and not it.get("archived")]
    answered = [it for it in members if it.get("state") in ("done", "failed")]
    media = [m for m in media_items if ids & {t["id"] for t in m["tasks"]}]
    latest = [_answer_row(it) for it in answered] + [_media_row(m) for m in media]
    latest.sort(key=lambda r: (str(r["ts"]), str(r["name"])), reverse=True)
    my_replies = [r for r in replies if r.get("source") == "agy-ponte" and r.get("id") in ids]
    pending = sum(1 for m in media if m["state"] == "pending")
    quoted = quote(front_id, safe="")
    return {
        "id": front_id, "title": title, **extra,
        "tasks_total": len(members), "tasks_done": sum(1 for it in members if it.get("state") == "done"),
        "running": running, "queued": queued, "failed": failed,
        "latest": latest[:LATEST_CAP], "latest_total": len(latest), "media_total": len(media),
        "waiting": {
            "media": pending, "reply": len(my_replies), "total": pending + len(my_replies),
            "replies": my_replies, "media_href": "media.html?filter=pending&front=" + quoted,
        },
        "media_href": "media.html?front=" + quoted,
    }


def build(logs_dir: Path, agy_queue: Path | None) -> dict:
    """One card per plan, in the order of the file, then the card for tasks without a plan."""
    logs_dir = Path(logs_dir)
    delegations = dl.build(logs_dir, agy_queue, include_body=True)
    items = [it for it in delegations["items"] if it.get("source") == "agy-ponte"]
    objectives = lo.build(agy_queue, logs_dir)
    media_items = lib_media.build(logs_dir, agy_queue, items=delegations["items"])["items"]
    replies = reply_rows(logs_dir, delegations["items"], agy_queue)
    gone, task_fronts = lib_archive.Archive(logs_dir), lo.task_fronts(agy_queue)
    for it in items:
        it["archived"] = gone.dispatch(it, task_fronts.get(str(it.get("task")), []))
    fronts: list[dict] = []
    linked: set[str] = set()
    for index, plan in enumerate(objectives.get("plans") or []):
        names = lo.linked_names(plan)
        linked |= names
        members = [it for it in items if str(it.get("task")) in names]
        fronts.append(_card(
            str(plan.get("id") or f"plan-{index + 1}"), str(plan.get("title") or ""), members, media_items, replies,
            {
                "no_front": False, "archived": bool(plan.get("archived")), "goal": str(plan.get("goal") or ""), "due": str(plan.get("due") or ""),
                "note": str(plan.get("note") or ""),
                "progress": {"done": plan.get("done", 0), "total": plan.get("total", 0),
                             "pct": plan.get("progress_pct", 0)},
                "stalled": list(plan.get("stalled") or []),
            }))
    loose = [it for it in items if str(it.get("task")) not in linked]
    if loose:
        fronts.append(_card(NO_FRONT_ID, "", loose, media_items, replies, {
            "no_front": True, "goal": "", "due": "", "note": "", "progress": None, "stalled": [],
        }))
    return {
        "ok": True,
        "objectives": {"present": bool(objectives.get("present")), "path": objectives.get("path"),
                       "error": objectives.get("error"), "hint": objectives.get("hint")},
        "fronts": fronts,
        "no_front": bool(loose),
        "unlinked_tasks": len(loose),
        "waiting": waiting_from(logs_dir, delegations["items"], media_items, agy_queue),
        "sources": [s for s in delegations.get("sources") or [] if s.get("machine") or not s.get("present")],
    }


def _votes_waiting(agy_queue: Path | None, gone=None) -> dict:
    """The rounds of the votes folder that still wait for the owner's vote. A read error here must
    never break the page that shows the count: it reports votes_ok=false instead of lying."""
    try:
        return {"ok": True, "count": lib_votes.waiting_count(agy_queue, gone)}
    except Exception:  # noqa: BLE001 — an unreadable votes folder is reported, not fatal
        return {"ok": False, "count": 0}


def waiting_from(logs_dir: Path, items: list[dict], media_items: list[dict],
                 agy_queue: Path | None = None) -> dict:
    """What waits for the owner, everywhere: media without a decision + tasks that asked a question
    + vote rounds without a vote."""
    replies = reply_rows(logs_dir, items, agy_queue)
    pending = sum(1 for m in media_items if m["state"] == "pending")
    votes = _votes_waiting(agy_queue, lib_archive.Archive(logs_dir))
    cards = sum(len(lib_board.deciding(logs_dir, name)) for name in lib_board.names(logs_dir))
    return {
        "ok": True, "media": pending, "reply": len(replies), "votes": votes["count"],
        "votes_ok": votes["ok"], "cards": cards, "cards_href": "board.html?filter=wait",
        "total": pending + len(replies) + votes["count"] + cards,
        "media_href": "media.html?filter=pending", "votes_href": "vote.html",
        "replies": replies[:REPLY_CAP],
    }


def waiting(logs_dir: Path, agy_queue: Path | None) -> dict:
    items = dl.build(logs_dir, agy_queue, include_body=True)["items"]
    media_items = lib_media.build(logs_dir, agy_queue, items=items)["items"]
    return waiting_from(logs_dir, items, media_items, agy_queue)
