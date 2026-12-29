#!/usr/bin/env python3
"""world-atlas.py — turn every dispatched run on this machine into the map of the playable world.

The surf world shows what is happening now. The bay (web/bay.html) shows everything that was ever
built, so it needs the whole history. This script reads it, read-only, from three places:

  .dispatch/logs/events.jsonl   one stream per project, written by the dispatcher
  --ledger FILE                 one JSON object per delegation, written by an external queue
  incidents/*.md                the lessons this repo already paid for

and writes one JSON file with four sections: projects (districts), runs (buildings), boards (what
each model family measured) and specs (the Living Specs Library, one box per domain).

Nothing is estimated. A run is `verified` only when an oracle exited 0; a run that merely ended well
is `delivered`. A number that was not measured is null, and the page says so.

  bin/world-atlas.py --root DIR [--root DIR]... [--ledger FILE]... --out FILE [--redact WORD]...

Ledger rows accept English or Portuguese keys: name, executor, model, start, end, seconds, result,
project. Exit: 0 ok, 2 usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"node_modules", ".git", "target", ".venv", "venv", ".next", "dist", "__pycache__"}
GOOD = {"pass", "ok", "success"}
# english-ok-begin: keys written by a queue that logs in Portuguese
LEDGER_KEYS = {
    "name": ("name", "nome"), "model": ("model", "modelo"), "start": ("start", "inicio"),
    "end": ("end", "fim"), "seconds": ("seconds", "segundos"), "result": ("result", "resultado"),
    "executor": ("executor",), "project": ("project", "projeto"),
}
INCIDENT_KEYS = {"title": "titulo", "date": "data", "rule": "regra", "status": "status"}
SECTIONS = {"symptom": "sintoma", "cause": "causa", "fix": "corre|conserto|mecanismo|solu|fix"}
UNKNOWN_MODEL = "padrão"
# english-ok-end
FAMILIES = (  # first match wins; the order keeps "deepseek-…-qwen-distill" with its publisher
    ("DeepSeek", r"deepseek"), ("GLM", r"glm|zai"), ("Grok", r"grok"), ("Qwen", r"qwen"),
    ("Claude", r"claude|opus|sonnet|haiku|fable"), ("GPT", r"gpt|codex|copilot"),
    ("Gemini", r"gemini|antigravity"), ("Kimi", r"kimi"), ("MiniMax", r"minimax"), ("Mimo", r"mimo"),
)


def parse_time(value) -> float | None:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def family(*hints) -> str:
    for hint in hints:
        for name, pattern in FAMILIES:
            if re.search(pattern, str(hint or ""), re.I):
                return name
    return "Other"


def project_name(folder: Path) -> str:
    """A worktree belongs to its repository, so ask git first and fall back to the folder name."""
    try:
        url = subprocess.run(["git", "-C", str(folder), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        if url:
            return re.sub(r"\.git$", "", url.rstrip("/").split("/")[-1].split(":")[-1])
        top = subprocess.run(["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        if top.endswith("/.git"):
            return Path(top).parent.name
    except (OSError, subprocess.TimeoutExpired):
        pass
    return re.sub(r"-wt-.*$", "", folder.name)


def find_streams(roots: list[Path], depth: int) -> list[Path]:
    found = []
    for root in roots:
        base = len(root.parts)
        for here, dirs, _ in os.walk(root):
            path = Path(here)
            stream = path / ".dispatch" / "logs" / "events.jsonl"
            if stream.is_file():
                found.append(stream)
            deep = len(path.parts) - base >= depth
            dirs[:] = [] if deep else [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
    return sorted(set(found))


def json_lines(path: Path):
    with open(path, encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


def runs_from_stream(path: Path) -> list[dict]:
    project = None
    runs: dict[str, dict] = {}
    for ev in json_lines(path):
        rid, kind = ev.get("run_id"), ev.get("type")
        if not rid:
            continue
        run = runs.setdefault(rid, {"id": rid, "tools": 0, "attempts": 0, "gaps": [], "blocked": [],
                                    "oracle": None, "started": False, "status": None})
        stamp = parse_time(ev.get("ts"))
        if stamp:
            run["first"] = min(run.get("first", stamp), stamp)
            run["last"] = max(run.get("last", stamp), stamp)
        if kind == "run_started":
            run.update(started=True, name=ev.get("task") or rid[:8], model=ev.get("model_id") or "", start=stamp)
        elif kind == "tool_call":
            run["tools"] += 1
        elif kind == "oracle_result" or kind == "oracle_final_recheck":
            code = number(ev.get("exit"))
            run["oracle"] = code if code is not None else run["oracle"]
        elif kind == "gauntlet_feedback" and ev.get("biggest_gap"):
            run["gaps"].append(str(ev["biggest_gap"]))
        elif kind == "preflight_result" and str(ev.get("pass")).lower() == "false":
            run["blocked"].append(f"{ev.get('step')}: {ev.get('reason')}")
        elif kind == "run_finished":
            run["status"] = str(ev.get("status") or "")
            run["end"] = stamp
            code = number(ev.get("oracle_exit"))
            run["oracle"] = code if code is not None else run["oracle"]
        run["attempts"] = max(run["attempts"], int(number(ev.get("attempt")) or 0))
    out = []
    for run in runs.values():
        if not run["started"]:
            continue  # refused by the preflight before a model was called: nothing was built
        project = project or project_name(path.parents[2])
        if run["status"] is None:
            state = "abandoned"
        elif run["status"] in GOOD:
            state = "verified" if run["oracle"] == 0 else "delivered"
        else:
            state = "failed"
        start, end = run.get("start"), run.get("end")
        out.append({"id": run["id"], "name": run["name"], "project": project, "model": run["model"],
                    "family": family(run["model"]), "state": state, "at": start,
                    "seconds": round(end - start) if start and end else None,
                    "attempts": max(1, run["attempts"]), "tools": run["tools"], "gaps": run["gaps"]})
    return out


def runs_from_ledger(path: Path) -> list[dict]:
    def field(row, key):
        return next((row[k] for k in LEDGER_KEYS[key] if row.get(k) not in (None, "")), None)
    out = []
    for i, row in enumerate(json_lines(path)):
        name = field(row, "name")
        if not name:
            continue
        model = str(field(row, "model") or "")
        executor = str(field(row, "executor") or "")
        out.append({"id": f"{path.stem}-{i}", "name": str(name), "project": str(field(row, "project") or path.stem),
                    "model": executor if not model or UNKNOWN_MODEL in model else model,
                    "family": family(model, executor), "tools": None, "gaps": [],
                    # A queue reports that the executor ended well. No oracle ran, so never "verified".
                    "state": "delivered" if field(row, "result") in GOOD else "failed",
                    "at": parse_time(field(row, "start")), "seconds": number(field(row, "seconds")), "attempts": 1})
    # The same task sent again is the next attempt of the same work.
    seen: dict[str, int] = {}
    for run in sorted(out, key=lambda r: r["at"] or 0):
        key = re.sub(r"^\d+[a-z]?-", "", run["name"])
        previous = seen.get(key)
        run["attempts"] = previous + 1 if previous else 1
        seen[key] = 0 if run["state"] != "failed" else run["attempts"]
    return out


def section(body: str, pattern: str) -> str:
    match = re.search(rf"^##[^\n]*(?:{pattern})[^\n]*\n(.*?)(?=^## |\Z)", body, re.I | re.M | re.S)
    text = re.sub(r"```.*?```", "", match.group(1), flags=re.S) if match else ""
    text = re.sub(r"[*`>#]|\[([^\]]*)\]\([^)]*\)", r"\1", text)
    first = next((p for p in re.split(r"\n\s*\n", text) if len(p.strip()) > 20), "")
    first = " ".join(first.split())
    return first if len(first) <= 260 else first[:257].rsplit(" ", 1)[0] + "…"


def lessons(folder: Path) -> list[dict]:
    out = []
    for path in sorted(folder.glob("*.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        head = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
        if not head:
            continue
        meta = dict(re.findall(r"^(\w+):\s*(.+)$", head.group(1), re.M))
        item = {key: meta.get(src, "").strip("\"' ") for key, src in INCIDENT_KEYS.items()}
        if item["title"]:
            out.append({**item, "id": path.stem, **{k: section(head.group(2), p) for k, p in SECTIONS.items()}})
    return out


def compile_domains(path: Path):
    config = json.loads(path.read_text(encoding="utf-8"))
    return config, [(d, re.compile("|".join(d["match"]), re.I)) for d in config["domains"]]


def classify(text: str, rules) -> str | None:
    return next((d["id"] for d, pattern in rules if pattern.search(text)), None)


def median(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(statistics.median(values)) if values else None


def boards(runs: list[dict]) -> list[dict]:
    out = []
    for name in sorted({r["family"] for r in runs}):
        mine = [r for r in runs if r["family"] == name]
        ended = [r for r in mine if r["state"] != "abandoned"]
        good = [r for r in ended if r["state"] in ("verified", "delivered")]
        judged = [r for r in ended if r["state"] == "verified"]
        again = [r for r in mine if r["attempts"] > 1]
        out.append({"name": name, "runs": len(mine), "good": len(good), "verified": len(judged),
                    "rate": round(len(good) / len(ended), 3) if ended else None,
                    "median_seconds": median(r["seconds"] for r in good),
                    "retried": len(again), "rescued": sum(r in good for r in again),
                    "tools_median": median(r["tools"] for r in good if r["tools"]),
                    "models": sorted({r["model"] for r in mine if r["model"]})[:6]})
    return sorted(out, key=lambda b: -b["runs"])


def build(runs: list[dict], incident_list: list[dict], config: dict, rules) -> dict:
    for run in runs:
        run["domain"] = classify(run["name"], rules) or classify(run["project"], rules)
    for item in incident_list:
        item["domain"] = classify(item["id"] + " " + item["title"], rules)
    specs = []
    for domain in config["domains"]:
        mine = [r for r in runs if r["domain"] == domain["id"]]
        known = [i for i in incident_list if i["domain"] == domain["id"]]
        # What the oracle refused first and accepted later is the most valuable thing in a run.
        learned = [{"title": r["name"], "date": iso(r["at"])[:10], "status": r["state"], "symptom": r["gaps"][0][:260],
                    "fix": "", "cause": "", "rule": "", "id": r["id"], "attempts": r["attempts"]}
                   for r in mine if r["gaps"]]
        if not domain.get("seed") and len(mine) + len(known) < config["spawn_at"]:
            continue
        specs.append({"id": domain["id"], "title": domain["title"], "seed": bool(domain.get("seed")), "runs": len(mine),
                      "good": sum(r["state"] in ("verified", "delivered") for r in mine),
                      "verified": sum(r["state"] == "verified" for r in mine),
                      "lessons": sorted(known + learned, key=lambda i: i["date"], reverse=True)})
    projects = []
    for name in {r["project"] for r in runs}:
        mine = sorted((r for r in runs if r["project"] == name), key=lambda r: r["at"] or 0)
        projects.append({"name": name, "runs": len(mine), "first": iso(mine[0]["at"]), "last": iso(mine[-1]["at"]),
                         **{s: sum(r["state"] == s for r in mine) for s in ("verified", "delivered", "failed", "abandoned")}})
    projects.sort(key=lambda p: (-p["runs"], p["name"]))
    for run in runs:
        run["at"] = iso(run["at"])
        run["gap"] = run.pop("gaps", [None])[:1]
        run["gap"] = run["gap"][0][:260] if run["gap"] else None
    runs.sort(key=lambda r: r["at"])
    return {"version": 1, "generated": iso(dt.datetime.now(dt.timezone.utc).timestamp()),
            "totals": {"runs": len(runs), "projects": len(projects), "lessons": len(incident_list),
                       **{s: sum(r["state"] == s for r in runs) for s in ("verified", "delivered", "failed", "abandoned")}},
            "projects": projects, "runs": runs, "boards": boards(runs), "specs": specs}


def iso(stamp: float | None) -> str:
    return dt.datetime.fromtimestamp(stamp, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if stamp else ""


def scrub(text: str, words: list[str]) -> str:
    """The page can end up on a live stream: no home path, address, e-mail, key or chosen word survives."""
    text = text.replace(str(Path.home()), "~")
    text = re.sub(r"/(?:home|Users)/[\w.-]+", "~", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "[address]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[e-mail]", text)
    text = re.sub(r"\b(?:sk|ghp|gho|re|pk|xai|AIza)[-_][\w-]{12,}", "[key]", text)
    for word in words:
        text = re.sub(re.escape(word), "•••", text, flags=re.I)
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the world map from every dispatched run.")
    parser.add_argument("--root", action="append", type=Path, default=[])
    parser.add_argument("--ledger", action="append", type=Path, default=[])
    parser.add_argument("--incidents", type=Path, default=REPO_ROOT / "incidents")
    parser.add_argument("--domains", type=Path, default=REPO_ROOT / "library" / "domains.json")
    parser.add_argument("--depth", type=int, default=6)
    parser.add_argument("--redact", action="append", default=[], help="word that must not appear in the output")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    runs: dict[str, dict] = {}
    for stream in find_streams([r.expanduser().resolve() for r in args.root or [Path.cwd()]], args.depth):
        for run in runs_from_stream(stream):
            runs.setdefault(run["id"], run)  # a copied worktree carries the same runs
    for ledger in args.ledger:
        for run in runs_from_ledger(ledger.expanduser()):
            runs[run["id"]] = run
    config, rules = compile_domains(args.domains)
    known = lessons(args.incidents) if args.incidents.is_dir() else []
    text = scrub(json.dumps(build(list(runs.values()), known, config, rules), ensure_ascii=False, separators=(",", ":")), args.redact)
    json.loads(text)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.out.parent, delete=False) as handle:
        handle.write(text)
    os.replace(handle.name, args.out)
    print(json.dumps(json.loads(text)["totals"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
