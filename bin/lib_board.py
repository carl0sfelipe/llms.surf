#!/usr/bin/env python3
"""lib_board.py — the owner's boards (Kanban), kept on this machine and tied to the dispatches.

A board is one append-only file, <logs-dir>/boards/<board>.jsonl, folded on read like the other
panel stores. Nothing about a board lives in the repository: cards arrive by import
(bin/board-import.py), from the page or through the connector.

  {"op":"meta","set":{"title","columns":[[key,label]…],"stages":…,"agents":{name:{"color","executor"}},"notes","about","dispatch"}}
  {"op":"card","id":"103","set":{…fields…},"by":"owner|claude|import"}
  {"op":"delete","id":"103"}
  {"op":"link","id":"103","dispatch":"agy:…"}      {"op":"unlink",…}

A card and the dispatch that carries it out point at each other. The link comes from any of: a `link`
record, the `card` given to the connector, or a line `Card: <board>/<card>` in the task or prompt.

Column of a card: `doing` only while a linked dispatch is alive. Otherwise, what the owner last chose or
how a newer dispatch ended: well puts the card in `review`, a failure puts it back in `queue` with an
alert. Nothing is written for that: it is computed on read, so an old mark can never pass for work.
"""
from __future__ import annotations

import fcntl
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import lib_archive
import lib_pace_alerts

BOARD_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
DISPATCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,180}$")
COLUMNS = [["decide", "Decidir"], ["queue", "Na fila"], ["doing", "Fazendo"], ["review", "Revisar"], ["live", "Pronto"]]  # english-ok: labels the owner reads
DEFAULT_AGENTS = {
    "DeepSeek V4.1 Flash": {"color": "#5b83ff", "executor": "go"},
    "Kimi K3.2": {"color": "#26c6a8"}, "GLM 5.4": {"color": "#a86bff", "executor": "glm"},
    "Codex": {"color": "#8fa3a6", "quota": "codex"}, "Claude": {"color": "#d97757"},
}
TEXT_FIELDS = {"num": 40, "short": 60, "title": 400, "detail": 20000, "note": 400, "doer": 80, "support": 120, "status": 40, "stage": 40,
               "suggestion": 400, "recommendation": 8000, "decision": 8000, "decided_at": 40,
               "play": 600, "blocks": 60, "result": 10, "report": 8000, "played_at": 40}
RESULTS = ("", "ok", "problem")
META_FIELDS = ("title", "columns", "stages", "agents", "notes", "about", "dispatch", "supports", "live_stage", "order", "play_label", "seen")
MAX_CARDS = 3000
ALL = "all"  # the general view, not a board: no board may take this name
BY = ("owner", "claude", "import")


