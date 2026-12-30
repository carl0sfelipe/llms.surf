#!/usr/bin/env python3
"""keep-going.py - why a job stopped, and which stopped jobs a sweep may start again.

  keep-going.py run --id ID --title T [--provider P] [--approved] [--cwd D] [--log F]
                   [--resume-command JSON_ARGV] [--done-check JSON_ARGV] -- CMD ARGS...
  keep-going.py adopt (the same options) --reason quota|interrupted|error -- CMD ARGS...
  keep-going.py list [--json]
  keep-going.py sweep [--dry-run] [--json]
  keep-going.py hold ID [--why TEXT]      and: release ID
  keep-going.py ask ID "QUESTION"         and: answer ID
  keep-going.py forget ID

A dispatch that ran out of quota at night is not a failure and not a question: it is work
waiting for a clock. `run` starts a job under its lock and records why it stopped; `sweep`
(every 15 minutes, see bin/keep-going-install.sh) starts again only what the rules in
docs/keep-going.md allow: approved, the provider's real quota (bin/lib_quota.py), one start per
provider, four a day, and never the same job twice.

A job is one JSON file, mode 600, in ~/.local/state/llms-surf/jobs/ (ORACFIT_JOBS_DIR);
latest.json there holds the last sweep. `run` exits with the command's own exit code;
2 means the tool itself could not do what was asked.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Callable, IO, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_quota  # noqa: E402

TOOL = Path(__file__).resolve()
LATEST = "latest.json"
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
RESUMABLE = ("quota", "interrupted", "error")
OWNER_STATES = ("held", "waiting_owner")
QUOTA_MESSAGE = re.compile(
    r"hit your\b.*?\blimit\b|usage limit reached|limit will reset|quota exceeded|resource_exhausted"
    r"|insufficient_quota|\b429\b", re.IGNORECASE)
DAY_STARTS = 4
DAY = timedelta(hours=24)
SHORT_RUN = timedelta(seconds=90)
ERROR_RETRY = timedelta(minutes=10)
NO_READING_WAIT = timedelta(hours=5)
RUNNER_GRACE = timedelta(minutes=5)
LOCK_WAIT_S = 10.0
LOCK_POLL_S = 0.05
LAUNCH_TIMEOUT_S = 30
STOP_GRACE_S = 5
TAIL_LINES = 40
LINE_CAP = 2000


class ToolError(Exception):
    """What was asked cannot be done; the message is for the owner and the exit code is 2."""


class StoppedBySignal(Exception):
    """The runner received a termination signal while its command ran."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


# time and places


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def when(text: str | None) -> datetime | None:
    return lib_quota.parse_time(text)


def jobs_dir() -> Path:
    base = os.environ.get("ORACFIT_JOBS_DIR")
    return Path(base).expanduser() if base else Path.home() / ".local" / "state" / "llms-surf" / "jobs"


def data_path(job_id: str) -> Path:
    return jobs_dir() / f"{job_id}.json"


def lock_path(job_id: str) -> Path:
    """The job's lock: held by whoever runs it, taken briefly by a sweep that starts it."""
    return jobs_dir() / f"{job_id}.lock"


def file_lock(job_id: str) -> Path:
    """The lock of the job file, so that a hold is not overwritten by the run that ends."""
    return jobs_dir() / f"{job_id}.json.lock"


def check_id(job_id: str) -> str:
    if not ID_PATTERN.match(job_id) or f"{job_id}.json" == LATEST:
        raise ToolError(f"{job_id!r} is not a job id: letters, digits, dot, dash and underscore")
    return job_id


def known_id(job_id: str) -> str:
    """check_id() for a verb that needs the job's file: an unknown id leaves no lock file behind."""
    check_id(job_id)
    if not data_path(job_id).exists():
        raise ToolError(f"{job_id}: unknown job")
    return job_id


# locks and files


