#!/usr/bin/env python3
"""queue-pull.py DIR — bring a copy of the queue up to date, for a panel on a machine that runs no tasks.

Fast-forward only, never writes to the remote. Git gives every file the hour of the download, which
would make a task of last month look like one that ended now, so each file gets the hour of the commit
that last changed it: all of them the first time, the changed ones afterwards. Needs a full clone.

Exit: 0 = up to date, 1 = could not pull (what is there stays), 3 = usage.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

STAMP = "llms-surf-dated"  # inside .git: the commit up to which the files have their hour


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=off", "-C", str(repo), *args], capture_output=True, text=True, timeout=120, check=True).stdout


def commit_hours(repo: Path, since: str) -> dict[str, int]:
    """path -> hour of its newest commit in `since..HEAD` (the whole history when `since` is empty)."""
    out: dict[str, int] = {}
    when = 0
    for part in git(repo, "log", "-m", "--first-parent", "--format=%x01%ct", "--name-only", "-z", f"{since}..HEAD" if since else "HEAD").split("\0"):
        for piece in part.split("\n"):
            if piece.startswith("\x01"):
                when = int(piece[1:])
            elif piece:
                out.setdefault(piece, when)
    return out


def main() -> int:
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / ".git").is_dir():
        print(__doc__, file=sys.stderr)
        return 3
    repo = Path(sys.argv[1])
    stamp = repo / ".git" / STAMP
    try:
        git(repo, "pull", "-q", "--ff-only")
        failed = ""
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        failed = (getattr(exc, "stderr", "") or type(exc).__name__).strip().splitlines()[-1:] or ["error"]
    head = git(repo, "rev-parse", "HEAD").strip()
    done = stamp.read_text().strip() if stamp.is_file() else ""
    if done != head:
        try:
            hours = commit_hours(repo, done)
        except subprocess.CalledProcessError:  # the marked commit is gone: date everything again
            hours = commit_hours(repo, "")
        for name, when in hours.items():
            path = repo / name
            if path.is_file() and not path.is_symlink():
                os.utime(path, (when, when))
        stamp.write_text(head)
    if failed:
        print(f"queue-pull: could not pull: {failed[0]}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
