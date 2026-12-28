#!/usr/bin/env python3
"""lib_projects.py — the owner's projects: what every page of the panel is divided by.

The panel is one place for all the work; a game, a shop or the panel itself is one project in it.
The registry is one append-only file on this machine, <logs-dir>/projects.jsonl, folded on read:

  {"op":"set","id":"shop","set":{"title","color","about","order","boards":[…],"folders":[…],"memory":[…],"repos":[…],"active":true}}

  boards    ids of the Kanban boards of the project (a board belongs to one project)
  folders   folder names or path endings of its checkouts: `shop`, `Work/shop`, `shop-*`
  memory    names the AI Memory server gave it (lib_memory); a folder name match also counts
  repos     owner/name, to open them

A project written without a board gets an empty one, so every project has its Kanban. A board nobody
claimed is a project by itself, so nothing that has a board is left out. A dispatch belongs to the project of its card; without a card, to the one of its folder; otherwise to none, and
it still shows under "no project" instead of disappearing.
"""
from __future__ import annotations

import fcntl
import fnmatch
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import lib_board

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
RESERVED = ("all", "none")
LISTS = {"boards": 20, "folders": 60, "memory": 200, "repos": 40}
TEXTS = {"title": 80, "about": 2000}
COLORS = ("#5b83ff", "#26c6a8", "#ffb400", "#a86bff", "#ff7a59", "#4fc3f7", "#c0ca33", "#f06292")


class ProjectError(ValueError):
    pass


def path_of(logs_dir: Path) -> Path:
    return Path(logs_dir) / "projects.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(changes: dict) -> dict:
    out: dict = {}
    for key, value in (changes or {}).items():
        if key in TEXTS:
            if not isinstance(value, str) or len(value) > TEXTS[key] or (key == "title" and not value.strip()):
                raise ProjectError(f"{key} must be text of up to {TEXTS[key]} characters")
            out[key] = value.strip()
        elif key == "color":
            if not isinstance(value, str) or not COLOR_RE.match(value):
                raise ProjectError("color must be #rrggbb")
            out[key] = value
        elif key == "order":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > 1e9:
                raise ProjectError("order must be a number")
            out[key] = value
        elif key == "active":
            if not isinstance(value, bool):
                raise ProjectError("active must be true or false")
            out[key] = value
        elif key in LISTS:
            if not isinstance(value, list) or len(value) > LISTS[key] or not all(isinstance(v, str) and 0 < len(v.strip()) <= 200 for v in value):
                raise ProjectError(f"{key} must be a list of up to {LISTS[key]} names")
            out[key] = list(dict.fromkeys(v.strip() for v in value))
        else:
            raise ProjectError(f"unknown field {str(key)[:40]!r}")
    return out


