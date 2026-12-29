#!/usr/bin/env python3
"""Extract session_id, token usage and cost from a run log.

Usage:
    lib-oracfit-session-facts.py <log_file>

Reads the file line by line (never the whole file at once). Each JSON object
with type "result" and a string session_id replaces the stored facts; the last
such event wins. Two shapes carry the counters:

  - the stream of a runner (core/runner-contract.md): usage.inputTokens,
    outputTokens, cacheReadTokens and cacheWriteTokens;
  - the `claude -p --output-format json` reply (the keys
    adapters/claude-code/result_summary.py reads): usage.input_tokens,
    output_tokens, cache_read_input_tokens, cache_creation_input_tokens, and
    total_cost_usd.

Token counters become integers (missing or non-numeric = 0). cost_usd is the
number the event reports, or null when it reports none.

Always prints one JSON object and exits 0. A missing log, an empty log, a
log from another CLI, or a malformed line yields empty facts (session_id "",
four zeros and cost_usd null) rather than a non-zero exit.
"""

import json
import sys


EMPTY = {
    "session_id": "",
    "tokens_input": 0,
    "tokens_output": 0,
    "tokens_cache_read": 0,
    "tokens_cache_write": 0,
    "cost_usd": None,
}

# counter -> the keys that hold it, in the order the shapes are tried
USAGE_KEYS = {
    "tokens_input": ("inputTokens", "input_tokens"),
    "tokens_output": ("outputTokens", "output_tokens"),
    "tokens_cache_read": ("cacheReadTokens", "cache_read_input_tokens"),
    "tokens_cache_write": ("cacheWriteTokens", "cache_creation_input_tokens"),
}


def token_int(value):
    """Integer token count; anything that is not an int (incl. bool) is 0."""
    if type(value) is int:
        return value
    return 0


def number_or_none(value):
    """The number the event reports, or None when it reports none."""
    return value if type(value) in (int, float) else None


def facts_from_event(obj):
    """Facts from one result event, or None if it is not a result event."""
    if not isinstance(obj, dict):
        return None
    if obj.get("type") != "result":
        return None
    session_id = obj.get("session_id")
    if not isinstance(session_id, str):
        return None
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    facts = {"session_id": session_id, "cost_usd": number_or_none(obj.get("total_cost_usd"))}
    for counter, keys in USAGE_KEYS.items():
        facts[counter] = token_int(usage.get(keys[0]) if keys[0] in usage else usage.get(keys[1]))
    return facts


def facts_from_log(path):
    """Walk path line by line; last valid result event wins. Never raises."""
    facts = dict(EMPTY)
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                extracted = facts_from_event(obj)
                if extracted is not None:
                    facts = extracted
    except OSError:
        pass
    return facts


def emit(facts):
    json.dump(facts, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")


def main(argv):
    path = argv[1] if len(argv) > 1 else ""
    emit(facts_from_log(path) if path else dict(EMPTY))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except Exception:
        emit(dict(EMPTY))
    sys.exit(0)
