#!/usr/bin/env python3
"""queue-feedback.py — turn queue dispatch failures into automatic usage records.

Reads <queue>/respostas*/_despachos.jsonl (ORACFIT_AGY_QUEUE, else ~/agy-ponte). Every dispatch
whose result field is not ok — or is ok but never wrote the required final line — and that was not
recorded yet, becomes one usage record via bin/emit-usage-feedback.sh with `--source queue`, the
first line of the task's error file and a classified `cause` plus a fixed suggested `fix`.

Already-seen ids live in .dispatch/usage/queue-seen.jsonl so the 5-minute collector never records
the same dispatch twice. The collector is idempotent: a second run over an unchanged queue adds
nothing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
USAGE_DIR = Path(os.environ.get("ORACFIT_USAGE_DIR", REPO_ROOT / ".dispatch" / "usage"))
SEEN_FILE = USAGE_DIR / "queue-seen.jsonl"
EMIT = REPO_ROOT / "bin" / "emit-usage-feedback.sh"

# english-ok-begin: the queue's own field, value and file names, and the required final line
KEY_NAME = "nome"
KEY_RESULT = "resultado"
KEY_EXECUTOR = "executor"
KEY_MODEL = "modelo"
KEY_SECONDS = "segundos"
KEY_START = "inicio"
KEY_END = "fim"
RESULT_OK = "ok"
ERROR_SUFFIX = ".erro.txt"
DISPATCHES_FILE = "_despachos.jsonl"
ANSWERS_PREFIX = "respostas"
FINAL_LINE = "TAREFA CONCLUÍDA"
# english-ok-end

# english-ok-begin: the suggested fixes are pt-BR cockpit text (the incident table's corrections)
FIXES = {
    "permission": "liberar as pastas que a tarefa lê (libera:); temporários dentro da pasta; caminhos absolutos",
    "timeout": "até 90 min por tarefa; não despachar em paralelo no mesmo arquivo; dividir deploy em passos",
    "quota": "vigiar a cota por minuto, aviso em 80%, corte em 95%",
    "silent_stop": "exigir linha final `TAREFA CONCLUÍDA` ou `TAREFA PARADA: motivo`",
    "empty_output": "exigir saída não vazia e conferir o resultado antes de marcar ok",
    "other": "revisar o erro manualmente e abrir incidente se repetir",
}
# english-ok-end

PERMISSION_HINTS = ("auto-rejecting", "recusou acesso", "external_directory")
QUOTA_HINTS = ("cota", "429", "1113", "1311")


def classify(error_text: str) -> str:
    """One cause for a failed dispatch, from the error file's text."""
    low = error_text.lower()
    if any(h in low for h in PERMISSION_HINTS):
        return "permission"
    if re.search(r"\brc=124\b", low) or "timeout" in low:
        return "timeout"
    if any(h in low for h in QUOTA_HINTS):
        return "quota"
    if not error_text.strip():
        return "empty_output"
    return "other"


def read_seen() -> set[str]:
    seen: set[str] = set()
    if not SEEN_FILE.is_file():
        return seen
    for line in SEEN_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(doc, dict) and doc.get("id"):
            seen.add(str(doc["id"]))
    return seen


def append_seen(did: str) -> None:
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    with SEEN_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": did}, ensure_ascii=False) + "\n")


def first_line(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def read_answer(answers_dir: Path, name: str) -> str:
    """The queue's answer text: the .json `response` field, else the .md file."""
    json_path = answers_dir / f"{name}.json"
    if json_path.is_file():
        try:
            doc = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            doc = None
        if isinstance(doc, dict):
            response = doc.get("response")
            if isinstance(response, str) and response.strip():
                return response
    md_path = answers_dir / f"{name}.md"
    if md_path.is_file():
        try:
            return md_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    return ""


def emit(source_args: dict) -> None:
    """Call emit-usage-feedback.sh; a failure here must never stop the collector."""
    extra = {
        "engine": source_args["executor"],
        "model": source_args["model"],
        "seconds": source_args["seconds"],
        "error": source_args["error"],
        "cause": source_args["cause"],
        "fix": FIXES[source_args["cause"]],
    }
    try:
        subprocess.run(
            [str(EMIT),
             "--source", "queue",
             "--task", source_args["name"],
             "--result", "failure",
             "--workdir", source_args["workdir"],
             "--exit-code", str(source_args["exit_code"]),
             "--extra-json", json.dumps(extra, ensure_ascii=False)],
            check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def dispatch_id(doc: dict) -> str:
    """One identity per dispatch attempt: name plus its start (a retried name gets a new start)."""
    name = str(doc.get(KEY_NAME) or "task")
    start = str(doc.get(KEY_START) or doc.get(KEY_END) or "")
    return f"{name}@{start}"


def queue_dirs(queue: Path) -> list[Path]:
    """Every respostas* directory in the queue checkout."""
    if not queue.is_dir():
        return []
    return sorted([d for d in queue.glob(ANSWERS_PREFIX + "*") if d.is_dir()])


def collect(queue: Path) -> tuple[int, int]:
    """Record every unrecorded dispatch failure. Returns (emitted, seen)."""
    seen = read_seen()
    emitted = 0
    for answers_dir in queue_dirs(queue):
        despachos = answers_dir / DISPATCHES_FILE
        if not despachos.is_file():
            continue
        for raw in despachos.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                doc = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(doc, dict):
                continue
            did = dispatch_id(doc)
            if did in seen:
                continue
            seen.add(did)
            result = str(doc.get(KEY_RESULT) or "")
            name = str(doc.get(KEY_NAME) or did)
            executor = str(doc.get(KEY_EXECUTOR) or "?")
            model = str(doc.get(KEY_MODEL) or "")
            seconds = doc.get(KEY_SECONDS)
            if not isinstance(seconds, (int, float)):
                seconds = 0
            error_path = answers_dir / f"{name}{ERROR_SUFFIX}"
            error_text = first_line(error_path)
            if result == RESULT_OK:
                answer = read_answer(answers_dir, name)
                if FINAL_LINE in answer:
                    append_seen(did)
                    continue
                cause = "silent_stop"
                error_text = ""
            else:
                cause = classify(error_text)
            emit({
                "name": name, "executor": executor, "model": model,
                "seconds": float(seconds), "error": error_text,
                "cause": cause, "exit_code": 0 if result == RESULT_OK else 1,
                "workdir": str(queue),
            })
            append_seen(did)
            emitted += 1
    return emitted, len(seen)


def main() -> int:
    queue = Path(os.environ.get("ORACFIT_AGY_QUEUE") or (Path.home() / "agy-ponte")).expanduser()
    if not queue.is_dir():
        print(f"queue-feedback: queue not found: {queue}", file=sys.stderr)
        return 2
    emitted, total = collect(queue)
    print(f"queue-feedback: {emitted} new failure record(s), {total} seen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
