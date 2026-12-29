#!/usr/bin/env python3
"""lib_spec_library.py — spec libraries and the relay review gate (Milestone 2).

Three places a spec can live, each with a different level of trust:

  library/community/<id>.yaml        shipped in the repo, read-only, reviewed by PR
  .dispatch/library/local/<id>.*     the user's own live specs (gitignored)
  .dispatch/library/quarantine/<id>/ received through the relay, NEVER dispatchable
                                     until a human reviews the diff and the oracle

Approval records live in .dispatch/library/approvals/<id>.json and bind the
approved sha256. The dispatch gate (assert_dispatchable, called by
classify_auto.py) raises DispatchRefused for a spec under quarantine, or for a
spec that declares library_source: relay when its approval record is missing or
its bytes changed after approval. classify_auto.py turns that into exit 3.

Layout of a quarantine entry:
  quarantine/<id>/spec.<ext>     the decrypted spec, byte for byte as received
  quarantine/<id>/metadata.json  received_at, sender, sha256, status, review

Every spec loaded here goes through validate_blueprint (lib_spec_schema).

CLI (bin/spec-library.sh wraps this file): list, show, add, seal, receive,
review, approve, reject. One JSON log per command on stdout; errors on stderr.
Exit: 0 ok, 1 failure, 2 usage, 3 refused by the review gate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import lib_spec_relay as relay  # noqa: E402
from lib_spec_schema import (ID_PATTERN, SpecBlueprint, SpecError, load_spec,  # noqa: E402
                             parse_yaml_subset, validate_blueprint, wrap_markdown)

REPO_ROOT = SCRIPT_DIR.parent
COMMUNITY_DIR = REPO_ROOT / "library" / "community"
COMMUNITY, LOCAL, QUARANTINE = "community", "local", "quarantine"
RELAY = "relay"
SOURCES = (COMMUNITY, LOCAL, QUARANTINE)
SPEC_SUFFIXES = (".yaml", ".yml", ".json", ".md")
METADATA_FILE = "metadata.json"
QUARANTINED = "quarantined"
CHECK_ORACLE = SCRIPT_DIR / "check-oracle.py"
ORACLE_TIMEOUT_S = 120
ORACLE_OUTPUT_CHARS = 2000


class LibraryError(RuntimeError):
    """Typed library failure: unknown spec, invalid spec, inconsistent state."""


class ReviewRefused(LibraryError):
    """The review gate refused: approve without a successful review of the same bytes."""


class DispatchRefused(RuntimeError):
    """The dispatch gate refused a spec. `reason` is a stable machine-readable code."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class LibraryEntry:
    id: str
    source: str
    path: Path
    spec: SpecBlueprint


@dataclass(frozen=True)
class OracleCheck:
    exit_code: int
    ok: bool
    output: str


@dataclass(frozen=True)
class ReviewResult:
    spec_id: str
    sha256: str
    baseline: str
    diff: str
    oracle_exit: int
    oracle_ok: bool
    oracle_output: str
    metadata_path: str


# ---------------------------------------------------------------- paths and small helpers

def library_root(override: str | Path | None = None) -> Path:
    """<repo>/.dispatch/library unless overridden (tests, --library-dir)."""
    return Path(override).resolve() if override else REPO_ROOT / ".dispatch" / "library"


def local_dir(root: str | Path | None = None) -> Path:
    return library_root(root) / LOCAL


def quarantine_dir(root: str | Path | None = None) -> Path:
    return library_root(root) / QUARANTINE


def approvals_dir(root: str | Path | None = None) -> Path:
    return library_root(root) / "approvals"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def display(path: Path) -> str:
    """Repo-relative when inside the repo, absolute otherwise. Keeps logs free of machine paths."""
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def _require_id(spec_id: str) -> None:
    if not ID_PATTERN.match(spec_id):
        raise LibraryError(f"invalid spec id: {spec_id!r}")


# ---------------------------------------------------------------- loading

def _spec_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in SPEC_SUFFIXES)


def _entry(path: Path, source: str) -> LibraryEntry:
    try:
        blueprint = load_spec(path)
    except SpecError as exc:
        raise LibraryError(f"invalid spec in the {source} library ({display(path)}): {exc}") from exc
    return LibraryEntry(id=blueprint.id, source=source, path=path, spec=blueprint)


