#!/usr/bin/env python3
"""session-report.py — show the agents of this machine in a panel that runs on another one.

    session-report.py --panel https://panel.example [--token-file FILE] [--every 10] [--quotas] [--marks-to DIR] [--once]

Reads the opencode sessions of this machine (bin/lib_sessions.py, read-only) and sends the ones that
changed to POST /api/agent/session of the panel: title, state, the last events, the plan. That is how
an agent started by hand or by a loose service, outside the queue, shows up in Dispatches. Nothing
else is read, unless --quotas is given: then what the plans measured on this machine have left goes too,
once a minute (percentages, reset hours and balances; bin/lib_quota_relay.py). Keys in tool output are
replaced by [key], and the token is never printed.

--marks-to brings something back: what the owner changed on the boards of that panel, one file per board in
DIR, written only when it changes. It is how a board that also lives elsewhere learns of it.

The token is the panel's password: ORACFIT_GUI_TOKEN or --token-file (default
~/.config/llms-surf/panel-token, mode 600). It only travels over https, or http inside this machine
or a private network.

ORACFIT_MACHINE names this machine in the panel (default: the host name).

As a service (~/.config/systemd/user/llms-surf-sessions.service):

    [Unit]
    Description=Agent sessions of this machine -> llms.surf panel
    [Service]
    ExecStart=%h/llms.surf/bin/session-report.py --panel https://panel.example
    Restart=always
    RestartSec=30
    [Install]
    WantedBy=default.target

Exit: 0 = --once and everything was accepted, 1 = --once and something was not, 3 = usage.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_quota_relay  # noqa: E402
import lib_sessions as ls  # noqa: E402

HEARTBEAT_S = 120
QUOTAS_S = 60
MARKS_S = 60
MARKS_MAX = 20_000_000
BOARD_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
EVENTS = 120
PRIVATE_EXTRA = ipaddress.ip_network("100.64.0.0/10")  # carrier-grade NAT range, used by Tailscale


def safe_panel(url: str) -> bool:
    """https anywhere; plain http only where the password does not cross the internet."""
    parts = urlparse(url)
    if parts.scheme == "https" and parts.hostname:
        return True
    if parts.scheme != "http" or not parts.hostname:
        return False
    if parts.hostname == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(parts.hostname)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or (ip.version == 4 and ip in PRIVATE_EXTRA)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # a redirect must not carry the token to another host
        return None


def post(panel: str, token: str, body: dict) -> tuple[bool, str]:
    req = urllib.request.Request(panel.rstrip("/") + "/api/agent/session", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}", "User-Agent": "llms-surf-sessions"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as res:
            return res.status == 200, f"HTTP {res.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}: {exc.read(200).decode('utf-8', 'replace')}"
    except (urllib.error.URLError, OSError) as exc:
        return False, str(getattr(exc, "reason", exc))


def fetch_marks(panel: str, token: str, folder: Path) -> tuple[bool, str]:
    req = urllib.request.Request(panel.rstrip("/") + "/api/gui/board/marks", headers={"Authorization": f"Bearer {token}", "User-Agent": "llms-surf-sessions"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=20) as res:
            boards = json.loads(res.read(MARKS_MAX)).get("boards") or []
        folder.mkdir(parents=True, exist_ok=True)
        for board in boards:
            if not BOARD_NAME.match(str(board.get("board"))):
                continue
            path = folder / f"{board['board']}.json"
            text = json.dumps(board, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
            if not (path.is_file() and path.read_text(encoding="utf-8") == text):
                tmp = path.with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, path)
        return True, f"{len(boards)} boards"
    except (urllib.error.URLError, OSError, ValueError, AttributeError, TypeError) as exc:
        return False, str(getattr(exc, "reason", exc))


def round_once(panel: str, token: str, sent: dict[str, str]) -> tuple[int, int]:
    """Send every session whose content changed since the last accepted send. Returns (sent, refused)."""
    found = ls.local_sessions()
    if found["error"]:
        print(f"cannot read sessions: {found['error']}", file=sys.stderr)
    good = bad = 0
    for item in found["items"]:
        mark = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()
        if sent.get(item["session_id"]) == mark:
            continue
        line = ls.local_timeline(item["session_id"], EVENTS)
        if line is None:
            continue
        ok, why = post(panel, token, {"machine": item["machine"], "item": item, "events": line["events"], "plan": line["now"]["plan"],
                                      "request": line["request"], "truncated": line["truncated"]})
        if ok:
            sent[item["session_id"]] = mark
            good += 1
        else:
            bad += 1
            print(f"not accepted: {why}", file=sys.stderr)
            break  # the panel is out: try again next round, do not hammer it
    return good, bad


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--panel", required=True)
    ap.add_argument("--token-file", type=Path, default=Path("~/.config/llms-surf/panel-token"))
    ap.add_argument("--every", type=int, default=10, help="seconds between rounds")
    ap.add_argument("--quotas", action="store_true", help="also send what the plans measured here have left")
    ap.add_argument("--marks-to", type=Path, help="folder for what the owner changed on the panel's boards")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    if not safe_panel(a.panel):
        print("ERROR: --panel must be https (http only for this machine or a private network)", file=sys.stderr)
        return 3
    token = os.environ.get("ORACFIT_GUI_TOKEN") or ""
    if not token:
        try:
            token = a.token_file.expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(f"ERROR: no token: set ORACFIT_GUI_TOKEN or write {a.token_file} ({type(exc).__name__})", file=sys.stderr)
            return 3
    sent: dict[str, str] = {}
    last_beat = last_quotas = last_marks = 0.0
    while True:
        good, bad = round_once(a.panel, token, sent)
        if not good and not bad and time.time() - last_beat > HEARTBEAT_S or a.once and not good and not bad:
            ok, why = post(a.panel, token, {"machine": ls.machine_name()})
            bad += not ok
            if not ok:
                print(f"not accepted: {why}", file=sys.stderr)
        if not bad:
            last_beat = time.time()
        if a.quotas and not bad and time.time() - last_quotas > QUOTAS_S:
            try:
                ok, why = post(a.panel, token, {"machine": ls.machine_name(), "quotas": lib_quota_relay.report()})
            except Exception as exc:  # noqa: BLE001 — a meter that breaks must not stop the sessions
                ok, why = False, f"{type(exc).__name__}: {exc}"
            last_quotas = time.time()
            if not ok:
                print(f"quotas not accepted: {why}", file=sys.stderr)
                bad += a.once
        if a.marks_to and time.time() - last_marks > MARKS_S:
            ok, why = fetch_marks(a.panel, token, a.marks_to.expanduser())
            last_marks = time.time()
            if not ok:
                print(f"marks not read: {why}", file=sys.stderr)
                bad += a.once
        if a.once:
            print(f"{good} sent, {bad} refused")
            return 1 if bad else 0
        time.sleep(max(2, a.every) if not bad else 60)


if __name__ == "__main__":
    sys.exit(main())