@contextmanager
def exclusive(path: Path, wait_s: float = 0.0) -> Iterator[bool]:
    """Yield True while holding an exclusive lock on `path` (created mode 600); yield False at
    once when the lock cannot be had within `wait_s` seconds."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.fstat(fd).st_mode & 0o077:
            os.fchmod(fd, 0o600)
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(LOCK_POLL_S)
        yield True
    finally:
        os.close(fd)


@contextmanager
def held_lock(path: Path, wait_s: float) -> Iterator[None]:
    """exclusive() for a caller that must have the lock: a lock that stays busy is a tool error."""
    with exclusive(path, wait_s) as held:
        if not held:
            raise ToolError(f"{path.name} stayed busy for {wait_s:.0f}s")
        yield


def private(handle: IO[bytes]) -> None:
    """A log or lock file created with wider permissions is closed to its owner."""
    fd = handle.fileno()
    if os.fstat(fd).st_mode & 0o077:
        os.fchmod(fd, 0o600)


def write_json(path: Path, data: object) -> None:
    """Replace `path` with `data` atomically, mode 600: a reader never sees half a file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# the job file


@dataclass
class Job:
    """One job file: what runs, and everything the tool knows about how it went."""

    id: str
    title: str
    provider: str
    cwd: str
    command: list[str]
    resume_command: list[str]
    log: str
    approved: bool
    done_check: list[str] | None = None
    state: str = "running"
    reason: str = ""
    detail: str = ""
    question: str = ""
    pid: int | None = None
    pid_start: str = ""
    child: int | None = None
    child_start: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    exit_code: int | None = None
    error_signature: str = ""
    retry_at: str | None = None
    resumes: list[str] = field(default_factory=list)
    short_runs: int = 0
    errors_in_a_row: int = 0

    def save(self) -> None:
        write_json(data_path(self.id), asdict(self))

    def resumable(self) -> bool:
        return self.state == "stopped" and self.reason in RESUMABLE

    def finished_ok(self) -> bool:
        return self.exit_code == 0 and self.reason == ""

    def stopped_state(self) -> str:
        """Where a stop leaves the job: `stopped`, or `attention` when the counters say so."""
        return "attention" if self.short_runs >= 2 or self.errors_in_a_row >= 2 else "stopped"

    def starts_lately(self, at: datetime) -> int:
        return sum(1 for text in self.resumes if (started := when(text)) and at - started < DAY)

    def stopped_at(self) -> datetime:
        return when(self.ended_at) or when(self.started_at) or datetime.min.replace(tzinfo=timezone.utc)

    @classmethod
    def load(cls, job_id: str) -> Job | None:
        return cls.from_dict(read_json(data_path(job_id)), job_id)

    @classmethod
    def from_dict(cls, data: object, job_id: str = "") -> Job | None:
        """None when this is not a job file. A field that is null keeps its default."""
        if not isinstance(data, dict) or not isinstance(data.get("command"), list):
            return None
        job = cls(id=str(data.get("id") or job_id), title="", provider="", cwd="", command=[],
                  resume_command=[], log="", approved=False)
        for name in job.__dataclass_fields__:
            value = data.get(name)
            if value is not None:
                setattr(job, name, value)
        return job


def load_jobs() -> list[Job]:
    """Every readable job file, in id order. A broken one is skipped: it never stops the others."""
    directory = jobs_dir()
    paths = sorted(directory.glob("*.json")) if directory.is_dir() else []
    return [job for job in (Job.from_dict(read_json(path), path.stem) for path in paths if path.name != LATEST) if job]


def modify(job_id: str, edit: Callable[[Job], None]) -> Job:
    """Read the job file under its lock, let `edit` change it, write it back."""
    with held_lock(file_lock(job_id), LOCK_WAIT_S):
        job = Job.load(job_id)
        if job is None:
            raise ToolError(f"{job_id}: unknown job")
        edit(job)
        job.save()
        return job


def change(job: Job, edit: Callable[[Job], None]) -> None:
    """Apply `edit` to the job and to its file. A file that vanished meanwhile is not an error."""
    edit(job)
    with suppress(ToolError):
        modify(job.id, edit)


def job_from_args(args: argparse.Namespace) -> Job:
    """A new job from the options of `run` and `adopt`, before anything is written."""
    job_id = check_id(args.id)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise ToolError("which command? put it after --")
    cwd = os.path.abspath(args.cwd)
    if not os.path.isdir(cwd):
        raise ToolError(f"{cwd} is not a folder")
    return Job(id=job_id, title=args.title, provider=args.provider, cwd=cwd, command=command,
               resume_command=argv_list(args.resume_command, "--resume-command") or command,
               log=os.path.abspath(args.log) if args.log else str(jobs_dir() / f"{job_id}.log"),
               approved=args.approved, done_check=argv_list(args.done_check, "--done-check"))