def stored(logs_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        lines = path_of(logs_dir).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("op") == "set" and ID_RE.match(str(rec.get("id") or "")) and isinstance(rec.get("set"), dict):
            out.setdefault(rec["id"], {}).update({k: v for k, v in rec["set"].items() if k in (*TEXTS, *LISTS, "color", "order", "active")})
    return out


def write(logs_dir: Path, project_id: str, changes: dict) -> dict:
    if not ID_RE.match(project_id or "") or project_id in RESERVED:
        raise ProjectError("invalid project id")
    have = stored(logs_dir)
    fields = clean(changes)
    if not fields:
        raise ProjectError("nothing to change")
    if project_id not in have and "title" not in fields:
        raise ProjectError("a new project needs a title")
    for board in fields.get("boards", []):
        other = next((pid for pid, p in have.items() if pid != project_id and board in (p.get("boards") or [])), None)
        if other:
            raise ProjectError(f"board {board!r} already belongs to {other!r}")
    if not (fields.get("boards") or have.get(project_id, {}).get("boards")) and not any(project_id in (p.get("boards") or []) for p in have.values()):
        lib_board.start(logs_dir, project_id, fields.get("title") or have[project_id]["title"])
        fields["boards"] = [project_id]
    path = path_of(logs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps({"v": 1, "ts": _now(), "op": "set", "id": project_id, "set": fields}, ensure_ascii=False) + "\n")
    return registry(logs_dir)[project_id]


def registry(logs_dir: Path, boards: list[dict] | None = None) -> dict[str, dict]:
    """id -> project, in the owner's order. `boards`: [{"id","title"}], to give each loose board its project."""
    out: dict[str, dict] = {}
    for pid, raw in stored(logs_dir).items():
        out[pid] = {"id": pid, "title": raw.get("title") or pid, "about": raw.get("about", ""), "order": raw.get("order", 1000), "active": raw.get("active", True),
                    "color": raw.get("color", ""), "implied": False, **{k: list(raw.get(k) or []) for k in LISTS}}
    claimed = {b for p in out.values() for b in p["boards"]}
    for board in boards or []:
        if board["id"] in claimed:
            continue
        if board["id"] in out:
            out[board["id"]]["boards"].append(board["id"])
        else:
            out[board["id"]] = {"id": board["id"], "title": board["title"], "about": "", "order": 500, "active": True, "color": "", "implied": True,
                                "boards": [board["id"]], "folders": [board["id"]], "memory": [], "repos": []}
    for i, pid in enumerate(sorted(out)):
        out[pid]["color"] = out[pid]["color"] or COLORS[i % len(COLORS)]
    return dict(sorted(out.items(), key=lambda kv: (not kv[1]["active"], kv[1]["order"], kv[1]["title"].lower())))


def of_board(projects: dict[str, dict], board: str) -> str:
    return next((pid for pid, p in projects.items() if board in p["boards"]), "")


def _parts(path: str) -> list[str]:
    return [p for p in str(path or "").replace("\\", "/").lower().split("/") if p and p not in ("~", ".")]


def of_folder(projects: dict[str, dict], path: str) -> str:
    """The project whose folder pattern is found deepest in the path: `Work/shop/site` is `shop`."""
    parts = _parts(path)
    best = (-1, 0, "")
    for pid, p in projects.items():
        for pattern in p["folders"]:
            want = _parts(pattern)
            if not want:
                continue
            for i in range(len(parts) - len(want) + 1):
                if all(fnmatch.fnmatchcase(parts[i + j], want[j]) for j in range(len(want))):
                    best = max(best, (i + len(want), len(pattern), pid))
    return best[2]


def of_memory(projects: dict[str, dict], name: str, cwd: str = "") -> str:
    low = str(name or "").lower()
    for pid, p in projects.items():
        if low and any(fnmatch.fnmatchcase(low, m.lower()) for m in p["memory"]):
            return pid
    return of_folder(projects, cwd) or of_folder(projects, name)


def attach(projects: dict[str, dict], items: list[dict]) -> None:
    """Put `project` on every dispatch (empty when nothing says which)."""
    for it in items:
        card = it.get("card") or {}
        it["project"] = (of_board(projects, card.get("board", "")) if card else "") or of_memory(projects, it.get("memory_project") or "", it.get("folder") or "")


# ── what the pages read ──────────────────────────────────────────────────────

def overview(projects: dict[str, dict], items: list[dict], boards: dict[str, dict], things: list[dict], memory: list[dict]) -> dict:
    """{"projects", "loose"}: each project with what moves, waits and is done, and what belongs to none.

    boards  id -> lib_board.payload; things  lib_archive.open_things; memory  names of the AI Memory server
    """
    rows = {pid: {**p, "running": [], "queued": 0, "failed": 0, "waiting": 0, "cards": 0, "cards_done": 0, "cards_doing": 0, "sessions": 0, "last_at": "",
                  "memory_names": []} for pid, p in projects.items()}
    loose = {"running": [], "queued": 0, "failed": 0, "waiting": 0, "sessions": 0, "folders": {}, "memory": []}
    for it in items:
        if it.get("archived"):
            continue
        row = rows.get(it.get("project") or "", loose)
        state = it.get("state")
        if state == "running" and not it.get("stale"):
            row["running"].append({k: it.get(k) for k in ("id", "title", "executor", "machine", "model", "updated_at")})
        elif state in ("queued", "failed"):
            row[state] += 1
        if it.get("source") in ("memory", "opencode"):
            row["sessions"] += 1
        if row is loose:
            if it.get("folder"):
                loose["folders"][it["folder"]] = loose["folders"].get(it["folder"], 0) + 1
        elif str(it.get("updated_at") or "") > row["last_at"]:
            row["last_at"] = str(it["updated_at"])
    for thing in things:
        rows.get(thing.get("project") or "", loose)["waiting"] += 1
    for pid, p in projects.items():
        for board in p["boards"]:
            data = boards.get(board)
            if not data:
                continue
            cards = [c for c in data["cards"] if not c.get("archived")]
            done = data["meta"]["columns"][-1][0] if data["meta"]["columns"] else ""
            rows[pid]["cards"] += len(cards)
            rows[pid]["cards_done"] += sum(1 for c in cards if c["status"] == done)
            rows[pid]["cards_doing"] += sum(1 for c in cards if c["status"] == "doing")
    for m in memory:
        pid = of_memory(projects, m["name"])
        if pid:
            rows[pid]["memory_names"].append(m["name"])
        else:
            loose["memory"].append(m)
    loose["memory"] = sorted(loose["memory"], key=lambda m: str(m.get("updated_at") or ""), reverse=True)[:80]
    loose["folders"] = [{"folder": f, "count": n} for f, n in sorted(loose["folders"].items(), key=lambda kv: -kv[1])[:40]]
    return {"projects": list(rows.values()), "loose": loose}


def main() -> int:
    """lib_projects.py --logs-dir DIR FILE.json: bring a list of projects in, [{"id", "title", …}].
    A project that is already here keeps what the owner wrote; only what is missing is added."""
    if len(sys.argv) != 4 or sys.argv[1] != "--logs-dir":
        print(main.__doc__, file=sys.stderr)
        return 3
    logs_dir = Path(sys.argv[2])
    added = 0
    for raw in json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")):
        have = stored(logs_dir).get(raw["id"], {})
        new = {k: v for k, v in raw.items() if k != "id" and k not in have}
        if new:
            write(logs_dir, raw["id"], new)
            added += not have
    print(f"{added} project(s) added, {len(stored(logs_dir))} in all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