def _entries(paths: list[Path], source: str) -> list[LibraryEntry]:
    entries = [_entry(path, source) for path in paths]
    seen: dict[str, Path] = {}
    for entry in entries:
        if entry.id in seen:
            raise LibraryError(f"duplicate spec id '{entry.id}' in the {source} library: "
                               f"{display(seen[entry.id])} and {display(entry.path)}")
        seen[entry.id] = entry.path
    return entries


def game_entries() -> list[LibraryEntry]:
    return _entries(_spec_files(COMMUNITY_DIR / "game"), COMMUNITY)


def community_entries() -> list[LibraryEntry]:
    return _entries(_spec_files(COMMUNITY_DIR), COMMUNITY)


def local_entries(root: str | Path | None = None) -> list[LibraryEntry]:
    return _entries(_spec_files(local_dir(root)), LOCAL)


def _quarantine_entry(directory: Path) -> LibraryEntry:
    return _entry(_quarantine_spec_file(directory), QUARANTINE)


def _quarantine_spec_file(directory: Path) -> Path:
    files = [p for p in _spec_files(directory) if p.name != METADATA_FILE]
    if len(files) != 1:
        raise LibraryError(f"quarantine entry '{directory.name}' must hold exactly one spec file, has {len(files)}")
    return files[0]


def quarantine_entries(root: str | Path | None = None) -> list[LibraryEntry]:
    directory = quarantine_dir(root)
    if not directory.is_dir():
        return []
    return [_quarantine_entry(d) for d in sorted(p for p in directory.iterdir() if p.is_dir())]


def _find(spec_id: str, entries: list[LibraryEntry]) -> LibraryEntry | None:
    return next((entry for entry in entries if entry.id == spec_id), None)


# ---------------------------------------------------------------- public: library

def list_specs(source: str | None = None, root: str | Path | None = None) -> list[LibraryEntry]:
    if source == "game":
        return game_entries()
    """Every spec the library knows: community, local and quarantined. Sorted by id, then source."""
    if source is not None and source not in SOURCES:
        raise LibraryError(f"unknown source '{source}'; expected one of {SOURCES}")
    entries = community_entries() + local_entries(root) + quarantine_entries(root)
    if source is not None:
        entries = [entry for entry in entries if entry.source == source]
    return sorted(entries, key=lambda e: (e.id, SOURCES.index(e.source)))


def resolve(spec_id: str, root: str | Path | None = None) -> LibraryEntry:
    """The dispatchable spec with this id: local before community. Quarantine is never returned."""
    entry = _find(spec_id, local_entries(root)) or _find(spec_id, community_entries() + game_entries())
    if entry is None:
        raise LibraryError(f"unknown spec: {spec_id}")
    return entry


def get_spec(spec_id: str, root: str | Path | None = None) -> LibraryEntry:
    """Like resolve, but falls back to a quarantined spec so it can be inspected (show)."""
    entry = _find(spec_id, list_specs(None, root))
    if entry is None:
        raise LibraryError(f"unknown spec: {spec_id}")
    return entry


def _refuse_second_file(spec_id: str, dest: Path) -> None:
    """Two files with one id make the whole library unreadable: refuse before writing the second."""
    for suffix in SPEC_SUFFIXES:
        other = dest.with_name(f"{spec_id}{suffix}")
        if other != dest and other.exists():
            raise LibraryError(f"spec '{spec_id}' is already in the library as {other.name}: remove that file first")


