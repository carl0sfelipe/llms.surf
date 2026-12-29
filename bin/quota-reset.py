#!/usr/bin/env python3
"""quota-reset.py — list banked quota resets, and spend one, without opening the vendor's app.

  quota-reset.py list [--json]            what each account holds and when it expires
  quota-reset.py plan [--json]            what the rule below would do now; spends nothing
  quota-reset.py use PROVIDER [--kind weekly|5h] [--yes]
  quota-reset.py auto                     for a timer: spends only if the owner turned the rule on

A reset is spent once and cannot be undone. So `use` without --yes only shows what it would do,
and `auto` does nothing until ORACFIT_RESET_AUTO=1.

The rule (docs/quotas.md): spend a weekly reset when the week is nearly gone and the normal reset
is still more than a day away, or when the reset itself is about to expire and there is something
to give back. A 5-hour reset when the 5-hour window is full, or minutes before the reset expires if
the window was used at all; both only while the week still has room.

Providers: `zai` (GLM Coding Plan, ZAI_API_KEY) and `codex` (the Codex CLI's own login). Both use
undocumented endpoints that their official apps call. Credentials go only to their own vendor and
are never printed, logged or written.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_quota  # noqa: E402

ZAI_BASE = os.environ.get("ORACFIT_ZAI_BASE", "https://api.z.ai")
CODEX_BASE = os.environ.get("ORACFIT_CODEX_BASE", "https://chatgpt.com/backend-api/wham")
CHINA = timezone(timedelta(hours=8))  # Z.AI writes expiry as a China wall clock, with no offset
TIMEOUT_S = 15

NEARLY_GONE_PCT = 95
WORTH_GIVING_BACK_PCT = 50
FAR_FROM_RESET = timedelta(hours=24)
EXPIRES_SOON = timedelta(hours=12)
LAST_CALL = timedelta(minutes=10)
MIN_WEEK_LEFT_PCT = 10


class ResetError(Exception):
    pass


@dataclass
class Reset:
    provider: str
    kind: str  # "weekly" or "5h"; a weekly reset also refills the 5-hour window
    expires_at: datetime | None
    handle: dict  # what the vendor needs to spend it; never printed

    def public(self) -> dict:
        return {"provider": self.provider, "kind": self.kind,
                "expires_at": self.expires_at.isoformat() if self.expires_at else None}


def state_file() -> Path:
    base = os.environ.get("ORACFIT_RESET_STATE")
    return Path(base) if base else Path.home() / ".local" / "state" / "llms-surf" / "quota-resets.jsonl"


def request(url: str, headers: dict[str, str], body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers={
        **headers, "Accept": "application/json", "User-Agent": "llms-surf-quota-reset", **({"Content-Type": "application/json"} if data else {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            parsed = json.loads(resp.read(1 << 20))
    except urllib.error.HTTPError as exc:
        raise ResetError(f"HTTP {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise ResetError(f"no usable answer ({type(exc).__name__})") from None
    if not isinstance(parsed, dict):
        raise ResetError("unexpected answer")
    return parsed


# ── Z.AI ─────────────────────────────────────────────────────────────────────

ZAI_LISTS = {"weekly": ("weekResets", "WEEK"), "5h": ("fiveHourResets", "FIVE_HOUR")}


def zai_headers() -> dict[str, str]:
    key = os.environ.get("ZAI_API_KEY")
    if not key:
        raise ResetError("ZAI_API_KEY is not set")
    return {"Authorization": f"Bearer {key}"}


def zai_data(answer: dict) -> dict:
    if not answer.get("success") or answer.get("code") not in (0, 200):
        raise ResetError(f"refused (code {answer.get('code')})")
    return answer.get("data") or {}


def zai_list(now: datetime) -> list[Reset]:
    data = zai_data(request(f"{ZAI_BASE}/api/biz/customer-package-reset/list?targetType=PERSONAL", zai_headers()))
    out = []
    for kind, (field, _) in ZAI_LISTS.items():
        if not isinstance(data.get(field), list):
            raise ResetError(f"answer has no {field}")
        for row in data[field]:
            if row.get("available") is not True or not isinstance(row.get("recordId"), int):
                continue
            try:
                expires = datetime.strptime(str(row.get("expireTime")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CHINA)
            except ValueError:
                expires = None
            if expires is None or expires > now:
                out.append(Reset("zai", kind, expires, {"recordId": row["recordId"], "grantType": row.get("grantType")}))
    return out


def zai_use(reset: Reset, request_id: str) -> str:
    body = {"targetType": "PERSONAL", "resetType": ZAI_LISTS[reset.kind][1],
            "recordId": reset.handle["recordId"], "requestId": request_id}
    if reset.handle.get("grantType"):
        body["grantType"] = reset.handle["grantType"]
    zai_data(request(f"{ZAI_BASE}/api/biz/customer-package-reset/use", zai_headers(), body))
    return "reset"


# ── Codex ────────────────────────────────────────────────────────────────────

def codex_headers() -> dict[str, str]:
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"
    try:
        tokens = json.loads(path.read_text(encoding="utf-8")).get("tokens") or {}
    except (OSError, ValueError):
        tokens = {}
    if not tokens.get("access_token"):
        raise ResetError("no Codex login; run `codex login`")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    if tokens.get("account_id"):
        headers["ChatGPT-Account-ID"] = tokens["account_id"]
    return headers


def codex_list(now: datetime) -> list[Reset]:
    answer = request(f"{CODEX_BASE}/rate-limit-reset-credits", codex_headers())
    if not isinstance(answer.get("credits"), list):
        raise ResetError("answer has no credits")
    out = []
    for row in answer["credits"]:
        expires = lib_quota.parse_time(row.get("expires_at"))
        if row.get("status") == "available" and row.get("id") and (expires is None or expires > now):
            out.append(Reset("codex", "weekly", expires, {"id": row["id"]}))
    return out


def codex_use(reset: Reset, request_id: str) -> str:
    answer = request(f"{CODEX_BASE}/rate-limit-reset-credits/consume", codex_headers(),
                     {"redeem_request_id": request_id, "credit_id": reset.handle["id"]})
    code = str(answer.get("code"))
    if code not in ("reset", "already_redeemed"):
        raise ResetError(f"refused ({code})")
    return code


PROVIDERS = {"zai": (zai_list, zai_use), "codex": (codex_list, codex_use)}
ENTRY = {"zai": "zai", "codex": "openai"}


def soonest(resets: list[Reset]) -> Reset:
    return min(resets, key=lambda r: r.expires_at or datetime.max.replace(tzinfo=timezone.utc))


def list_all(now: datetime) -> tuple[list[Reset], dict[str, str]]:
    found, errors = [], {}
    for name, (lister, _) in PROVIDERS.items():
        try:
            found += lister(now)
        except ResetError as exc:
            errors[name] = str(exc)
    return found, errors


# ── the rule ─────────────────────────────────────────────────────────────────

def window(quota: lib_quota.Quota, weekly: bool, now: datetime) -> lib_quota.Window | None:
    size = 7 * 86400 if weekly else 5 * 3600
    for w in quota.windows:
        if w.seconds == size:
            return w if w.reset_at is None or w.reset_at > now else None
    return None


def should_use(reset: Reset, quota: lib_quota.Quota | None, now: datetime) -> tuple[bool, str]:
    if quota is None:
        return False, "no fresh quota reading"
    week, short = window(quota, True, now), window(quota, False, now)
    expiring = reset.expires_at is not None and reset.expires_at - now <= EXPIRES_SOON
    if reset.kind == "weekly":
        if week is None:
            return False, "no weekly reading"
        if week.percent >= NEARLY_GONE_PCT and (week.reset_at is None or week.reset_at - now > FAR_FROM_RESET):
            return True, f"week {week.percent:.0f}% used and its reset is more than a day away"
        if expiring and week.percent >= WORTH_GIVING_BACK_PCT:
            return True, f"the reset expires soon and the week is {week.percent:.0f}% used"
        return False, f"week {week.percent:.0f}% used"
    if short is None:
        return False, "no 5-hour reading"
    if week is not None and 100 - week.percent < MIN_WEEK_LEFT_PCT:
        return False, "the week is nearly gone, so a 5-hour reset would give little"
    if short.percent >= NEARLY_GONE_PCT:
        return True, f"5-hour window {short.percent:.0f}% used"
    if reset.expires_at is not None and reset.expires_at - now <= LAST_CALL and short.percent > 0:
        return True, f"the reset expires in minutes and gives back {short.percent:.0f}% of the 5-hour window"
    return False, f"5-hour window {short.percent:.0f}% used"


def plan(now: datetime) -> tuple[list[dict], dict[str, str], list[Reset]]:
    found, errors = list_all(now)
    readings = lib_quota.quotas(lib_quota.load_report(), now) if found else {}
    rows, chosen = [], []
    for name in PROVIDERS:
        mine = [r for r in found if r.provider == name]
        spent = False
        for kind in ("weekly", "5h"):
            same = [r for r in mine if r.kind == kind]
            if not same:
                continue
            reset = soonest(same)
            use, why = should_use(reset, readings.get(ENTRY[name]), now)
            use = use and not spent  # a weekly reset refills the 5-hour window too
            rows.append({**reset.public(), "held": len(same), "use": use, "why": why})
            if use:
                spent = True
                chosen.append(reset)
    return rows, errors, chosen


# ── spending ─────────────────────────────────────────────────────────────────

def record(**fields: object) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **fields}) + "\n")


def open_request(reset: Reset) -> str | None:
    """The request id of an attempt at this same reset whose outcome is unknown: retry with it, never with a new one."""
    try:
        rows = [json.loads(line) for line in state_file().read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    mine = [r for r in rows if (r.get("provider"), r.get("kind"), r.get("expires_at"))
            == (reset.provider, reset.kind, reset.public()["expires_at"])]
    return mine[-1]["request_id"] if mine and mine[-1].get("state") in ("sending", "unknown") else None


def spend(reset: Reset) -> str:
    request_id = open_request(reset) or str(uuid.uuid4())
    base = {**reset.public(), "request_id": request_id}
    record(state="sending", **base)  # before the call: a crash must not lose the id
    try:
        outcome = PROVIDERS[reset.provider][1](reset, request_id)
    except ResetError as exc:
        refused = str(exc).startswith("refused") or str(exc).startswith("HTTP 4")
        record(state="refused" if refused else "unknown", detail=str(exc), **base)
        raise
    record(state="used", detail=outcome, **base)
    return outcome


def show(rows: list[dict], errors: dict[str, str], as_json: bool) -> None:
    if as_json:
        print(json.dumps({"resets": rows, "errors": errors}, indent=1))
        return
    for row in rows:
        extra = f"  use now: {'yes' if row['use'] else 'no'} ({row['why']})" if "use" in row else ""
        print(f"{row['provider']:<6} {row['kind']:<7} expires {row['expires_at'] or 'unknown'}{extra}")
    if not rows:
        print("no banked resets")
    for name, why in errors.items():
        print(f"{name}: not read: {why}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quota-reset.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("list", "plan"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    sub.add_parser("auto")
    use = sub.add_parser("use")
    use.add_argument("provider", choices=sorted(PROVIDERS))
    use.add_argument("--kind", choices=("weekly", "5h"), default="weekly")
    use.add_argument("--yes", action="store_true", help="really spend it; without this, only show it")
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)

    if args.cmd == "list":
        found, errors = list_all(now)
        show([r.public() for r in found], errors, args.json)
        return 1 if len(errors) == len(PROVIDERS) else 0
    if args.cmd == "plan":
        rows, errors, _ = plan(now)
        show(rows, errors, args.json)
        return 1 if len(errors) == len(PROVIDERS) else 0
    try:
        if args.cmd == "auto":
            if os.environ.get("ORACFIT_RESET_AUTO") != "1":
                print("auto is off (ORACFIT_RESET_AUTO=1 turns it on)")
                return 0
            for reset in plan(now)[2]:
                print(f"{reset.provider} {reset.kind}: {spend(reset)}")
            return 0
        held = [r for r in PROVIDERS[args.provider][0](now) if r.kind == args.kind]
        if not held:
            print(f"{args.provider} has no {args.kind} reset to use")
            return 1
        reset = soonest(held)
        if not args.yes:
            print(f"would spend one {args.provider} {args.kind} reset (of {len(held)}); add --yes to do it")
            return 0
        print(f"{args.provider} {args.kind}: {spend(reset)}")
        return 0
    except ResetError as exc:
        print(f"quota-reset: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