class BoardError(ValueError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def boards_dir(logs_dir: Path) -> Path:
    return Path(logs_dir) / "boards"


def _path(logs_dir: Path, board: str) -> Path:
    if not BOARD_RE.match(board or "") or board == ALL:
        raise BoardError("invalid board id")
    return boards_dir(logs_dir) / f"{board}.jsonl"


def _records(path: Path) -> list[dict]:
    out = []
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if isinstance(doc, dict):
                    out.append(doc)
    except OSError:
        pass
    return out


def append(logs_dir: Path, board: str, records: list[dict]) -> None:
    path = _path(logs_dir, board)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = now_iso()
    data = "".join(json.dumps({"v": 1, "ts": stamp, **r}, ensure_ascii=False) + "\n" for r in records)
    with path.open("a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0, 2)
            if f.tell():
                f.seek(-1, 2)
                if f.read(1) != b"\n":  # a torn last line must not swallow the next record
                    f.write(b"\n")
            f.write(data.encode("utf-8"))
            f.flush()
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def fold(records: list[dict]) -> dict:
    meta: dict = {"title": "", "columns": COLUMNS, "stages": [], "agents": DEFAULT_AGENTS, "notes": {}, "about": "", "dispatch": {},
                  "supports": [], "live_stage": "", "order": 0}
    cards: dict[str, dict] = {}
    gone: dict[str, str] = {}
    for rec in records:
        op, cid, ts = rec.get("op"), str(rec.get("id") or ""), str(rec.get("ts") or "")
        if op == "meta" and isinstance(rec.get("set"), dict):
            meta.update({k: v for k, v in rec["set"].items() if k in META_FIELDS})
        elif op == "card" and cid and isinstance(rec.get("set"), dict):
            card = cards.setdefault(cid, {"id": cid, "num": "", "short": "", "title": "", "detail": "", "note": "", "doer": "", "support": "",
                                          "status": "queue", "stage": "", "order": 1e6, "depends": [], "suggestion": "", "recommendation": "",
                                          "decision": "", "decided_at": "", "play": "", "blocks": "", "result": "", "report": "", "played_at": "", "base": {},
                                          "dispatches": [], "created_at": ts, "status_at": ts, "touched": {}, "imported_at": ""})
            changes = rec["set"]
            at = str(rec.get("at") or ts)
            if "status" in changes:
                card["status_at"] = at
            card.update(changes)
            card["updated_at"], card["by"] = at, rec.get("by", "")
            gone.pop(cid, None)
            if rec.get("by") == "import":
                card["imported_at"] = max(card["imported_at"], at)
                card["touched"] = {k: t for k, t in card["touched"].items() if k not in changes}
            else:
                card["touched"].update({k: at for k in changes})
        elif op == "delete":
            if (cards.pop(cid, None) or {}).get("imported_at"):
                gone[cid] = ts
        elif op in ("link", "unlink") and cid in cards and rec.get("dispatch"):
            did, have = str(rec["dispatch"]), cards[cid]["dispatches"]
            if op == "link" and did not in have:
                have.append(did)
            elif op == "unlink":
                cards[cid]["dispatches"] = [d for d in have if d != did]
                cards[cid].setdefault("unlinked", []).append(did)
    return {"meta": meta, "cards": cards, "gone": gone}


def load(logs_dir: Path, board: str) -> dict | None:
    path = _path(logs_dir, board)
    return fold(_records(path)) if path.is_file() else None


def names(logs_dir: Path) -> list[str]:
    folder = boards_dir(logs_dir)
    return sorted(p.stem for p in folder.glob("*.jsonl") if BOARD_RE.match(p.stem) and p.stem != ALL) if folder.is_dir() else []


# ── writes ───────────────────────────────────────────────────────────────────

def clean_card(changes: dict, columns: list) -> dict:
    """Only known fields, each of its type and size; anything else is an error, not silently kept."""
    out: dict = {}
    for key, value in changes.items():
        if key in TEXT_FIELDS:
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise BoardError(f"{key} must be text")
            if len(value) > TEXT_FIELDS[key]:
                raise BoardError(f"{key} is longer than {TEXT_FIELDS[key]} characters")
            if (key == "play" and value and not re.match(r"https://[^\s/]+\.[^\s]+$", value)) or (key == "result" and value not in RESULTS):
                raise BoardError(f"invalid {key}")
            out[key] = value
        elif key == "order":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 1e12:
                raise BoardError("order must be a number")
            out[key] = value
        elif key == "depends":
            if not isinstance(value, list) or len(value) > 100 or not all(isinstance(v, str) and CARD_ID_RE.match(v) for v in value):
                raise BoardError("depends must be a list of card ids")
            out[key] = value
        elif key == "base":
            if not isinstance(value, dict):
                raise BoardError("base must be an object")
            out[key] = {k: v for k, v in value.items() if k in ("doer", "support", "status", "stage", "order")}
        else:
            raise BoardError(f"unknown field {str(key)[:40]!r}")
    if "status" in out and out["status"] not in {c[0] for c in columns}:
        raise BoardError(f"unknown column {out['status'][:40]!r}")
    if "title" in out and not out["title"].strip():
        raise BoardError("title is required")
    return out


def _known(logs_dir: Path, board: str) -> dict:
    data = load(logs_dir, board)
    if data is None:
        raise BoardError(f"no board {board!r}")
    return data


def apply(logs_dir: Path, board: str, op: str, card_id: str = "", changes: dict | None = None, dispatch: str = "", by: str = "owner") -> dict:
    """One write from the page or the connector. Returns the card as it is stored after it."""
    data = _known(logs_dir, board)
    by = by if by in BY else "owner"
    if op != "create" and card_id not in data["cards"]:
        raise BoardError(f"no card {card_id[:60]!r} on this board")
    if op in ("create", "update"):
        clean = clean_card(changes or {}, data["meta"]["columns"])
        if op == "create":
            if not CARD_ID_RE.match(card_id or ""):
                raise BoardError("invalid card id")
            if card_id in data["cards"]:
                raise BoardError(f"card {card_id!r} already exists")
            if len(data["cards"]) >= MAX_CARDS:
                raise BoardError("this board is full")
            if not clean.get("title"):
                raise BoardError("title is required")
            clean.setdefault("status", "queue")
        if not clean:
            raise BoardError("nothing to change")
        append(logs_dir, board, [{"op": "card", "id": card_id, "set": clean, "by": by}])
    elif op == "delete":
        append(logs_dir, board, [{"op": "delete", "id": card_id, "by": by}])
        return {"id": card_id, "deleted": True}
    elif op in ("link", "unlink"):
        if not DISPATCH_ID_RE.match(dispatch or ""):
            raise BoardError("invalid dispatch id")
        append(logs_dir, board, [{"op": op, "id": card_id, "dispatch": dispatch, "by": by}])
    else:
        raise BoardError(f"unknown operation {op[:20]!r}")
    return load(logs_dir, board)["cards"][card_id]


def start(logs_dir: Path, board: str, title: str) -> None:
    """An empty board, with the agents the other boards already have. One that exists is left as it is."""
    if load(logs_dir, board) is not None:
        return
    known = [load(logs_dir, name)["meta"] for name in names(logs_dir)]
    like = max(known, key=lambda m: len(m["agents"] or {}), default={})
    append(logs_dir, board, [{"op": "meta", "set": {"title": title, **{k: like[k] for k in ("agents", "supports") if like.get(k)}}, "by": "owner"}])


def import_board(logs_dir: Path, board: str, doc: dict) -> dict:
    """Bring a board in, or bring newer cards into one that exists. Cards that are only here are kept.

    What was changed here is decided field by field. A file whose meta has `seen` (the hour of the last
    `marks` its owner took from here) never undoes a change made here after that hour, however new the
    file is. Without `seen`, a change made here after the card's `updated_at` stays."""
    cards = doc.get("cards")
    if not isinstance(cards, list) or not isinstance(doc.get("meta"), dict):
        raise BoardError("the file needs `meta` and `cards`")
    current = load(logs_dir, board)
    meta = {k: v for k, v in doc["meta"].items() if k in META_FIELDS}
    columns = meta.get("columns") or (current or {"meta": {"columns": COLUMNS}})["meta"]["columns"]
    seen = doc["meta"].get("seen")
    seen = seen if isinstance(seen, str) else None
    records: list[dict] = [] if current and all(current["meta"].get(k) == v for k, v in meta.items()) else [{"op": "meta", "set": meta, "by": "import"}]
    added = updated = kept = 0
    for raw in cards:
        cid = str(raw.get("id") or "")
        if not CARD_ID_RE.match(cid):
            raise BoardError(f"invalid card id {cid[:60]!r}")
        at = str(raw.get("updated_at") or "")
        clean = clean_card({k: v for k, v in raw.items() if k not in ("id", "updated_at")}, columns)
        have = current["cards"].get(cid) if current else None
        if have is None:
            if current and current["gone"].get(cid, "") > (seen if seen is not None else at):
                kept += 1  # deleted here, and the file does not know it yet
                continue
            added += 1
        else:
            take = {}
            for k, v in clean.items():
                mine = have["touched"].get(k, "")
                if mine and mine > (seen if seen is not None else at):
                    if have.get(k) == v:
                        take[k] = v  # both sides agree: no longer a change made only here
                elif have.get(k) != v and (mine or at > have["imported_at"]):
                    take[k] = v
                elif mine:
                    take[k] = v
            if seen is not None:  # the other side took it and does not store the field: settled too
                take.update({k: have[k] for k, t in have["touched"].items() if t <= seen and k not in clean})
            if not take:
                kept += 1
                continue
            updated += any(have.get(k) != v for k, v in take.items())
            kept += all(have.get(k) == v for k, v in take.items())
            clean = take
        records.append({"op": "card", "id": cid, "set": clean, "by": "import", **({"at": at} if at else {})})
    if records:
        append(logs_dir, board, records)
    return {"ok": True, "board": board, "added": added, "updated": updated, "kept": kept}


def marks(logs_dir: Path, board: str) -> dict:
    """What was changed on this panel and the file the board came from does not have yet: for each card
    the changed fields and their hour. Whoever keeps that file applies them and writes `until` in the
    file's `meta.seen`; the next import then stops sending them."""
    data = _known(logs_dir, board)
    changes, last = [], ""
    for card in data["cards"].values():
        if not card["touched"]:
            continue
        fields = [k for k in card["touched"] if k in TEXT_FIELDS or k in ("order", "depends")]
        changes.append({"id": card["id"], "num": card["num"], "title": card["title"], "new": not card["imported_at"],
                        "set": {k: card[k] for k in fields}, "at": {k: card["touched"][k] for k in fields}})
        last = max(last, *card["touched"].values())
    last = max([last, *data["gone"].values()])
    return {"board": board, "until": last, "changes": changes, "deleted": [{"id": k, "at": v} for k, v in data["gone"].items() if v > str(data["meta"].get("seen") or "")]}


_inbox: dict[str, tuple] = {}


def take_inbox(logs_dir: Path, folder: Path | None) -> list[str]:
    """Import <folder>/<board>.json when the file is new or changed. That is how a board that also lives
    somewhere else reaches a panel nobody can write to. Returns what went wrong, once per file version."""
    errors = []
    for path in sorted(folder.glob("*.json")) if folder and folder.is_dir() else []:
        try:
            st = path.stat()
            mark = (st.st_size, st.st_mtime_ns)
            if _inbox.get(f"{logs_dir}:{path}") == mark or not BOARD_RE.match(path.stem):
                continue
            _inbox[f"{logs_dir}:{path}"] = mark
            import_board(logs_dir, path.stem, json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            errors.append(f"{path.name}: {type(exc).__name__}: {str(exc)[:200]}")
    return errors


# ── cards and dispatches ─────────────────────────────────────────────────────

def attach_cards(logs_dir: Path, items: list[dict]) -> None:
    """Put `card` ({board, id, num, title}) on every item that belongs to one."""
    boards = {name: load(logs_dir, name) for name in names(logs_dir)}
    linked = {did: (name, cid) for name, data in boards.items() for cid, card in data["cards"].items() for did in card["dispatches"]}
    for it in items:
        ref = it.get("card_ref") if isinstance(it.get("card_ref"), dict) else {}
        name, cid = linked.get(it["id"]) or linked.get(str(it.get("session_item"))) or (str(ref.get("board") or ""), str(ref.get("id") or ""))
        card = (boards.get(name) or {"cards": {}})["cards"].get(cid)
        if card is None or (it["id"] in card.get("unlinked", []) and it["id"] not in card["dispatches"]):
            continue
        it["card"] = {"board": name, "id": cid, "num": card["num"], "title": card["short"] or card["title"]}


def _dispatch_view(it: dict) -> dict:
    return {k: it.get(k) for k in ("id", "title", "state", "stale", "executor", "machine", "model", "started_at", "updated_at", "last_sign_at")}


def place(card: dict, items: list[dict]) -> dict:
    """{"status", "auto", "alert"}: the real column of a card.

    `doing` means one thing: a dispatch of this card is alive now. A card marked as doing with nothing
    alive goes back to the queue, and `alert` says why: `failed` (its last try failed), `silent` (it
    runs somewhere that gives no sign) or `idle` (nobody picked it up)."""
    alive = [it for it in items if it.get("state") == "running" and not it.get("stale")]
    if alive:
        return {"status": "doing", "auto": card["status"] != "doing", "alert": ""}
    out = {"status": card["status"], "auto": False, "alert": ""}
    silent = any(it.get("state") == "running" for it in items)
    over = max(((str(it.get("updated_at") or ""), it["state"]) for it in items if it.get("state") in ("done", "failed")), default=None)
    if over and not silent and over[0][:19] > str(card.get("status_at") or "")[:19]:
        out.update({"status": "review"} if over[1] == "done" else {"status": "queue", "alert": "failed"})
    elif card["status"] == "doing":
        out.update({"status": "queue", "alert": "silent" if silent else ("failed" if over and over[1] == "failed" else "idle")})
    elif silent and card["status"] == "queue":
        out["alert"] = "silent"
    out["auto"] = out["status"] != card["status"]
    return out


def payload(logs_dir: Path, board: str, items: list[dict], pace_alerts: list[dict] | None = None) -> dict:
    """The board for the page: each card with its dispatches, newest first, and its real column."""
    data = _known(logs_dir, board)
    known_columns = {c[0] for c in data["meta"]["columns"]}
    by_card: dict[str, list[dict]] = {}
    for it in items:
        if (it.get("card") or {}).get("board") == board:
            by_card.setdefault(it["card"]["id"], []).append(it)
    cards = []
    gone = lib_archive.Archive(logs_dir)
    for card in data["cards"].values():
        mine = sorted(by_card.get(card["id"], []), key=lambda it: str(it.get("updated_at") or ""), reverse=True)
        placed = place(card, mine)
        if placed["status"] not in known_columns:  # a board without that column keeps the owner's
            placed = {"status": card["status"], "auto": False, "alert": placed["alert"]}
        view = {k: v for k, v in card.items() if k not in ("dispatches", "unlinked", "touched", "imported_at")}
        cards.append({**view, "archived": gone.has(f"card:{board}/{card['id']}", card.get("updated_at", "")), "chosen_status": card["status"], **placed, "dispatches": [_dispatch_view(it) for it in mine]})
    states = {}
    for name, about in (data["meta"]["agents"] or {}).items():
        alert = lib_pace_alerts.for_agent(name, about if isinstance(about, dict) else {}, pace_alerts or [])
        if alert:
            states[name] = {k: alert.get(k) for k in ("kind", "until", "after", "long_left_pct", "label")}
    return {"ok": True, "board": board, "meta": data["meta"], "agent_states": states, "cards": cards}


def general(logs_dir: Path, items: list[dict], projects: dict[str, dict], pace_alerts: list[dict] | None = None) -> dict:
    """Every board in one, for the page's "all projects" view. Nothing is stored for it: each card is read
    from its own board and written back there, so moving it here moves it there. Ids are `<board>/<card>`."""
    keys = [c[0] for c in COLUMNS]
    cards, agents, states, other = [], {}, {}, {}
    for pid, project in projects.items():
        for board in project["boards"]:
            if load(logs_dir, board) is None:
                continue
            data = payload(logs_dir, board, items, pace_alerts)
            own = dict((c[0], c[1]) for c in data["meta"]["columns"])
            last = list(own)[-1] if own else ""
            if list(own) != keys:
                other[board] = list(own)
            stages = dict((s[0], s[1]) for s in data["meta"]["stages"] or [])
            agents, states = {**(data["meta"]["agents"] or {}), **agents}, {**states, **data["agent_states"]}
            for card in data["cards"]:
                where = stages.get(card["stage"], "")
                if card["status"] not in keys:  # a board with its own columns: the last one is done, the others wait
                    where = own.get(card["status"], "")
                    card["status"] = keys[-1] if card["status"] == last else "queue"
                cards.append({**card, "id": f"{board}/{card['id']}", "board": board, "project": pid, "stage_label": where, "play_label": data["meta"].get("play_label") or "",
                              "depends": [f"{board}/{d}" for d in card["depends"]], "base": {}})
    meta = {**fold([])["meta"], "title": "", "agents": agents}
    return {"ok": True, "board": ALL, "meta": meta, "agent_states": states, "cards": cards, "own_columns": other,
            "projects": [{k: p[k] for k in ("id", "title", "color", "boards")} for p in projects.values() if p["boards"]]}


def titles(logs_dir: Path) -> list[dict]:
    return [{"id": name, "title": load(logs_dir, name)["meta"]["title"] or name} for name in names(logs_dir)]


def listing(logs_dir: Path) -> list[dict]:
    out = []
    for name in names(logs_dir):
        data = load(logs_dir, name)
        cards = data["cards"].values()
        waiting = len(deciding(logs_dir, name, data))
        out.append({"id": name, "title": data["meta"]["title"] or name, "cards": len(data["cards"]), "decide": waiting, "order": data["meta"].get("order", 0)})
    return sorted(out, key=lambda b: (b["order"], b["title"]))


def deciding(logs_dir: Path, board: str, data: dict | None = None) -> list[dict]:
    """Cards of a board that wait for the owner's decision and were not let go."""
    data = data or _known(logs_dir, board)
    gone = lib_archive.Archive(logs_dir)
    return [c for c in data["cards"].values() if needs_decision(c) and not gone.has(f"card:{board}/{c['id']}", c.get("updated_at", ""))]


def needs_decision(card: dict) -> bool:
    return card["status"] == "decide" or bool(card["recommendation"] and not card["decided_at"] and card["status"] != "live")
