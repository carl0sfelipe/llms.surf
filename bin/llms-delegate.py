#!/usr/bin/env python3
"""llms-delegate.py — run one task on a pay-per-use engine and record it in the panel.

    llms-delegate.py --engine ds|go|glm --title "..." --spec task.md --workdir DIR \
        --logs-dir <panel logs dir> [--model ID] [--oracle "command"]

What it does, following the llms.surf rules:
  1. opens a to-do item in the panel's delegations log (Delegations page) with the engine and
     the model, so every dispatch is visible while it runs;
  2. runs `opencode run --format json -m <model> <spec>` in the workdir with that engine's key
     read from the panel's secrets file (ORACFIT_SECRETS_FILE or ~/.config/llms-surf/secrets.env)
     and passed only through the environment;
  3. turns the engine's events into steps (tools used, short text), and adds up tokens and cost
     when the engine reports them;
  4. runs the oracle (the command that proves the work exists) — the item is done only if the
     oracle passes; without an oracle it is done when the engine exits 0, and says so.

The key is never printed, logged or put in a step. ENGINE_CMD (tests only) replaces opencode.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib_delegations as dl  # noqa: E402
import lib_engine_usage as eu  # noqa: E402
import lib_secrets  # noqa: E402

PREAMBLE = Path(__file__).resolve().parent.parent / "data" / "dispatch-preamble.md"

ENGINES = {
    "ds": {"label": "DeepSeek API", "env": "DEEPSEEK_API_KEY", "model": "deepseek/deepseek-flash"},
    "go": {"label": "OpenCode Go", "env": "OPENCODE_GO_API_KEY", "model": "opencode-go-key/deepseek-v4.1-flash"},
    "glm": {"label": "GLM Coding Plan", "env": "ZAI_API_KEY", "model": "zai-coding/glm-5.4"},
    # DSH and Copilot sign in through their own programs: no key from the panel, text output.
    "dsh": {"label": "DeepSeek Harness", "env": "", "model": "deepseek-flash",
            "cmd": ["{home}/.local/bin/dsh-run"], "model_env": "DSH_MODEL"},
    "copilot": {"label": "GitHub Copilot", "env": "", "model": "",
                "cmd": ["copilot", "--allow-all-tools", "-p"], "model_flag": "--model"},
}
MAX_STEPS = 60
STEP_EVERY_S = 20


def _walk_numbers(doc, out: dict) -> None:
    """Add up token and cost fields anywhere in one event."""
    if isinstance(doc, dict):
        for k, v in doc.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                lk = k.lower()
                if lk == "cost":
                    out["cost"] = out.get("cost", 0.0) + float(v)
                elif lk in ("input", "output", "reasoning", "input_tokens", "output_tokens"):
                    out["tokens"] = out.get("tokens", 0) + int(v)
            else:
                _walk_numbers(v, out)
    elif isinstance(doc, list):
        for v in doc:
            _walk_numbers(v, out)


def describe(event: dict) -> str | None:
    """One short line for an engine event, or None when it is not worth a step."""
    part = event.get("part") if isinstance(event.get("part"), dict) else event
    kind = str(part.get("type") or event.get("type") or "")
    if kind in ("tool", "tool_use", "tool-call"):
        name = part.get("tool") or part.get("name") or "tool"
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        title = state.get("title") or ""
        return f"tool {name}" + (f": {title}" if title else "")
    if kind == "text":
        text = " ".join(str(part.get("text") or "").split())
        return text[:300] if text else None
    if kind in ("error",):
        return "error: " + json.dumps(part.get("error") or event.get("error") or part)[:300]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--engine", required=True, choices=sorted(ENGINES))
    ap.add_argument("--preamble", type=Path, default=PREAMBLE,
                    help="fixed text sent before every task (same bytes each time, for the model's "
                         "prompt cache; default data/dispatch-preamble.md)")
    ap.add_argument("--title", required=True)
    ap.add_argument("--spec", required=True, type=Path)
    ap.add_argument("--workdir", required=True, type=Path)
    ap.add_argument("--logs-dir", required=True, type=Path)
    ap.add_argument("--model", default="")
    ap.add_argument("--oracle", default="")
    ap.add_argument("--timeout", type=int, default=3 * 3600)
    a = ap.parse_args()

    eng = ENGINES[a.engine]
    chosen = a.model or eng["model"]
    model = chosen or "default"
    spec = a.spec.read_text(encoding="utf-8")
    if a.preamble and a.preamble.is_file():
        spec = a.preamble.read_text(encoding="utf-8").rstrip("\n") + "\n\n---\n\n" + spec
    did = dl.create(a.logs_dir, a.title, eng["label"], model, source="llms-delegate", state="running")["id"]
    dl.add_step(a.logs_dir, did, f"engine {eng['label']}, model {model}, workdir {a.workdir}")
    if a.oracle:
        dl.add_step(a.logs_dir, did, f"oracle: {a.oracle}")

    key = lib_secrets._read(lib_secrets.secrets_path()).get(eng["env"], "") if eng["env"] else ""
    env = dict(os.environ)
    if key:
        env[eng["env"]] = key
    elif eng["env"] and not os.environ.get("ENGINE_CMD"):
        dl.set_state(a.logs_dir, did, "failed", f"no {eng['env']} in the panel's keys page")
        print(did)
        return 3

    if os.environ.get("ENGINE_CMD"):
        cmd = shlex.split(os.environ["ENGINE_CMD"])
    elif eng.get("cmd"):
        cmd = [c.replace("{home}", str(Path.home())) for c in eng["cmd"]]
        if chosen and eng.get("model_env"):
            env[eng["model_env"]] = chosen
        if chosen and eng.get("model_flag"):
            cmd = cmd[:-1] + [eng["model_flag"], chosen] + cmd[-1:]
    else:
        cmd = ["opencode", "run", "--format", "json", "-m", model]
    cmd = cmd + [spec]
    totals: dict = {}
    usage_acc = eu.new_totals()
    steps = 0
    last_step = 0.0
    started = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, cwd=a.workdir, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
    except FileNotFoundError:
        dl.set_state(a.logs_dir, did, "failed", f"{cmd[0]} is not installed")
        print(did)
        return 3
    tail: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        if key and key in line:
            line = line.replace(key, "[key]")
        tail = (tail + [line])[-20:]
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if isinstance(event, dict):
            _walk_numbers(event, totals)
            eu.add_event(usage_acc, event)
            text = describe(event)
        else:
            text = " ".join(line.split())[:300] or None
        now = time.monotonic()
        if text and steps < MAX_STEPS and (text.startswith("tool ") or now - last_step >= STEP_EVERY_S):
            dl.add_step(a.logs_dir, did, text)
            steps += 1
            last_step = now
        if now - started > a.timeout:
            proc.kill()
            dl.add_step(a.logs_dir, did, f"stopped after {a.timeout} s")
            break
    rc = proc.wait()
    minutes = (time.monotonic() - started) / 60
    eu.append({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "engine": a.engine, "model": model, "cwd": str(a.workdir),
        "seconds": round(time.monotonic() - started, 3), "exit": rc,
        "input": usage_acc["input"], "output": usage_acc["output"],
        "reasoning": usage_acc["reasoning"], "cache_read": usage_acc["cache_read"],
        "cache_write": usage_acc["cache_write"], "cost": round(usage_acc["cost"], 6),
    })
    usage = []
    if "tokens" in totals:
        usage.append(f"{totals['tokens']:,} tokens")
    if "cost" in totals:
        usage.append(f"US$ {totals['cost']:.4f}")
    usage_text = ", ".join(usage) or "usage not reported"
    dl.add_step(a.logs_dir, did, f"engine exit {rc} after {minutes:.1f} min ({usage_text})")

    ok = rc == 0
    summary = f"{eng['label']} {model}: exit {rc}, {usage_text}"
    if a.oracle:
        orc = subprocess.run(a.oracle, shell=True, cwd=a.workdir, capture_output=True, text=True, timeout=1800)
        ok = ok and orc.returncode == 0
        dl.add_step(a.logs_dir, did, f"oracle exit {orc.returncode}")
        summary += f"; oracle {'passed' if orc.returncode == 0 else 'failed'}"
    else:
        summary += "; no oracle, judged by the engine's exit code only"
    if not ok and tail:
        dl.add_step(a.logs_dir, did, "last output: " + " | ".join(t[:120] for t in tail[-3:]))
    dl.set_state(a.logs_dir, did, "done" if ok else "failed", summary)
    print(did)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