def add_local(path: str | Path, root: str | Path | None = None) -> LibraryEntry:
    """Validate the spec at path and copy it into the local library. Refuses quarantined specs."""
    source = Path(path)
    if is_quarantine_path(source, root):
        raise ReviewRefused(f"'{source.name}' is in quarantine: received specs enter the local library "
                            f"only through review and approve")
    if not source.is_file():
        raise LibraryError(f"spec not found: {source}")
    try:
        blueprint = load_spec(source)
    except SpecError as exc:
        raise LibraryError(f"invalid spec ({source}): {exc}") from exc
    dest = local_dir(root) / f"{blueprint.id}{source.suffix.lower()}"
    _refuse_second_file(blueprint.id, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(source.read_bytes())
    return LibraryEntry(id=blueprint.id, source=LOCAL, path=dest, spec=blueprint)


# ---------------------------------------------------------------- public: relay intake

def _parse_spec_text(text: str, suffix: str, name: str) -> SpecBlueprint:
    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SpecError(f"invalid JSON: {exc}") from exc
        return validate_blueprint(data, source_path=name)
    if suffix in (".yaml", ".yml"):
        return validate_blueprint(parse_yaml_subset(text), source_path=name)
    with tempfile.TemporaryDirectory() as tmp:  # legacy markdown: the wrapper reads a file
        path = Path(tmp) / Path(name).name
        path.write_text(text, encoding="utf-8")
        return wrap_markdown(path)


def receive(bundle: bytes, passphrase: str, root: str | Path | None = None) -> tuple[LibraryEntry, dict[str, Any]]:
    """Open a bundle and write it into quarantine, the only place the relay writes. Writes nothing on failure."""
    text, header = relay.unpack(bundle, passphrase)
    suffix = Path(header.spec_name).suffix.lower()
    if suffix not in SPEC_SUFFIXES:
        suffix = ".yaml"
    name = header.spec_name or f"spec{suffix}"
    try:
        blueprint = _parse_spec_text(text, suffix, name)
    except SpecError as exc:
        raise LibraryError(f"received spec is invalid: {exc}") from exc
    directory = quarantine_dir(root) / blueprint.id
    if directory.exists():
        raise LibraryError(f"'{blueprint.id}' is already in quarantine: reject it before receiving it again")
    data = text.encode("utf-8")
    spec_file = directory / f"spec{suffix}"
    metadata = {
        "id": blueprint.id, "received_at": now_iso(), "sender": header.sender,
        "sha256": sha256_bytes(data), "status": QUARANTINED, "source": RELAY,
        "spec_file": spec_file.name, "spec_name": header.spec_name,
        "task_class": blueprint.task_class, "library_source": blueprint.library_source,
    }
    directory.mkdir(parents=True)
    spec_file.write_bytes(data)
    _write_json(directory / METADATA_FILE, metadata)
    return LibraryEntry(id=blueprint.id, source=QUARANTINE, path=spec_file, spec=blueprint), metadata


# ---------------------------------------------------------------- public: review gate

def _load_quarantine_entry(spec_id: str, root: str | Path | None = None) -> tuple[LibraryEntry, dict[str, Any]]:
    """Quarantine entry plus metadata, only when the bytes still hash to what was received.

    The sha256 is checked BEFORE the spec is parsed: bytes that changed after reception are
    refused without ever being interpreted.
    """
    _require_id(spec_id)
    directory = quarantine_dir(root) / spec_id
    if not directory.is_dir():
        raise LibraryError(f"spec '{spec_id}' is not in quarantine")
    meta_path = directory / METADATA_FILE
    if not meta_path.is_file():
        raise LibraryError(f"quarantine entry '{spec_id}' has no {METADATA_FILE}: reject it and receive it again")
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    spec_file = _quarantine_spec_file(directory)
    current = sha256_file(spec_file)
    if metadata.get("sha256") != current:
        raise LibraryError(f"quarantined spec '{spec_id}' changed since it was received "
                           f"(sha256 {current[:12]}, recorded {str(metadata.get('sha256'))[:12]}): "
                           f"reject it and receive it again")
    return _entry(spec_file, QUARANTINE), metadata


def spec_diff(quarantined: LibraryEntry, baseline: LibraryEntry | None) -> tuple[str, str]:
    """Unified diff (baseline -> quarantined) and the baseline source; 'new' when there is no baseline."""
    new_text = quarantined.path.read_text(encoding="utf-8")
    new_label = f"quarantine/{quarantined.id}/{quarantined.path.name}"
    if baseline is None:
        header = f"new spec: no local or community spec has id '{quarantined.id}'\n"
        body = "".join(difflib.unified_diff([], new_text.splitlines(keepends=True), "/dev/null", new_label))
        return header + body, "new"
    old_text = baseline.path.read_text(encoding="utf-8")
    body = "".join(difflib.unified_diff(old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                        display(baseline.path), new_label))
    return (body or f"no changes against the {baseline.source} spec\n"), baseline.source


def _one_line(command: str) -> str:
    """The same shell command on one line: check-oracle.py reads one, and must not judge only the first."""
    out = ""
    for line in (x.strip() for x in command.splitlines()):
        if not line or line.startswith("#"):
            continue
        if out.endswith("\\"):
            out = out[:-1]
        elif out and not re.search(r"(&&|\|\||\||[;{(]|\b(then|do|else))$", out):
            out += ";"
        out += (" " if out else "") + line
    return out


def run_oracle_check(entry: LibraryEntry, workdir: Path, timeout_s: float) -> OracleCheck:
    """bin/check-oracle.py on the spec's oracle against workdir. Exit 0 (fails for the right reason) is the only ok.

    This EXECUTES the received oracle command locally, in workdir, under a timeout. That is the
    point of the review gate: the oracle is verified on this machine before anything is approved.
    Run it on a throwaway checkout when the sender is not trusted.
    """
    command = entry.spec.oracle.command.strip()
    if entry.spec.oracle.kind != "shell":
        return OracleCheck(3, False, f"oracle kind '{entry.spec.oracle.kind}' cannot be checked locally")
    if not command:
        return OracleCheck(3, False, "spec has no oracle command: nothing to verify locally")
    with tempfile.TemporaryDirectory() as tmp:
        spec_md = Path(tmp) / f"{entry.id}.md"
        spec_md.write_text(f"# {entry.id}\n\n## Oracle\n\n- command: {_one_line(command)}\n", encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, str(CHECK_ORACLE), str(spec_md), str(workdir),
                                   "--quiet", "--timeout", str(int(timeout_s))],
                                  capture_output=True, text=True, errors="replace", check=False)
        except OSError as exc:
            raise LibraryError(f"cannot run check-oracle.py: {exc}") from exc
    output = "\n".join(line for line in (proc.stdout + proc.stderr).splitlines() if line.strip())
    return OracleCheck(proc.returncode, proc.returncode == 0, output[-ORACLE_OUTPUT_CHARS:])


