#!/usr/bin/env python3
"""Cache lab: the same specs and files, stacked in different orders.

A provider with a prefix cache bills the start of a request at a fraction of
the price when it already saw that start. So the ORDER of the context decides
the bill. This tool takes one skill, some files and some specs, builds the
requests of a real run (every spec, every attempt) in each order, and says how
much of the input was cached.

  python3 bin/cache_lab.py --skill S.md --file a.py --spec one.md --spec two.md
  python3 bin/cache_lab.py ... --live --max-usd 0.05     # DEEPSEEK_API_KEY

Without --live nothing is sent: the result is a PREDICTION, from the rules the
provider documents (https://api-docs.deepseek.com/guides/kv_cache):
  * a prefix is saved at the end of the input and at the end of the answer of
    each request, and a later request must contain all of it to hit;
  * when two requests share a start, that start is saved as well, so only the
    THIRD one hits it.
The provider also saves at fixed intervals of a size it does not say; the
prediction leaves that out, so real hits can be higher. With --live the numbers
are the ones the API bills, and they are the only ones to publish.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
import uuid
from os.path import commonprefix
from pathlib import Path
from typing import Callable

URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
# Dollars per million tokens, off-peak: https://api-docs.deepseek.com/quick_start/pricing
PRICE_HIT, PRICE_MISS, PRICE_OUT = 0.003, 0.15, 0.60
# The price doubles at peak hours; the spending limit assumes it always does.
PEAK = 2
CHARS_PER_TOKEN = 3.6
# A shared start smaller than this is not worth a saved prefix.
MIN_SHARED_CHARS = 400
FEEDBACK = "The oracle failed on attempt {n}. Fix only what it says:\nAssertionError: expected 3, got 2 (case {n})"

Message = dict[str, str]


def say(role: str, text: str) -> Message:
    return {"role": role, "content": text}


def spec_first(skill: str, files: str, spec: str, attempt: int, talk: list[Message]) -> list[Message]:
    """Today's dispatcher: the spec opens, the shared part comes after it, and
    the feedback of the attempts is composed into one new message."""
    past = "\n\n".join(FEEDBACK.format(n=n) for n in range(1, attempt))
    return [say("user", "\n\n".join(part for part in (spec, skill, files, past) if part))]


def volatile_head(skill: str, files: str, spec: str, attempt: int, talk: list[Message]) -> list[Message]:
    """A good order spoiled by one counter at the top."""
    past = "\n\n".join(FEEDBACK.format(n=n) for n in range(1, attempt))
    return [say("system", f"Attempt {attempt}\n\n{skill}\n\n{files}"), say("user", f"{spec}\n\n{past}".strip())]


def stable_first(skill: str, files: str, spec: str, attempt: int, talk: list[Message]) -> list[Message]:
    """What never changes first; a new attempt is still a new message."""
    past = "\n\n".join(FEEDBACK.format(n=n) for n in range(1, attempt))
    return [say("system", f"{skill}\n\n{files}"), say("user", f"{spec}\n\n{past}".strip())]


def append_only(skill: str, files: str, spec: str, attempt: int, talk: list[Message]) -> list[Message]:
    """Stable first, and the talk only grows: the answer goes back byte by
    byte and the feedback is the last message."""
    if attempt == 1:
        return [say("system", f"{skill}\n\n{files}"), say("user", spec)]
    return [*talk, say("user", FEEDBACK.format(n=attempt - 1))]


ORDERS: dict[str, Callable[..., list[Message]]] = {
    "spec-first": spec_first, "volatile-head": volatile_head, "stable-first": stable_first, "append-only": append_only,
}


def flat(messages: list[Message]) -> str:
    """The request as one text, the way a prefix cache sees it."""
    return "".join(f"<{message['role']}>{message['content']}" for message in messages)


class Predictor:
    """The documented rules of the cache, over plain text."""

    def __init__(self) -> None:
        self.saved: set[str] = set()
        self.seen: list[str] = []

    def __call__(self, messages: list[Message]) -> tuple[str, dict[str, int]]:
        text = flat(messages)
        hit = max((len(unit) for unit in self.saved if text.startswith(unit)), default=0)
        for other in self.seen:
            shared = commonprefix([text, other])
            if len(shared) >= MIN_SHARED_CHARS:
                self.saved.add(shared)
        answer = f"answer {len(self.seen)}: " + "x" * 400
        self.saved |= {text, f"{text}<assistant>{answer}"}
        self.seen.append(text)
        tokens = round(len(text) / CHARS_PER_TOKEN)
        cached = round(hit / CHARS_PER_TOKEN)
        return answer, {"hit": cached, "miss": tokens - cached, "out": round(len(answer) / CHARS_PER_TOKEN)}


class Budget(Exception):
    """The next call could pass the limit."""


class Live:
    """The real API, with a limit in dollars checked before each call."""

    def __init__(self, key: str, max_usd: float, max_tokens: int, pause: float) -> None:
        self._key, self.max_usd, self.max_tokens, self.pause, self.spent = key, max_usd, max_tokens, pause, 0.0

    def __call__(self, messages: list[Message]) -> tuple[str, dict[str, int]]:
        # One token is never shorter than one byte, so this is a true ceiling.
        size = len(flat(messages).encode())
        worst = PEAK * (size * PRICE_MISS + self.max_tokens * PRICE_OUT) / 1e6
        if self.spent + worst > self.max_usd:
            raise Budget(f"stopped at ${self.spent:.4f}: the next call could pass ${self.max_usd:.2f}")
        body = {"model": MODEL, "thinking": {"type": "disabled"}, "max_tokens": self.max_tokens, "messages": messages}
        request = urllib.request.Request(URL, json.dumps(body).encode(), {
            "Authorization": f"Bearer {self._key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=120) as response:
            reply = json.load(response)
        usage = {"hit": int(reply["usage"]["prompt_cache_hit_tokens"]),
                 "miss": int(reply["usage"]["prompt_cache_miss_tokens"]), "out": int(reply["usage"]["completion_tokens"])}
        self.spent += PEAK * dollars(usage)
        # The provider says that saving a prefix takes seconds.
        time.sleep(self.pause)
        return reply["choices"][0]["message"]["content"], usage


def dollars(usage: dict[str, int]) -> float:
    """Off-peak, so that two runs at different hours can be compared."""
    return (usage["hit"] * PRICE_HIT + usage["miss"] * PRICE_MISS + usage["out"] * PRICE_OUT) / 1e6


def run(order: str, skill: str, files: str, specs: list[str], attempts: int, send: Callable, mark: str) -> dict:
    """Every spec and every attempt, in one order. `mark` opens the context, so
    one order cannot use what another one left in the cache."""
    total, calls = {"hit": 0, "miss": 0, "out": 0}, []
    for spec in specs:
        talk: list[Message] = []
        for attempt in range(1, attempts + 1):
            talk = ORDERS[order](skill, files, spec, attempt, talk)
            sent = [{**talk[0], "content": f"{mark}\n{talk[0]['content']}"}, *talk[1:]]
            answer, usage = send(sent)
            calls.append(usage)
            for name in total:
                total[name] += usage[name]
            talk = [*talk, say("assistant", answer)]
    read = total["hit"] + total["miss"]
    return {"order": order, "calls": calls, **total, "hit_rate": total["hit"] / read if read else 0.0, "usd": dollars(total)}


def table(results: list[dict], live: bool) -> str:
    base = results[0]["usd"]
    lines = [f"{'MEASURED (billed by the API)' if live else 'PREDICTION (nothing was sent)'}",
             f"{'order':15}{'input':>10}{'cached':>9}{'usd':>11}{'against ' + results[0]['order']:>22}"]
    for item in results:
        lines.append(f"{item['order']:15}{item['hit'] + item['miss']:>10}{item['hit_rate']:>9.0%}{item['usd']:>11.5f}"
                     f"{(item['usd'] / base - 1 if base else 0):>+22.0%}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skill", type=Path, required=True)
    parser.add_argument("--file", type=Path, action="append", default=[])
    parser.add_argument("--spec", type=Path, action="append", required=True)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--order", action="append", choices=list(ORDERS))
    parser.add_argument("--live", action="store_true", help="call the API and pay for it")
    parser.add_argument("--max-usd", type=float, default=0.05)
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--pause", type=float, default=4.0)
    parser.add_argument("--json", type=Path, help="write every call here")
    args = parser.parse_args(argv)

    live = None
    if args.live:
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            print("cache-lab: --live needs DEEPSEEK_API_KEY", file=sys.stderr)
            return 2
        live = Live(key, args.max_usd, args.max_tokens, args.pause)
    skill = args.skill.read_text(encoding="utf-8")
    files = "\n\n".join(f"FILE {path}\n{path.read_text(encoding='utf-8')}" for path in sorted(args.file))
    specs = [path.read_text(encoding="utf-8") for path in args.spec]
    results = []
    for order in args.order or list(ORDERS):
        try:
            results.append(run(order, skill, files, specs, args.attempts, live or Predictor(), f"run {uuid.uuid4().hex}"))
        except Budget as exc:
            print(f"cache-lab: {order} is not complete and was left out: {exc}", file=sys.stderr)
            break
    if not results:
        return 1
    print(table(results, args.live))
    if args.json:
        args.json.write_text(json.dumps({"live": args.live, "model": MODEL, "results": results}, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
