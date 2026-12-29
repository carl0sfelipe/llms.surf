#!/usr/bin/env python3
"""lib_objectives.py — the owner's plans, as a tree: plan > objective > task.

Source: objetivos.yml at the root of the Antigravity queue repository (next to the task folders),
so the owner and every agent edit one file in one place. A task can point at queue tasks by name;
its state then follows them:

  any linked task failed       -> blocked
  any linked task running      -> doing
  any linked task queued       -> queued
  all linked tasks done        -> done
  no linked task (or none found) -> the status written in the file

The page shows progress per plan (done tasks / all tasks) and what is stalled (blocked tasks).
Read-only: this module never writes the file.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import lib_archive
import lib_delegations as dl

FILE_NAME = "objetivos.yml"  # english-ok: file name in the owner's queue repo
# english-ok-begin: the file is written in the owner's language; these are its keys and values
K_PLANS, K_ID, K_TITLE, K_GOAL, K_OBJECTIVES, K_TASKS, K_STATUS, K_LINKS, K_NOTE, K_DUE = (
    "planos", "id", "titulo", "meta", "objetivos", "tarefas", "status", "delegacoes", "nota", "prazo")
STATUS_MAP = {
    "feito": "done", "feita": "done", "done": "done",
    "fazendo": "doing", "andamento": "doing", "doing": "doing",
    "a_fazer": "todo", "a fazer": "todo", "todo": "todo", "fila": "todo",
    "travado": "blocked", "travada": "blocked", "parado": "blocked", "blocked": "blocked",
}
# english-ok-end
BIN_DIR = Path(__file__).resolve().parent


def _yaml_load(text: str):
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except ImportError:
        spec = importlib.util.spec_from_file_location("oracfit_mode_loader",
                                                      BIN_DIR / "lib-oracfit-mode-loader.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod._load_yaml(text)


def _as_list(val) -> list:
    if val is None:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, str):  # the minimal parser keeps "[a, b]" as a string
        s = val.strip()
        if s.startswith("[") and s.endswith("]"):
            return [p.strip().strip("'\"") for p in s[1:-1].split(",") if p.strip()]
        return [s] if s else []
    return [val]


def _derive(written: str, linked: list[dict]) -> str:
    if not linked:
        return written
    states = {it.get("state") for it in linked}
    if "failed" in states:
        return "blocked"
    if "running" in states:
        return "doing"
    if "queued" in states:
        return "queued"
    if states == {"done"}:
        return "done"
    return written


def task_fronts(repo: Path | None) -> dict[str, list[str]]:
    """Queue task name -> ids of the plans that link it. Reads only the file, no task states."""
    if repo is None:
        return {}
    try:
        doc = _yaml_load((Path(repo) / FILE_NAME).read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 — build() reports a broken file; here it just links nothing
        return {}
    out: dict[str, list[str]] = {}
    for index, p in enumerate(_as_list(doc.get(K_PLANS) if isinstance(doc, dict) else None)):
        if not isinstance(p, dict):
            continue
        pid = str(p.get(K_ID) or f"plan-{index + 1}")
        for o in _as_list(p.get(K_OBJECTIVES)):
            for t in _as_list(o.get(K_TASKS)) if isinstance(o, dict) else []:
                for name in _as_list(t.get(K_LINKS)) if isinstance(t, dict) else []:
                    out.setdefault(str(name), []).append(pid)
    return out


def linked_names(plan: dict) -> set[str]:
    """Every queue task name a plan links through `delegacoes`, found in the queue or not."""
    names: set[str] = set()
    for objective in plan.get("objectives") or []:
        for task in objective.get("tasks") or []:
            for link in task.get("links") or []:
                if link.get("name"):
                    names.add(str(link["name"]))
    return names


def build(repo: Path | None, logs_dir: Path) -> dict:
    if repo is None:
        return {"ok": True, "present": False, "plans": [],
                "hint": "start the panel with --agy-queue DIR (or ORACFIT_AGY_QUEUE)"}
    path = Path(repo) / FILE_NAME
    if not path.is_file():
        return {"ok": True, "present": False, "plans": [], "path": str(path)}
    try:
        doc = _yaml_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:  # noqa: BLE001 — a typo in the file must show on the page, not crash it
        return {"ok": False, "present": True, "plans": [], "path": str(path),
                "error": f"could not read {FILE_NAME}: {exc}"}
    by_name: dict[str, list[dict]] = {}
    for it in dl.build(logs_dir, repo)["items"]:
        if it.get("source") == "agy-ponte":
            by_name.setdefault(str(it.get("task")), []).append(it)
    plans = []
    gone = lib_archive.Archive(logs_dir)
    for p in _as_list(doc.get(K_PLANS) if isinstance(doc, dict) else None):
        if not isinstance(p, dict):
            continue
        objectives, total, done, stalled = [], 0, 0, []
        for o in _as_list(p.get(K_OBJECTIVES)):
            if not isinstance(o, dict):
                continue
            tasks = []
            for t in _as_list(o.get(K_TASKS)):
                if not isinstance(t, dict):
                    continue
                names = [str(n) for n in _as_list(t.get(K_LINKS))]
                linked = [it for n in names for it in by_name.get(n, [])]
                written = STATUS_MAP.get(str(t.get(K_STATUS, "")).strip().lower(), "todo")
                state = _derive(written, linked)
                task = {
                    "title": str(t.get(K_TITLE, "")), "state": state, "written_state": written,
                    "note": str(t.get(K_NOTE) or ""), "due": str(t.get(K_DUE) or ""),
                    "links": [{"name": n, "found": n in by_name,
                               "ids": [it["id"] for it in by_name.get(n, [])],
                               "states": [it["state"] for it in by_name.get(n, [])]} for n in names],
                }
                tasks.append(task)
                total += 1
                done += state == "done"
                if state == "blocked":
                    stalled.append(task["title"])
            objectives.append({"title": str(o.get(K_TITLE, "")), "note": str(o.get(K_NOTE) or ""),
                               "tasks": tasks})
        plans.append({
            "id": str(p.get(K_ID) or ""), "title": str(p.get(K_TITLE, "")),
            "goal": str(p.get(K_GOAL) or ""), "due": str(p.get(K_DUE) or ""),
            "note": str(p.get(K_NOTE) or ""), "objectives": objectives,
            "total": total, "done": done,
            "progress_pct": round(100 * done / total) if total else 0,
            "stalled": stalled,
            "archived": gone.has(f"front:{p.get(K_ID) or f'plan-{len(plans) + 1}'}"),
        })
    return {"ok": True, "present": True, "path": str(path), "plans": plans}
