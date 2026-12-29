"""lib_quota.py — real plan quotas, read from ai-usagebar, for the scheduler.

ai-usagebar (https://github.com/akitaonrails/ai-usagebar) already reads each plan with the
login or key it has, caches it, and backs off on 429. This module only turns its
`usage --json` report into the question the harness asks: can this provider work now?

Source, in order: ORACFIT_QUOTA_REPORT (a saved report, e.g. from a timer) or
`ai-usagebar usage --json` (ORACFIT_QUOTA_CMD replaces the command). No report means no
answer, never a guess: the caller falls back to what it knew before.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# usage-hub provider id -> ai-usagebar entry id
ENTRY_OF = {
    "claude": "anthropic",
    "openai": "openai",
    "codex": "openai",
    "zhipuai-coding-plan": "zai",
    "zai-coding-plan": "zai",
    "zai": "zai",
    "opencode-go": "opencode-go",
    "copilot": "copilot",
    "github-copilot": "copilot",
    "cursor": "cursor",
    "openrouter": "openrouter",
}
# Gauges that do not stop model calls when they run out.
SIDE_GAUGES = ("mcp", "extra usage", "code review", "chat", "completions", "on-demand")
MAX_REPORT_AGE = timedelta(minutes=30)
CMD_TIMEOUT_S = 12  # below the classifier's own limit, so a slow read fails open here
# A real reading needs no safety margin for estimate error, only room for the task in flight:
# stopping at 85% would leave paid quota unused every week.
WAIT_PCT = 97.0


@dataclass
class Window:
    label: str
    percent: float
    reset_at: datetime | None
    seconds: int | None = None


@dataclass
class Quota:
    entry: str
    windows: list[Window] = field(default_factory=list)
    resets_available: int | None = None
    reset_expiries: list[datetime] = field(default_factory=list)

    def worst(self, now: datetime) -> Window | None:
        """The fullest window. One whose reset time has passed is empty again."""
        live = [w for w in self.windows if w.reset_at is None or w.reset_at > now]
        return max(live, key=lambda w: w.percent, default=None)


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.replace("Z", "+00:00")
    if "." in text:  # nanoseconds: fromisoformat takes six digits
        head, _, tail = text.partition(".")
        digits = "".join(c for c in tail.split("+")[0].split("-")[0] if c.isdigit())
        text = f"{head}.{digits[:6].ljust(6, '0')}{tail[len(digits):]}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def load_report() -> dict | None:
    path = os.environ.get("ORACFIT_QUOTA_REPORT")
    if path:
        try:
            return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    cmd = shlex.split(os.environ.get("ORACFIT_QUOTA_CMD", "ai-usagebar usage --json"))
    if not cmd or not shutil.which(cmd[0]):
        return None
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=CMD_TIMEOUT_S, check=False)
        return json.loads(done.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def parse_quota(entry: dict, now: datetime) -> Quota | None:
    """None when the reading cannot be trusted now: failed, stale, or too old."""
    if entry.get("status") != "ready" or entry.get("stale"):
        return None
    fetched = parse_time(entry.get("fetched_at"))
    if fetched is None or now - fetched > MAX_REPORT_AGE:
        return None
    quota = Quota(entry=str(entry.get("id")))
    for metric in entry.get("metrics") or []:
        label, percent = str(metric.get("label", "")), metric.get("percent")
        if not isinstance(percent, (int, float)) or any(s in label.lower() for s in SIDE_GAUGES):
            continue
        quota.windows.append(Window(label, float(percent), parse_time(metric.get("reset_at")), metric.get("window_secs")))
    credits = entry.get("reset_credits")
    if isinstance(credits, dict):
        quota.resets_available = int(credits.get("available") or 0)
        quota.reset_expiries = sorted(
            t for t in (parse_time(c.get("expires_at")) for c in credits.get("credits") or []) if t)
    return quota


def quotas(report: dict | None, now: datetime | None = None) -> dict[str, Quota]:
    now = now or datetime.now(timezone.utc)
    out = {}
    for entry in (report or {}).get("entries") or []:
        parsed = parse_quota(entry, now) if isinstance(entry, dict) else None
        if parsed:
            out[parsed.entry] = parsed
    return out


def for_provider(provider: str, readings: dict[str, Quota]) -> Quota | None:
    return readings.get(ENTRY_OF.get(provider, ""))


def verdict(quota: Quota, now: datetime | None = None, wait_pct: float = WAIT_PCT) -> dict:
    """The usage-hub contract: use=0, wait=1, exhausted=4."""
    now = now or datetime.now(timezone.utc)
    worst = quota.worst(now)
    if worst is None:
        return {"action": "use", "exit": 0, "minutes_to_reset": None, "message": f"{quota.entry}: no open window"}
    minutes = max(1, round((worst.reset_at - now).total_seconds() / 60)) if worst.reset_at else None
    message = f"{quota.entry}: {worst.label} {worst.percent:.0f}% used"
    if worst.percent >= wait_pct and quota.resets_available:
        message += f"; {quota.resets_available} banked reset(s), see bin/quota-reset.py"
    if worst.percent >= 100:
        return {"action": "exhausted", "exit": 4, "minutes_to_reset": minutes, "message": message}
    if worst.percent >= wait_pct:
        return {"action": "wait", "exit": 1, "minutes_to_reset": minutes, "message": message}
    return {"action": "use", "exit": 0, "minutes_to_reset": None, "message": message}