def review(spec_id: str, root: str | Path | None = None, workdir: str | Path | None = None,
           oracle_timeout_s: float = ORACLE_TIMEOUT_S) -> ReviewResult:
    """Diff against the local/community spec, oracle check, and a record of both. approve() reads the record."""
    entry, metadata = _load_quarantine_entry(spec_id, root)
    baseline = _find(spec_id, local_entries(root)) or _find(spec_id, community_entries() + game_entries())
    diff, baseline_source = spec_diff(entry, baseline)
    check = run_oracle_check(entry, Path(workdir or ".").resolve(), oracle_timeout_s)
    metadata["review"] = {
        "sha256": metadata["sha256"], "reviewed_at": now_iso(), "baseline": baseline_source,
        "diff_lines": diff.count("\n"), "oracle_exit": check.exit_code, "oracle_ok": check.ok,
        "oracle_output": check.output,
    }
    meta_path = entry.path.parent / METADATA_FILE
    _write_json(meta_path, metadata)
    return ReviewResult(spec_id=spec_id, sha256=metadata["sha256"], baseline=baseline_source, diff=diff,
                        oracle_exit=check.exit_code, oracle_ok=check.ok, oracle_output=check.output,
                        metadata_path=display(meta_path))


def approve(spec_id: str, root: str | Path | None = None) -> LibraryEntry:
    """Move a reviewed spec from quarantine to the local library. Refused unless the last review passed on the same bytes."""
    entry, metadata = _load_quarantine_entry(spec_id, root)
    record = metadata.get("review") or {}
    if record.get("sha256") != metadata["sha256"]:
        raise ReviewRefused(f"approve refused: '{spec_id}' has no review of sha256 {metadata['sha256'][:12]}; "
                            f"run review first")
    if not record.get("oracle_ok"):
        raise ReviewRefused(f"approve refused: the review of '{spec_id}' did not pass the oracle check "
                            f"(exit {record.get('oracle_exit')}): {str(record.get('oracle_output', ''))[-200:]}")
    dest = local_dir(root) / f"{spec_id}{entry.path.suffix}"
    _refuse_second_file(spec_id, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(entry.path, dest)
    approval = {"id": spec_id, "sha256": metadata["sha256"], "approved_at": now_iso(),
                "sender": metadata.get("sender", ""), "received_at": metadata.get("received_at", ""),
                "file": display(dest), "review": record}
    _write_json(approvals_dir(root) / f"{spec_id}.json", approval)
    shutil.rmtree(entry.path.parent)
    return LibraryEntry(id=spec_id, source=LOCAL, path=dest, spec=entry.spec)


def reject(spec_id: str, root: str | Path | None = None) -> dict[str, Any]:
    """Delete a spec from quarantine. Works even when its bytes no longer match the metadata."""
    _require_id(spec_id)
    directory = quarantine_dir(root) / spec_id
    if not directory.is_dir():
        raise LibraryError(f"spec '{spec_id}' is not in quarantine")
    meta_path = directory / METADATA_FILE
    metadata = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {"id": spec_id}
    shutil.rmtree(directory)
    return metadata


# ---------------------------------------------------------------- public: dispatch gate

def is_quarantine_path(path: str | Path, root: str | Path | None = None) -> bool:
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    return resolved.is_relative_to(quarantine_dir(root).resolve())


def read_approval(spec_id: str, root: str | Path | None = None) -> dict[str, Any] | None:
    """The approval record, or None. An unreadable record counts as no record (fail closed)."""
    path = approvals_dir(root) / f"{spec_id}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def assert_dispatchable(path: str | Path, spec: SpecBlueprint, root: str | Path | None = None) -> None:
    """The dispatch gate: raises DispatchRefused for a quarantined path or an unapproved relay spec."""
    if is_quarantine_path(path, root):
        raise DispatchRefused("quarantined_spec", f"spec '{spec.id}' is in quarantine: received specs "
                                                 f"are dispatchable only after review and approve")
    if spec.library_source != RELAY:
        return
    record = read_approval(spec.id, root)
    if record is None:
        raise DispatchRefused("unapproved_relay_spec", f"spec '{spec.id}' declares library_source relay "
                                                        f"and has no approval record: receive, review and approve it first")
    current = sha256_file(Path(path))
    if record.get("sha256") != current:
        raise DispatchRefused("approved_spec_changed", f"spec '{spec.id}' changed after approval "
                                                        f"(sha256 {current[:12]}, approved {str(record.get('sha256'))[:12]}): "
                                                        f"receive and review it again, or set library_source to local to make it yours")


# ---------------------------------------------------------------- CLI

def _add_library_dir(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--library-dir", default=None, help="library root (default <repo>/.dispatch/library)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spec-library",
                                     description="Spec libraries, the encrypted relay and the review gate.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    list_p = sub.add_parser("list", help="community, local and quarantined specs")
    list_p.add_argument("--source", choices=(*SOURCES, "game"), default=None)
    _add_library_dir(list_p)
    show_p = sub.add_parser("show", help="one spec as JSON (a quarantined spec is readable, never dispatchable)")
    show_p.add_argument("spec_id")
    _add_library_dir(show_p)
    add_p = sub.add_parser("add", help="validate a spec file and copy it into the local library")
    add_p.add_argument("file")
    _add_library_dir(add_p)
    seal_p = sub.add_parser("seal", help="encrypt a spec into a bundle for any transport")
    seal_p.add_argument("file")
    seal_p.add_argument("--out", required=True, help="bundle file to write")
    seal_p.add_argument("--passphrase-file", default=None, help="file holding the passphrase (prompted when absent)")
    seal_p.add_argument("--sender", default="", help="label the receiver will see")
    seal_p.add_argument("--iterations", type=int, default=relay.DEFAULT_ITERATIONS)
    receive_p = sub.add_parser("receive", help="open a bundle into quarantine (not dispatchable until approved)")
    receive_p.add_argument("bundle")
    receive_p.add_argument("--passphrase-file", default=None, help="file holding the passphrase (prompted when absent)")
    _add_library_dir(receive_p)
    review_p = sub.add_parser("review", help="diff against the local/community spec plus the local oracle check")
    review_p.add_argument("spec_id")
    review_p.add_argument("--workdir", default=".", help="where the oracle runs (the project the spec targets)")
    review_p.add_argument("--oracle-timeout", type=float, default=ORACLE_TIMEOUT_S)
    _add_library_dir(review_p)
    approve_p = sub.add_parser("approve", help="move a reviewed spec into the local library")
    approve_p.add_argument("spec_id")
    _add_library_dir(approve_p)
    reject_p = sub.add_parser("reject", help="delete a spec from quarantine")
    reject_p.add_argument("spec_id")
    _add_library_dir(reject_p)
    return parser


def _summary(entry: LibraryEntry, status: str = "") -> dict[str, Any]:
    row = {"id": entry.id, "source": entry.source, "task_class": entry.spec.task_class,
           "library_source": entry.spec.library_source, "path": display(entry.path)}
    if status:
        row["status"] = status
    return row


def cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    rows = [_summary(entry, QUARANTINED if entry.source == QUARANTINE else "")
            for entry in list_specs(args.source, args.library_dir)]
    return {"event": "spec_library_list", "count": len(rows), "specs": rows}


def cmd_show(args: argparse.Namespace) -> dict[str, Any]:
    entry = get_spec(args.spec_id, args.library_dir)
    row = _summary(entry, QUARANTINED if entry.source == QUARANTINE else "")
    if entry.source == QUARANTINE:
        row["dispatchable"] = False
    return {"event": "spec_library_show", **row, "spec": entry.spec.to_dict()}


def cmd_add(args: argparse.Namespace) -> dict[str, Any]:
    entry = add_local(args.file, args.library_dir)
    return {"event": "spec_local_added", **_summary(entry)}


def cmd_seal(args: argparse.Namespace) -> dict[str, Any]:
    spec_path = Path(args.file)
    try:
        blueprint = load_spec(spec_path)  # fail at the sender, not at the receiver
    except SpecError as exc:
        raise LibraryError(f"refusing to seal an invalid spec: {exc}") from exc
    passphrase = relay.read_passphrase(args.passphrase_file, confirm=True)
    bundle = relay.seal(spec_path, passphrase, args.sender, args.iterations)
    Path(args.out).write_bytes(bundle)
    return {"event": "spec_sealed", "out": args.out, "spec_id": blueprint.id, "sha256": sha256_file(spec_path),
            "sender": args.sender, "iterations": args.iterations, "bytes": len(bundle)}


def cmd_receive(args: argparse.Namespace) -> dict[str, Any]:
    bundle_path = Path(args.bundle)
    if not bundle_path.is_file():
        raise LibraryError(f"bundle not found: {args.bundle}")
    passphrase = relay.read_passphrase(args.passphrase_file)
    entry, metadata = receive(bundle_path.read_bytes(), passphrase, args.library_dir)
    return {"event": "spec_received", **_summary(entry, QUARANTINED), "sender": metadata["sender"],
            "sha256": metadata["sha256"], "received_at": metadata["received_at"], "next": f"review {entry.id}"}


def cmd_review(args: argparse.Namespace) -> dict[str, Any]:
    result = review(args.spec_id, args.library_dir, args.workdir, args.oracle_timeout)
    sys.stderr.write(result.diff if result.diff.endswith("\n") else result.diff + "\n")
    next_step = f"approve {result.spec_id}" if result.oracle_ok else f"reject {result.spec_id} or ask the sender to fix it"
    return {"event": "spec_review", **asdict(result), "next": next_step}


def cmd_approve(args: argparse.Namespace) -> dict[str, Any]:
    entry = approve(args.spec_id, args.library_dir)
    return {"event": "spec_approved", **_summary(entry), "sha256": sha256_file(entry.path)}


def cmd_reject(args: argparse.Namespace) -> dict[str, Any]:
    metadata = reject(args.spec_id, args.library_dir)
    return {"event": "spec_rejected", "id": args.spec_id, "sender": metadata.get("sender", ""),
            "sha256": metadata.get("sha256", "")}


COMMANDS = {"list": cmd_list, "show": cmd_show, "add": cmd_add, "seal": cmd_seal, "receive": cmd_receive,
            "review": cmd_review, "approve": cmd_approve, "reject": cmd_reject}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        out = COMMANDS[args.cmd](args)
    except (relay.RelayError, LibraryError, SpecError, ValueError, OSError) as exc:
        print(json.dumps({"event": "spec_library_error", "command": args.cmd, "error_type": type(exc).__name__,
                          "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 3 if isinstance(exc, ReviewRefused) else 1
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def port_failures(previous, migration, evidence, target):
    """Compare a frozen inventory to a fresh target run supplied by the runner."""
    failures = []
    if not previous or not target:
        return ["empty baseline or target"]
    for key in previous:
        row = migration.get(key, {})
        status = row.get("status", "missing")
        if status == "retired":
            if not all(str(row.get(k) or "").strip() for k in ("owner_decision", "reference")):
                failures.append(f"{key}: retirement requires owner decision and reference")
            continue
        if status not in ("kept", "replaced"):
            failures.append(f"{key}: missing")
            continue
        proof = evidence.get(row.get("proof"), {})
        if (not row.get("proof") or proof.get("target") != target or
                key not in proof.get("covers", []) or proof.get("ran") is not True or
                type(proof.get("exit")) is not int or proof["exit"] != 0):
            failures.append(f"{key}: failed or absent target proof")
    return failures
