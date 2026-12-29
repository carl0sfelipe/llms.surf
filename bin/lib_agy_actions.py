#!/usr/bin/env python3
"""lib_agy_actions.py — the owner's actions on an Antigravity queue task, from the panel.

Actions, each one git commit pushed to the queue repository (the queue is a git repo that
every machine pulls once a minute):

  discard  move <tasks dir>/<name>.md to descartadas/<tasks dir>/<name>.md  english-ok: folder name — never deleted, so it
           can be brought back with one `git mv`. Refused while the task is running.
  retry    remove <answers dir>/<name>.erro.txt, which is how the queue runs a task again.  english-ok: file name
  message  add a new task on the same queue: the owner's text, plus a pointer to the original
           task and its answer, so the agent reads them first. It keeps the executor of the original.
  start    move a parked task from the reserve folder to the queue, which runs it within a minute.
  create   write a new task (from a board card), in the queue or in the reserve.

Git runs under the queue's own lock (.git/ponte.lock, the file the queue's runner flocks), so the
panel and the runner never run git at the same time in the same clone.
"""
from __future__ import annotations

import fcntl
import json
import re
import subprocess
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import lib_delegations as dl
import lib_sessions

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
ID_RE = re.compile(r"^agy:([a-z0-9][a-z0-9_-]{0,31}):([A-Za-z0-9][A-Za-z0-9._-]{0,100})$")
RESERVE = "prontas"  # english-ok: the queue's reserve folder
READY_ID_RE = re.compile(r"^ready:([a-z0-9][a-z0-9_-]{0,31}):([A-Za-z0-9][A-Za-z0-9._-]{0,100})$")
EXECUTORS = ("go", "glm", "deepseek", "antigravity", "copilot", "browser-use")
FOLDER_RE = re.compile(r"^(?:~|/)[A-Za-z0-9 ._/@+-]{0,300}$")
MAX_TASK = 30000
DISCARDED_DIR = "descartadas"  # english-ok: folder name the owner asked for in the queue repo
MAX_MESSAGE = 8000
LOCK_WAIT_S = 30
ACTIONS = ("discard", "retry", "message")


class ActionError(Exception):
    pass


def actions_log(logs_dir: Path) -> Path:
    return Path(logs_dir) / "delegation-actions.jsonl"


def record(logs_dir: Path, entry: dict) -> None:
    """The panel's ledger of owner actions (one JSON line each)."""
    path = actions_log(logs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"v": 1, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **entry}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def resolve(repo: Path, item_id: str) -> tuple[str, Path, Path, str]:
    """agy:<machine>:<name> -> (machine, tasks dir, answers dir, name), only for a real task file."""
    m = ID_RE.match(item_id or "")
    if not m:
        raise ActionError(f"not an Antigravity task id: {item_id!r}")
    machine, name = m.group(1), m.group(2)
    for mach, tasks_dir, answers_dir in dl.agy_queues(Path(repo)):
        if mach == machine:
            if not (tasks_dir / f"{name}.md").is_file():
                raise ActionError(f"task file not found: {tasks_dir.name}/{name}.md")
            return machine, tasks_dir, answers_dir, name
    raise ActionError(f"no queue for machine {machine!r}")


def _git(repo: Path, *args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          timeout=timeout)


def _check(proc: subprocess.CompletedProcess, what: str) -> None:
    if proc.returncode != 0:
        detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()[-1:] or [""]
        raise ActionError(f"{what} failed: {detail[0]}")


class _QueueLock:
    def __init__(self, repo: Path) -> None:
        self.path = Path(repo) / ".git" / "ponte.lock"  # english-ok: the queue runner's lock file
        self.fh = None

    def __enter__(self):
        self.fh = self.path.open("a")
        deadline = time.time() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.time() > deadline:
                    self.fh.close()
                    raise ActionError("the queue is busy with git right now; try again in a minute")
                time.sleep(0.5)

    def __exit__(self, *exc) -> None:
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def _commit_and_push(repo: Path, message: str) -> dict:
    _check(_git(repo, "commit", "-q", "-m", message), "git commit")
    sha = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    pushed = _git(repo, "push", "-q").returncode == 0
    if not pushed:
        # someone pushed in between: replay on top once, then push again
        if _git(repo, "pull", "-q", "--rebase", "--autostash").returncode == 0:
            pushed = _git(repo, "push", "-q").returncode == 0
    # an unpushed commit is not lost: the queue runner pushes the clone's commits on its next round
    return {"commit": sha, "pushed": pushed}