def argv_list(text: str, flag: str) -> list[str] | None:
    """A JSON argv from the command line; None when the option was not given."""
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ToolError(f"{flag} wants a JSON list of strings")
    return value


# the process behind a job


def pid_start(pid: int) -> str:
    """Boot id and start time of `pid`: a pid reused by another process does not match.
    Empty for a process that ended and was not collected yet."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        fields = stat[stat.rindex(")") + 1:].split()
        return "" if fields[0] == "Z" else f"{boot} {fields[19]}"
    except (OSError, ValueError, IndexError):  # no /proc: the start time as ps prints it
        done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, check=False)
        return done.stdout.strip()


def process_alive(pid: int, start: str) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # it exists; it is somebody else's
    return not start or pid_start(pid) == start


def command_alive(job: Job) -> bool:
    """The command can outlive a runner that was killed: starting the job then would run it twice."""
    return job.child is not None and process_alive(job.child, job.child_start)


def stop_group(child: subprocess.Popen) -> int:
    """End the command and everything it started (it leads its own session); return its exit code."""
    for signum in (signal.SIGTERM, signal.SIGKILL):
        with suppress(ProcessLookupError):
            os.killpg(child.pid, signum)
        with suppress(subprocess.TimeoutExpired):
            child.wait(STOP_GRACE_S)
    return child.wait()


def note_child(job: Job, pid: int) -> None:
    job.child, job.child_start = pid, pid_start(pid)


def arm_signals() -> None:
    """A termination signal kills the command and records the job as interrupted, not as a failure."""
    def stop(signum: int, _frame: object) -> None:
        raise StoppedBySignal(signum)
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        signal.signal(getattr(signal, name), stop)


# running a command


class Tail:
    """The last lines a command wrote: where a quota message is looked for."""

    def __init__(self, size: int) -> None:
        self.lines: deque[str] = deque(maxlen=size)
        self.pending = b""

    def feed(self, chunk: bytes) -> None:
        self.pending += chunk
        if b"\n" not in self.pending and len(self.pending) > LINE_CAP:  # a line that never ends
            self.lines.append(self.pending[:LINE_CAP].decode("utf-8", "replace"))
            self.pending = b""
            return
        *lines, self.pending = self.pending.split(b"\n")
        self.lines += (line[:LINE_CAP].decode("utf-8", "replace").rstrip("\r") for line in lines)


def pump(source: IO[bytes], sinks: list[IO[bytes]]) -> Tail:
    """Copy everything `source` gives to every sink and to a Tail. A sink that closed is dropped."""
    tail = Tail(TAIL_LINES)
    live = list(sinks)
    while chunk := os.read(source.fileno(), 1 << 16):
        tail.feed(chunk)
        for sink in live[:]:
            try:
                sink.write(chunk)
                sink.flush()
            except BrokenPipeError:
                live.remove(sink)
                os.dup2(os.open(os.devnull, os.O_WRONLY), sink.fileno())  # the interpreter flushes at exit
    tail.feed(b"\n")
    return tail


def done_check_failure(job: Job, log: IO[bytes]) -> int | None:
    """Exit code of a failing done_check, its output copied to the log; None when it passes."""
    try:
        done = subprocess.run(job.done_check, cwd=job.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               check=False)
    except OSError as exc:
        done = subprocess.CompletedProcess(job.done_check, 127, f"{job.done_check[0]}: {exc.strerror}\n".encode())
    if done.stdout:
        log.write(done.stdout)
    return done.returncode or None


def quota_line(lines: list[str]) -> str | None:
    return next((line for line in reversed(lines) if QUOTA_MESSAGE.search(line)), None)


def last_line(lines: list[str]) -> str:
    return next((line for line in reversed(lines) if line.strip()), "")


def exit_text(code: int) -> str:
    return f"exit {code}" if code >= 0 else f"signal {-code}"


def outcome(code: int, lines: list[str], check: int | None, signum: int | None) -> tuple[str, str, str]:
    """Why a run ended: (reason, detail, signature). See docs/keep-going.md, "Why it stopped"."""
    if signum is not None:
        return "interrupted", f"stopped by signal {signum}", ""
    if code == 0:
        if check is None:
            return "", "", ""
        failure = f"done_check failed (exit {check})"
        return "error", failure, failure
    line = quota_line(lines)
    if code == 75 or line is not None:
        return "quota", line or exit_text(code), ""
    last = last_line(lines)
    return "error", f"{exit_text(code)}: {last}", f"{exit_text(code)}: {re.sub(r'[0-9]+', '', last)}"


def apply_outcome(job: Job, reason: str, detail: str, signature: str, code: int, at: datetime) -> None:
    """Record how a run ended. A job the owner holds, or that waits for an answer, keeps that state."""
    short = reason in ("quota", "error") and at - (when(job.started_at) or at) < SHORT_RUN
    job.short_runs = job.short_runs + 1 if short else 0
    repeated = reason == "error" and short and job.error_signature == signature
    job.errors_in_a_row = job.errors_in_a_row + 1 if repeated else (1 if reason == "error" else 0)
    job.exit_code, job.ended_at, job.error_signature, job.reason = code, stamp(at), signature, reason
    job.pid, job.pid_start, job.child, job.child_start = None, "", None, ""
    if job.state in OWNER_STATES:
        return
    job.detail, job.state = "" if reason == "" else detail, "done" if reason == "" else job.stopped_state()


def execute(job: Job, argv: list[str]) -> int:
    """Run `argv` for the job, copy its output to the log and to stdout, record why it ended, and
    return its exit code. The caller holds the job lock."""
    try:
        log = open(job.log, "ab")
    except OSError as exc:
        raise ToolError(f"{job.id}: cannot open the log {job.log}: {exc.strerror}") from None
    with log:
        private(log)
        at = now()
        log.write(f"\n--- keep-going: {job.id} started {stamp(at)}\n".encode())
        signum, lines = None, []
        try:
            child = subprocess.Popen(argv, cwd=job.cwd, stdin=None, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        except OSError as exc:
            child, code, lines = None, 127, [f"{argv[0]}: {exc.strerror}"]
        if child is not None:
            sinks = [log, sys.stdout.buffer] if sys.stdout else [log]
            try:
                change(job, partial(note_child, pid=child.pid))
                lines = list(pump(child.stdout, sinks).lines)
                code = child.wait()
            except StoppedBySignal as exc:
                signum, code = exc.signum, stop_group(child)
            except BaseException:
                stop_group(child)
                raise
        check = done_check_failure(job, log) if code == 0 and job.done_check else None
        reason, detail, signature = outcome(code, lines, check, signum)
        final = modify(job.id, lambda current: apply_outcome(current, reason, detail, signature, code, now()))
        print(f"keep-going: {job.id} {final.state}{f'/{final.reason}' if final.reason else ''} {final.detail}"
              .rstrip(), file=sys.stderr)
        return 128 - code if code < 0 else code


# the sweep


def row(job: Job, why: str) -> dict:
    return {"id": job.id, "title": job.title, "why": why}


def interrupt(job: Job, why: str, at: datetime) -> None:
    """A running job whose process is gone. A job the owner holds meanwhile is left alone."""
    if job.state != "running":
        return
    job.state, job.reason, job.detail, job.ended_at = "stopped", "interrupted", why, stamp(at)
    job.pid, job.pid_start, job.child, job.child_start = None, "", None, ""


def vanished(job: Job, at: datetime) -> str | None:
    """Why a `running` job is not running after all; None while it is."""
    if command_alive(job):
        return None
    if job.pid is None:
        started = when(job.started_at)
        if started is not None and at - started < RUNNER_GRACE:
            return None
        return "the resumed run never started"
    return None if process_alive(job.pid, job.pid_start) else "its process is gone"


def reconcile(jobs: list[Job], at: datetime, write: bool) -> tuple[list[Job], list[str]]:
    """Running jobs whose process is gone become `interrupted`. Returns the ones still running."""
    running, notes = [], []
    for job in jobs:
        if job.state != "running":
            continue
        why = vanished(job, at)
        if why is None:
            running.append(job)
            continue
        notes.append(f"{job.id}: {why}")
        if write:
            change(job, partial(interrupt, why=why, at=at))
        else:
            interrupt(job, why, at)
    return running, notes


def reading(job: Job, readings: dict, at: datetime) -> tuple[bool, str]:
    """(may start, why): the provider's real quota decides. With no reading, a quota stop waits for
    retry_at or five hours; other stops may go."""
    quota = lib_quota.for_provider(job.provider, readings)
    if quota is not None:
        verdict = lib_quota.verdict(quota, at)
        return verdict["action"] == "use", verdict["message"]
    until = when(job.retry_at) or (when(job.ended_at) + NO_READING_WAIT if job.ended_at else None)
    if job.reason == "quota" and until is not None and at < until:
        return False, f"no quota reading; waiting until {stamp(until)}"
    return True, "no quota reading"


def limit_reached(job: Job, why: str) -> None:
    job.state, job.detail = "attention", why


def mark_started(job: Job, at: datetime) -> None:
    """The job is started: from here on only its runner may change how it went."""
    if not job.resumable() or not job.approved:
        raise ToolError(f"{job.id}: taken or changed by someone else")
    if command_alive(job):  # held while its command outlived the runner, then released
        raise ToolError(f"{job.id}: its command is still running")
    job.state, job.reason, job.detail, job.question = "running", "", "", ""
    # error_signature stays: it is how the next run tells a repeated error from a new one
    job.pid, job.pid_start, job.exit_code, job.ended_at = None, "", None, None
    job.started_at = stamp(at)
    job.resumes.append(stamp(at))


def via_systemd(job: Job) -> bool:
    """Hand the runner to the user's systemd. False when that is not available."""
    settings = {"PYTHONDONTWRITEBYTECODE": "1", "PATH": os.environ.get("PATH", ""),
                "ORACFIT_JOBS_DIR": str(jobs_dir())}
    cmd = ["systemd-run", "--user", "--collect", "--quiet", "--description", f"keep going: {job.title}",
           *(f"--setenv={key}={value}" for key, value in settings.items()),
           "--", sys.executable, str(TOOL), "resume", job.id]
    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, check=False,
                              timeout=LAUNCH_TIMEOUT_S)
        return done.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def launch(job: Job) -> None:
    """Start the runner of `job` detached: under systemd when it works, else in a new session, so
    that the service which ran the sweep cannot take the run down with it."""
    if os.environ.get("ORACFIT_KEEP_GOING_LAUNCHER") != "session" and via_systemd(job):
        return
    try:
        log = open(job.log, "ab")
    except OSError as exc:
        raise ToolError(f"{job.id}: cannot open the log {job.log}: {exc.strerror}") from None
    with log:
        private(log)
        subprocess.Popen([sys.executable, str(TOOL), "resume", job.id], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)


