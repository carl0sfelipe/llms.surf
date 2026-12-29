#!/usr/bin/env python3
"""Deterministic silence detection for one running dispatch. No model call, one sample per run.

  silence-watch.py --pid PID --output FILE [--limit 300] [--state FILE] [--kill] [--client opencode]

A healthy dispatch always shows at least one of three signals:
  output   the live output file grew
  network  the process tree received bytes from the model
  tool     the model client has a child process (a command is running)
None of them for --limit seconds means the client waits for an answer that will never come: `stalled`.
Output alone is not enough: good runs stay quiet for over an hour while a long command runs.

Prints one JSON line: {state, silent_seconds, waiting_on, limit, killed}
  state  active | tool | silent | stalled | gone | unknown (signals unreadable: never killed)
--kill ends only the model client found inside the tree of PID, never PID itself, so the runner
can still record the failure. Exit: 0 ok, 3 stalled, 2 bad usage.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

QUIET_AFTER = 60  # seconds without a signal before `active` becomes `silent`


def process_table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, command name), zombies left out."""
    table = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "stat").read_text(errors="replace")
        except OSError:
            continue
        name = raw[raw.index("(") + 1:raw.rindex(")")]
        rest = raw[raw.rindex(")") + 2:].split()
        if rest[0] != "Z":
            table[int(entry.name)] = (int(rest[1]), name)
    return table


def descendants(table: dict[int, tuple[int, str]], root: int) -> list[int]:
    found, frontier = [], [root]
    while frontier:
        parent = frontier.pop()
        kids = [p for p, (pp, _) in table.items() if pp == parent]
        found += kids
        frontier += kids
    return found


def network_silence(pids: set[int]) -> float | None:
    """Seconds since the last byte any socket of these pids received. None: no socket or no `ss`."""
    try:
        text = subprocess.run(["ss", "-tnpiH"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    ages, mine = [], False
    for line in text.splitlines():
        if not line[:1].isspace():
            mine = any(int(p) in pids for p in re.findall(r"pid=(\d+)", line))
        elif mine:
            hit = re.search(r"\blastrcv:(\d+)", line)
            if hit:
                ages.append(int(hit.group(1)) / 1000)
    return min(ages) if ages else None


def read_state(path: Path | None) -> dict:
    try:
        doc = json.loads(path.read_text()) if path else {}
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def classify(now: float, limit: float, tool: bool, output_at: float | None,
             network_age: float | None, last_alive: float | None) -> tuple[str, float]:
    """(state, seconds of silence). Pure, so the rule itself is tested without processes."""
    if tool:
        return "tool", 0.0
    seen = [t for t in (output_at, last_alive) if t is not None]
    if network_age is not None:
        seen.append(now - network_age)
    if not seen:
        return "unknown", 0.0
    quiet = max(0.0, now - max(seen))
    if quiet >= limit:
        return "stalled", quiet
    return ("silent" if quiet >= QUIET_AFTER else "active"), quiet


def end_clients(clients: list[int], names: dict[int, str]) -> bool:
    """TERM, then KILL after 5s. The name is read again right before each signal (pid reuse)."""
    def alive(pid: int) -> bool:
        return process_table().get(pid, (0, ""))[1] == names[pid]
    for sig, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
        for pid in clients:
            if alive(pid):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        end = time.time() + wait
        while time.time() < end and any(alive(p) for p in clients):
            time.sleep(0.2)
    return not any(alive(p) for p in clients)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--limit", type=float, default=float(os.environ.get("DISPATCH_SILENT_LIMIT", 300)))
    ap.add_argument("--state", type=Path)
    ap.add_argument("--client", default="opencode", help="command name of the model client")
    ap.add_argument("--kill", action="store_true")
    args = ap.parse_args()

    now, table = time.time(), process_table()
    result = {"state": "gone", "silent_seconds": 0, "waiting_on": None,
              "limit": int(args.limit), "killed": False}
    if args.pid in table:
        tree = descendants(table, args.pid)
        clients = [p for p in tree if table[p][1] == args.client]
        if not clients:  # starting, finishing, or a client this rule does not know
            result["state"] = "unknown"
        else:
            tool = any(descendants(table, c) for c in clients)
            try:
                output_at = args.output.stat().st_mtime
            except OSError:
                output_at = None
            # a sample from another run of the same task must not count
            old = read_state(args.state)
            alive_at = old.get("last_alive") if old.get("client") == clients[0] else None
            network_age = network_silence(set(clients))
            state, quiet = classify(now, args.limit, tool, output_at, network_age, alive_at)
            result.update(state=state, silent_seconds=int(quiet), waiting_on="tool" if tool else "model")
            if args.state:
                tmp = args.state.with_name(args.state.name + f".{os.getpid()}")
                tmp.write_text(json.dumps({"client": clients[0], "last_alive": now - quiet}))
                tmp.replace(args.state)
            if state == "stalled" and args.kill:
                result["killed"] = end_clients(clients, {p: table[p][1] for p in clients})
    print(json.dumps(result))
    return 3 if result["state"] == "stalled" else 0


if __name__ == "__main__":
    sys.exit(main())