def _is_running(answers_dir: Path, name: str) -> bool:
    status = dl._read_json(answers_dir / "_status.json")
    return any(isinstance(e, dict) and e.get(dl.ST_NAME) == name for e in status.get(dl.ST_RUNNING) or [])


def _next_number(repo: Path) -> int:
    top = 0
    for _mach, tasks_dir, _answers in dl.agy_queues(Path(repo)):
        reserve = tasks_dir.parent / tasks_dir.name.replace(dl.TASKS, RESERVE, 1)
        for f in [*tasks_dir.glob("*.md"), *reserve.glob("*.md")]:
            m = re.match(r"^(\d{1,6})-", f.name)
            if m:
                top = max(top, int(m.group(1)))
    return top + 1


def _header(spec: Path) -> list[str]:
    out = []
    for line in spec.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith((dl.HEADER_FOLDER, dl.HEADER_MODEL, dl.HEADER_EXECUTOR, dl.HEADER_TIME, dl.HEADER_ALLOW)):
            out.append(line)
            continue
        break
    return out


def run(repo: Path, item_id: str, action: str, text: str = "") -> dict:
    """Do one action; returns {"ok", "action", "id", "commit", "pushed", ...} or raises ActionError."""
    repo = Path(repo)
    if action not in ACTIONS:
        raise ActionError(f"unknown action {action!r}")
    if not (repo / ".git").exists():
        raise ActionError(f"{repo} is not a git clone of the queue")
    machine, tasks_dir, answers_dir, name = resolve(repo, item_id)
    if action == "message":
        text = (text or "").strip()
        if not text:
            raise ActionError("the message is empty")
        if len(text) > MAX_MESSAGE:
            raise ActionError(f"the message is longer than {MAX_MESSAGE} characters")
    with _QueueLock(repo):
        _check(_git(repo, "pull", "-q", "--rebase", "--autostash"), "git pull")
        machine, tasks_dir, answers_dir, name = resolve(repo, item_id)  # still there after pull
        if action == "discard":
            if _is_running(answers_dir, name):
                raise ActionError("the task is running; wait for it to finish before discarding")
            target_dir = repo / DISCARDED_DIR / tasks_dir.name
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"{name}.md"
            _check(_git(repo, "mv", str(tasks_dir / f"{name}.md"), str(target)), "git mv")
            out = _commit_and_push(repo, f"descartar {name} ({machine}) pelo painel")  # english-ok: queue's commit language
            out["moved_to"] = str(target.relative_to(repo))
        elif action == "retry":
            err = answers_dir / f"{name}{dl.ERROR_SUFFIX}"
            if not err.is_file():
                raise ActionError("the task has no error to retry")
            if _git(repo, "ls-files", "--error-unmatch", str(err)).returncode == 0:
                _check(_git(repo, "rm", "-q", str(err)), "git rm")
            else:
                err.unlink()
                return {"ok": True, "action": action, "id": item_id, "commit": None, "pushed": None}
            out = _commit_and_push(repo, f"tentar de novo {name} ({machine}) pelo painel")  # english-ok: queue's commit language
        else:
            new_name = f"{_next_number(repo):03d}-msg-{name}"[:100]
            spec = tasks_dir / f"{name}.md"
            answer_rel = f"{answers_dir.name}/{name}.md"
            # english-ok-begin: the task is read by the Portuguese-speaking agent of the owner's queue
            ref = lib_sessions.card_ref(spec.read_text(encoding="utf-8", errors="replace"))
            body = "\n".join(_header(spec) + [
                f"# Mensagem do Carlos sobre a tarefa {name}",
                "",
                *([f"Cart\u00e3o: {ref['board']}/{ref['id']}", ""] if ref else []),
                f"Antes de tudo, leia o pedido original ({tasks_dir.name}/{name}.md) e a resposta "
                f"anterior ({answer_rel}, se existir) no repositório da fila.",
                "",
                text,
                "",
            ])
            # english-ok-end
            new_spec = tasks_dir / f"{new_name}.md"
            new_spec.write_text(body, encoding="utf-8")
            _check(_git(repo, "add", str(new_spec)), "git add")
            out = _commit_and_push(repo, f"tarefa {new_name} (mensagem do painel)")  # english-ok: queue's commit language
            out["new_task"] = f"agy:{machine}:{new_name}"
    return {"ok": True, "action": action, "id": item_id, **out}


def _reserve(tasks_dir: Path) -> Path:
    return tasks_dir.parent / tasks_dir.name.replace(dl.TASKS, RESERVE, 1)