def start(job: Job, at: datetime) -> bool:
    """Mark the job started under its lock and launch its runner. False when someone was first."""
    with exclusive(lock_path(job.id)) as held:
        if not held:
            return False
        try:
            current = modify(job.id, partial(mark_started, at=at))
            launch(current)
        except ToolError:
            return False
        return True


def running_why(job: Job) -> str:
    if command_alive(job):
        return f"pid {job.child}, since {job.started_at}"
    return f"pid {job.pid}, since {job.started_at}" if job.pid else f"starting since {job.started_at}"


def sweep(dry_run: bool) -> tuple[dict, list[str]]:
    """One pass over the jobs: what runs, what needs the owner, and what may start again.
    Returns the report and the notes for the person reading the journal."""
    at = now()
    jobs = load_jobs()
    running, notes = reconcile(jobs, at, write=not dry_run)
    readings = lib_quota.quotas(lib_quota.load_report(), at)
    report = {"resumed": [], "waiting_quota": [], "running": [row(job, running_why(job)) for job in running],
              "needs_owner": [], "attention": [], "held": [], "not_approved": [],
              "paused": (jobs_dir() / "PAUSE").exists()}
    candidates = []
    for job in jobs:
        if job.state == "waiting_owner":
            report["needs_owner"].append(row(job, job.question))
        elif job.state == "attention":
            report["attention"].append(row(job, job.detail))
        elif job.state == "held":
            report["held"].append(row(job, job.detail))
        elif job.resumable():
            candidates.append(job)
    busy = {job.provider for job in running}
    started: set[str] = set()
    for job in sorted(candidates, key=Job.stopped_at):
        if not job.approved:
            report["not_approved"].append(row(job, "not approved"))
        elif report["paused"]:
            notes.append(f"{job.id}: PAUSE is set")
        elif job.starts_lately(at) >= DAY_STARTS:
            why = f"{DAY_STARTS} starts in 24 hours"
            if not dry_run:
                change(job, partial(limit_reached, why=why))
            report["attention"].append(row(job, why))
        elif job.reason == "error" and at - (when(job.ended_at) or at) < ERROR_RETRY:
            minutes = ERROR_RETRY.total_seconds() / 60
            notes.append(f"{job.id}: an error is tried again {minutes:.0f} minutes after it stopped")
        elif job.provider in busy:
            notes.append(f"{job.id}: {job.provider or 'its provider'} already has a job running")
        elif job.provider in started:
            notes.append(f"{job.id}: {job.provider or 'its provider'} already started in this sweep")
        else:
            may, why = reading(job, readings, at)
            if not may:
                report["waiting_quota"].append(row(job, why))
            elif dry_run or start(job, at):
                started.add(job.provider)
                report["resumed"].append(row(job, why))
            else:
                notes.append(f"{job.id}: taken by another sweep")
    previous = read_json(jobs_dir() / LATEST)
    before = [item.get("id") for item in previous.get("needs_owner", [])] if isinstance(previous, dict) else []
    report["needs_owner_changed"] = [item["id"] for item in report["needs_owner"]] != before
    if not dry_run:
        write_json(jobs_dir() / LATEST, report)
    return report, notes


