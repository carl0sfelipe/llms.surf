#!/usr/bin/env python3
"""lib_archive.py — "let it go": what the owner no longer wants to be asked about, on every page.

One append-only file, <logs-dir>/archive.jsonl, read by every list that waits for the owner. Nothing
is deleted: an archived thing leaves the lists and the counters, and one tap brings it back.

  {"op":"archive","keys":["dispatch:agy:…"],"titles":{key:title},"ts":…}      {"op":"restore","keys":[…]}

Keys: dispatch:<id>, media:<path>, vote:<round>, action:<id>, card:<board>/<id>, front:<plan id>. A front
takes its queue tasks and their media with it.

Archiving covers what existed then. A dispatch that moves again later is news and shows up; what is
running is never hidden.

`open_things` is the list behind the "waiting for you" page: everything that waits, from every
source, each with the way to go on and the keys that let it go. `season` marks what belongs to a date
that already passed, so it can go in one tap; the owner always confirms, this module never archives.
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

KINDS = ("dispatch", "media", "vote", "action", "card", "front")
KEY_RE = re.compile(r"^(?:dispatch|media|vote|action|card|front):[^\x00-\x1f]{1,600}$")
MAX_KEYS = 2000
OWNER_UTC_OFFSET = timedelta(hours=-3)
# english-ok-begin: words the owner's tasks and files use
SEASONS = [
    {"id": "christmas", "label": "Natal", "month": 12, "day": 25, "lasts_days": 150,
     "words": ("natal", "natalino", "natalina", "noel", "christmas", "santa", "xmas")},
    {"id": "black-friday", "label": "Black Friday", "month": 11, "day": 30, "lasts_days": 150, "words": ("black friday", "blackfriday")},
]
# english-ok-end
_lock = threading.Lock()


def path_of(logs_dir: Path) -> Path:
    return Path(logs_dir) / "archive.jsonl"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _records(logs_dir: Path) -> list[dict]:
    out = []
    try:
        with path_of(logs_dir).open(encoding="utf-8") as f:
            for line in f:
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if isinstance(doc, dict) and isinstance(doc.get("keys"), list):
                    out.append(doc)
    except OSError:
        pass
    return out


class Archive:
    def __init__(self, logs_dir: Path) -> None:
        self.entries: dict[str, dict] = {}
        for rec in _records(logs_dir):
            for key in rec["keys"]:
                if rec.get("op") == "archive":
                    self.entries[str(key)] = {"ts": str(rec.get("ts") or ""), "title": str((rec.get("titles") or {}).get(key) or ""),
                                              "discarded": key in (rec.get("discarded") or [])}
                elif rec.get("op") == "restore":
                    self.entries.pop(str(key), None)

    def has(self, key: str, moved_at: str = "") -> bool:
        """Archived, and nothing happened to it since."""
        entry = self.entries.get(key)
        return entry is not None and (not moved_at or str(moved_at)[:19] <= entry["ts"][:19])

    def dispatch(self, item: dict, fronts: list[str] | tuple = ()) -> bool:
        if item.get("state") == "running":
            return False
        at = str(item.get("updated_at") or "")
        return self.has(f"dispatch:{item.get('id')}", at) or any(self.has(f"front:{f}", at) for f in fronts)


def write(logs_dir: Path, op: str, keys: list, titles: dict | None = None, discarded: list | None = None) -> dict:
    if op not in ("archive", "restore"):
        raise ValueError("op must be archive or restore")
    if not isinstance(keys, list) or not keys or len(keys) > MAX_KEYS:
        raise ValueError(f"send between 1 and {MAX_KEYS} keys")
    if not all(isinstance(k, str) and KEY_RE.match(k) for k in keys):
        raise ValueError("invalid key")
    rec = {"v": 1, "ts": now_iso(), "op": op, "keys": list(dict.fromkeys(keys))}
    if op == "archive":
        rec["titles"] = {k: str(v)[:200] for k, v in (titles or {}).items() if k in rec["keys"]}
        if discarded:
            rec["discarded"] = discarded
    path = path_of(logs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"ok": True, "op": op, "keys": rec["keys"]}


# ── dates that passed ────────────────────────────────────────────────────────

def _plain(text) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()).split())


def passed_seasons(today: date | None = None) -> list[dict]:
    today = today or (datetime.now(timezone.utc) + OWNER_UTC_OFFSET).date()
    out = []
    for season in SEASONS:
        last = date(today.year, season["month"], season["day"])
        if last >= today:
            last = date(today.year - 1, season["month"], season["day"])
        if 0 < (today - last).days <= season["lasts_days"]:
            out.append({**season, "passed_on": last.isoformat()})
    return out


def season_of(texts: list, seasons: list[dict]) -> str:
    joined = f" {' | '.join(_plain(t) for t in texts)} "
    for season in seasons:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", joined) for word in season["words"]):
            return season["id"]
    return ""


# ── everything that waits for the owner ──────────────────────────────────────

def open_things(dispatches: list[dict], replies: list[dict], media: list[dict], rounds: list[dict], plans: list[dict], actions: list[dict],
                boards: list[dict], archive: Archive, today: date | None = None, projects: dict | None = None) -> dict:
    """{"things", "seasons"}. Each thing: key(s), kind, title, sub, ts, href, `go` (what going on means)."""
    seasons = passed_seasons(today)
    front_of = {str(link.get("name")): p for p in plans for o in p.get("objectives") or [] for t in o.get("tasks") or [] for link in t.get("links") or []}
    things: list[dict] = []

    def add(kind: str, keys: list[str], title: str, texts: list, front: dict | None = None, **kw) -> None:
        season = season_of([title, *texts, *([front.get("title"), front.get("goal")] if front else [])], seasons)
        things.append({"kind": kind, "keys": keys, "title": title, "season": season, "front": (front or {}).get("title", ""), "project": "", **kw})

    for plan in plans:
        if plan.get("total", 0) > plan.get("done", 0) and not plan.get("archived"):
            left = plan["total"] - plan["done"]
            add("front", [f"front:{plan['id']}"], plan["title"], [plan.get("goal")], None, count=left, ts="", due=plan.get("due", ""),
                href="fronts.html#" + quote("front-" + str(plan["id"]), safe=""), go="open")
    asked = {r["id"]: r for r in replies}
    for it in dispatches:
        if it.get("archived"):
            continue
        front = front_of.get(str(it.get("task") or ""))
        base = {"ts": it.get("updated_at") or "", "href": "task.html?id=" + quote(it["id"], safe=""), "id": it["id"], "source": it.get("source"), "project": it.get("project", "")}
        if it["id"] in asked:
            add("reply", [f"dispatch:{it['id']}"], it["title"], [it.get("task")], front, text=asked[it["id"]].get("text", ""), go="answer", **base)
        elif it.get("state") == "failed":
            add("failed", [f"dispatch:{it['id']}"], it["title"], [it.get("task")], front, stale=bool(it.get("stale")),
                go="retry" if it.get("source") == "agy-ponte" else "open", **base)
        elif it.get("state") in ("queued", "ready"):
            add(it["state"], [f"dispatch:{it['id']}"], it["title"], [it.get("task")], front, go="start" if it["state"] == "ready" else "open", **base)
    for reply in replies:  # a paused run of the old runner has no queue item behind it
        if reply.get("source") == "oracfit" and not any(f"dispatch:run:{reply['id']}" in t["keys"] for t in things):
            add("reply", [f"dispatch:run:{reply['id']}"], reply["title"], [], None, text=reply.get("text", ""), ts=reply.get("ts", ""), href=reply["href"], go="answer")
    project_of = {str(it.get("task")): it.get("project", "") for it in dispatches if it.get("task")}
    groups: dict[str, list[dict]] = {}
    for m in media:
        if m.get("state") == "pending":
            groups.setdefault(str((m.get("tasks") or [{}])[0].get("name") or m["name"]), []).append(m)
    for name, files in groups.items():
        add("media", [f"media:{m['path']}" for m in files], files[0]["name"] if len(files) == 1 else name, [name, *(m["name"] for m in files)],
            front_of.get(name), project=project_of.get(name, ""), count=len(files), ts=max(str(m.get("updated_at") or "") for m in files), href="media.html?filter=pending", go="review")
    for r in rounds:
        if not r.get("voted") and not archive.has(f"vote:{r['id']}"):
            add("vote", [f"vote:{r['id']}"], r.get("question") or r["id"], [r["id"], *(o.get("label") for o in r.get("options") or [])], None, ts="",
                href="vote.html", go="vote")
    for act in actions:
        if not archive.has(f"action:{act['id']}"):
            add("action", [f"action:{act['id']}"], act.get("title") or act["id"], [act.get("plain")], None, ts=act.get("ts", ""), text=act.get("plain", ""),
                href="passos.html", go="did", id=act["id"])  # english-ok: the page's file name
    for board in boards:
        for card in board["cards"]:
            add("card", [f"card:{board['id']}/{card['id']}"], f"{card['num']} {card['title']}".strip(), [], None, ts=card.get("updated_at", ""),
                project=next((pid for pid, p in (projects or {}).items() if board["id"] in p["boards"]), ""),
                href=f"board.html?id={quote(board['id'])}&card={quote(card['id'])}", go="decide")
    rank = {"reply": 0, "card": 1, "action": 2, "vote": 3, "failed": 4, "media": 5, "ready": 6, "queued": 7, "front": 8}
    things.sort(key=lambda t: str(t.get("ts") or ""), reverse=True)
    things.sort(key=lambda t: rank.get(t["kind"], 9))
    out_seasons = []
    for season in seasons:
        mine = [t for t in things if t["season"] == season["id"]]
        if mine:
            out_seasons.append({"id": season["id"], "label": season["label"], "passed_on": season["passed_on"], "count": len(mine),
                                "keys": sum(len(t["keys"]) for t in mine)})
    return {"things": things, "seasons": out_seasons}