def _queue_of(repo: Path, machine: str) -> tuple[Path, Path]:
    for mach, tasks_dir, answers_dir in dl.agy_queues(repo):
        if mach == machine:
            return tasks_dir, answers_dir
    raise ActionError(f"no queue for machine {machine!r}")


def start(repo: Path, item_id: str) -> dict:
    """Parked task -> queue. The queue's runner picks it up on its next round."""
    m = READY_ID_RE.match(item_id or "")
    if not m:
        raise ActionError(f"not a parked task: {item_id!r}")
    machine, name = m.groups()
    repo = Path(repo)
    if not (repo / ".git").exists():
        raise ActionError(f"{repo} is not a git clone of the queue")
    with _QueueLock(repo):
        _check(_git(repo, "pull", "-q", "--rebase", "--autostash"), "git pull")
        tasks_dir, _answers = _queue_of(repo, machine)
        source, target = _reserve(tasks_dir) / f"{name}.md", tasks_dir / f"{name}.md"
        if not source.is_file():
            raise ActionError("this task is no longer parked: reload the list")
        if target.exists():
            raise ActionError("a task with this name is already in the queue")
        _check(_git(repo, "mv", str(source), str(target)), "git mv")
        out = _commit_and_push(repo, f"iniciar {name} ({machine}) pelo painel")  # english-ok: queue's commit language
    return {"ok": True, "action": "start", "id": item_id, "new_task": f"agy:{machine}:{name}", **out}


def undiscard(repo: Path, item_id: str) -> dict:
    """The way back from `discard`: the file returns to the queue, which may run it again."""
    m = ID_RE.match(item_id or "")
    if not m:
        raise ActionError(f"not a queue task: {item_id!r}")
    machine, name = m.groups()
    repo = Path(repo)
    with _QueueLock(repo):
        _check(_git(repo, "pull", "-q", "--rebase", "--autostash"), "git pull")
        tasks_dir, _answers = _queue_of(repo, machine)
        source, target = repo / DISCARDED_DIR / tasks_dir.name / f"{name}.md", tasks_dir / f"{name}.md"
        if target.exists():
            return {"ok": True, "action": "undiscard", "id": item_id, "commit": None, "pushed": None}
        if not source.is_file():
            raise ActionError("the discarded task file is gone")
        _check(_git(repo, "mv", str(source), str(target)), "git mv")
        out = _commit_and_push(repo, f"trazer de volta {name} ({machine}) pelo painel")  # english-ok: queue's commit language
    return {"ok": True, "action": "undiscard", "id": item_id, **out}


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:48].strip("-") or "task"


def create(repo: Path, machine: str, title: str, body: str, executor: str = "go", folder: str = "", card: str = "", park: bool = False) -> dict:
    """A new task file. `card` is `<board>/<card>`: the line that ties the dispatch to its card."""
    repo, title, body, folder = Path(repo), " ".join(title.split()), body.strip(), folder.strip()
    if executor not in EXECUTORS:
        raise ActionError(f"unknown executor {executor!r}")
    if not title or not body:
        raise ActionError("the task needs a title and a text")
    if len(body) > MAX_TASK:
        raise ActionError(f"the task is longer than {MAX_TASK} characters")
    if not FOLDER_RE.match(folder) or ".." in folder:
        raise ActionError("say in which folder the agent works, as a full path")
    if card and not lib_sessions.card_ref(f"card: {card}"):
        raise ActionError("invalid card")
    if not (repo / ".git").exists():
        raise ActionError(f"{repo} is not a git clone of the queue")
    with _QueueLock(repo):
        _check(_git(repo, "pull", "-q", "--rebase", "--autostash"), "git pull")
        tasks_dir, _answers = _queue_of(repo, machine)
        target_dir = _reserve(tasks_dir) if park else tasks_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        name = f"{_next_number(repo):03d}-{_slug(title)}"
        lines = [f"{dl.HEADER_FOLDER} {folder}", f"{dl.HEADER_EXECUTOR} {executor}", f"# {title}", ""]
        if card:
            lines += [f"Cart\u00e3o: {card}", ""]
        spec = target_dir / f"{name}.md"
        spec.write_text("\n".join([*lines, body, ""]), encoding="utf-8")
        _check(_git(repo, "add", str(spec)), "git add")
        out = _commit_and_push(repo, f"tarefa {name} ({machine}) pelo quadro do painel")  # english-ok: queue's commit language
    return {"ok": True, "action": "create", "id": f"{'ready' if park else 'agy'}:{machine}:{name}", **out}