LABELS = {"resumed": "resumed", "waiting_quota": "waits for quota", "needs_owner": "needs an answer",
          "attention": "needs attention", "held": "held", "not_approved": "not approved"}


def show(report: dict, notes: list[str]) -> None:
    print(f"keep-going: {len(report['running'])} running, {len(report['resumed'])} resumed, "
          f"{len(report['waiting_quota'])} waiting for quota, {len(report['needs_owner'])} need an answer, "
          f"{len(report['attention'])} need attention, {len(report['held'])} held")
    for name in LABELS:
        for item in report[name]:
            print(f"  {LABELS[name]:<18}{item['id']}  {item['why']}")
    for note in notes:
        print(f"  {note}")
    if report["paused"]:
        print("  PAUSE is set: nothing starts until it is removed")
    if report["needs_owner_changed"]:
        print("  the jobs that need an answer changed since the last sweep")


# commands


def take_over(job: Job) -> None:
    """The runner of a sweep: the job was marked started and waits for its process."""
    if job.state != "running" or job.pid is not None:
        raise ToolError(f"{job.id}: no longer waiting to start")
    job.pid, job.pid_start, job.started_at = os.getpid(), pid_start(os.getpid()), stamp(now())


def say(text: str) -> None:
    print(f"keep-going: {text}", file=sys.stderr)


def cmd_run(args: argparse.Namespace) -> int:
    job = job_from_args(args)
    arm_signals()
    with exclusive(lock_path(job.id)) as held:
        if not held:
            raise ToolError(f"{job.id}: already running; wait for it, or forget it")
        before = Job.load(job.id)
        if before is not None and command_alive(before):
            raise ToolError(f"{job.id}: its command is still running (pid {before.child})")
        job.pid, job.pid_start, job.started_at = os.getpid(), pid_start(os.getpid()), stamp(now())
        job.save()
        return execute(job, job.command)


def cmd_adopt(args: argparse.Namespace) -> int:
    job = job_from_args(args)
    job.state, job.reason, job.ended_at = "stopped", args.reason, stamp(now())
    with held_lock(file_lock(job.id), LOCK_WAIT_S):
        if data_path(job.id).exists():
            raise ToolError(f"{job.id}: already known; forget it first")
        job.save()
    say(f"{job.id} adopted as stopped/{job.reason}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    job_id = known_id(args.id)
    arm_signals()
    with held_lock(lock_path(job_id), LOCK_WAIT_S):
        job = modify(job_id, take_over)
        return execute(job, job.resume_command)


def cmd_list(args: argparse.Namespace) -> int:
    jobs = load_jobs()
    if args.json:
        print(json.dumps([asdict(job) for job in jobs], indent=2))
        return 0
    if not jobs:
        print("no jobs")
    for job in jobs:
        state = f"{job.state}/{job.reason}" if job.reason else job.state
        print(f"{job.id:<24}{state:<20}{job.title}  {job.detail or job.question}")
    return 0


def cmd_sweep(args: argparse.Namespace) -> int:
    report, notes = sweep(args.dry_run)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        show(report, notes)
    return 0


def hold(job: Job, why: str) -> None:
    job.state, job.detail = "held", why


def release(job: Job) -> None:
    """The hold is over: the job is what it was before."""
    job.question, job.detail = "", ""
    if job.finished_ok():
        job.state, job.reason = "done", ""
        return
    job.state = job.stopped_state()
    if job.reason not in RESUMABLE:
        job.reason = "interrupted"


def answer(job: Job) -> None:
    """The owner answered: stopped/interrupted, resumable whatever stopped it before."""
    job.question, job.detail = "", ""
    if job.finished_ok():
        job.state, job.reason = "done", ""
        return
    job.state, job.reason = "stopped", "interrupted"


def ask(job: Job, question: str) -> None:
    job.state, job.question = "waiting_owner", question


def cmd_hold(args: argparse.Namespace) -> int:
    modify(known_id(args.id), partial(hold, why=args.why))
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    modify(known_id(args.id), release)
    return 0


def cmd_answer(args: argparse.Namespace) -> int:
    modify(known_id(args.id), answer)
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    modify(known_id(args.id), partial(ask, question=args.question))
    return 0


def cmd_forget(args: argparse.Namespace) -> int:
    job_id = known_id(args.id)
    with exclusive(lock_path(job_id)) as held:
        if not held:
            raise ToolError(f"{job_id}: running; hold it or wait for it")
        with held_lock(file_lock(job_id), LOCK_WAIT_S):
            if not data_path(job_id).exists():
                raise ToolError(f"{job_id}: unknown job")
            job = Job.load(job_id)
            if job is not None and command_alive(job):
                raise ToolError(f"{job_id}: its command is still running (pid {job.child})")
            data_path(job_id).unlink()
    say(f"{job_id} forgotten")
    return 0


HANDLERS = {"run": cmd_run, "adopt": cmd_adopt, "list": cmd_list, "sweep": cmd_sweep, "hold": cmd_hold,
            "release": cmd_release, "ask": cmd_ask, "answer": cmd_answer, "forget": cmd_forget}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="keep-going", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="VERB")
    for name, text in (("run", "start a job now and record why it stopped"),
                       ("adopt", "take in a job that stopped before the tool knew it")):
        sub = verbs.add_parser(name, help=text, description=text)
        sub.add_argument("--id", required=True, help="letters, digits, dot, dash and underscore")
        sub.add_argument("--title", required=True)
        sub.add_argument("--provider", default="", help="a lib_quota provider; none means no quota reading")
        sub.add_argument("--approved", action="store_true", help="a sweep may start it again")
        sub.add_argument("--cwd", default=".", help="where the command runs (default: here)")
        sub.add_argument("--log", help="where the output goes (default: JOBS_DIR/ID.log)")
        sub.add_argument("--resume-command", help="JSON argv a sweep runs (default: the command)")
        sub.add_argument("--done-check", help="JSON argv that must pass after exit 0")
        if name == "adopt":
            sub.add_argument("--reason", required=True, choices=RESUMABLE, help="why it stopped")
        sub.add_argument("command", nargs=argparse.REMAINDER, metavar="CMD", help="-- CMD ARGS...")
    sub = verbs.add_parser("list", help="every job and why it stopped")
    sub.add_argument("--json", action="store_true")
    sub = verbs.add_parser("sweep", help="start again what may start again")
    sub.add_argument("--dry-run", action="store_true", help="say what would start; change nothing")
    sub.add_argument("--json", action="store_true")
    sub = verbs.add_parser("hold", help="the owner pauses it: never started, never nagged about")
    sub.add_argument("id")
    sub.add_argument("--why", default="held by the owner")
    sub = verbs.add_parser("release", help="the hold is over: the job is what it was")
    sub.add_argument("id")
    sub = verbs.add_parser("answer", help="the owner answered: stopped/interrupted, resumable again")
    sub.add_argument("id")
    sub = verbs.add_parser("ask", help="it needs an answer before it goes on")
    sub.add_argument("id")
    sub.add_argument("question")
    sub = verbs.add_parser("forget", help="drop the job file; never a running job")
    sub.add_argument("id")
    return parser


def resume_args(argv: list[str]) -> argparse.Namespace:
    """`resume ID` is typed by nobody: a sweep starts it, so the help does not list it."""
    parser = argparse.ArgumentParser(prog="keep-going resume")
    parser.add_argument("id")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ["resume"]:
            return cmd_resume(resume_args(argv[1:]))
        args = build_parser().parse_args(argv)
        return HANDLERS[args.verb](args)
    except ToolError as exc:
        say(str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
