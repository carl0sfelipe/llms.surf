#!/usr/bin/env python3
"""Run different tasks at the same time, on different accounts, each judged by its own oracle.

    bin/dispatch-fleet.py fleet.json [--gate-only] [--only NAME] [--resume]

dispatch-batch.sh runs a list one item after another in a shared tree, and parallel-dispatch.sh
forks one session. Neither can keep two paid plans busy with unrelated tasks. This one can:

* every item works in its own clone, so two models never touch the same tree;
* all gates of all items are reported together, before any model is called;
* `read_only` files (the oracle, its data) are restored if a model edits them, and the attempt fails;
* an oracle can carry a `reference` patch (a known good answer): the gate proves the oracle accepts it,
  because an oracle that rejects right answers burns more quota than a weak model;
* a failed oracle sends the item back with the oracle's words, not with a new spec;
* a plan that runs out (runner exit 2 or 4) closes its lane, and its items move to `fallback`;
  a rate limit on a plan known to have quota left is only too many calls at once: the item waits;
* `stop_at` closes a lane the same way before an item starts there, as soon as its plan is that
  much used: a plan stops before it runs dry;
* `--resume` keeps every item that already passed with the same spec (clone, change.patch and
  results untouched) and runs only the others;
* the summary is one line per item, so the orchestrator does not read logs to learn the result.

fleet.json:
    {"lanes": {"glm": {"model": "zai-coding/glm-5.4", "parallel": 2, "stop_at": 80, "fallback": "kimi"}},
     "items": [{"name": "swell", "spec": "specs/swell.md", "workdir": "~/game", "lane": "glm",
                "read_only": ["oracles/swell.py"], "reference": "oracles/swell.patch", "attempts": 3}]}

Paths are relative to fleet.json. Keys come from ~/.config/llms-surf/secrets.env and are never
printed. Results go to <fleet dir>/fleet-out/<name>/{work,change.patch} and results.jsonl.

The use of a plan is read with bin/lib_pacing_sources.py (today only for models under
zai-coding/); a plan without a reader is never closed by stop_at. DISPATCH_FLEET_USAGE='{"glm": 93}'
gives the percentages by lane name in place of the readers, so no test touches the network.

Exit: 0 = every item passed, 1 = some item failed, 3 = usage or gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORACLE = re.compile(r"^\s*-\s*(?:comando|command):\s*(.+?)\s*$", re.M)  # english-ok: spec heading
QUOTA_EXITS = {2, 4}
# A connection the provider dropped does not use up an attempt, this many times per item.
MAX_CUTS = 2
# A rate limit on a plan that still has quota means too many calls at once: wait, longer each time.
RATE_LIMIT_EXIT = 2
RATE_WAITS = [int(s) for s in os.environ.get("DISPATCH_FLEET_RATE_WAITS", "45,90,180,300").split(",")]
# The last wait repeats up to this many refusals; then only the item gives up, never the plan.
RATE_REFUSALS = 12
QUOTA_LEFT_BELOW = 97
IGNORED = [".dispatch/", "__pycache__/"]
# opencode keeps its sessions in one local database: runs opened in the same second lock each other
# (incidents/2026-12-22-tres-sessoes-no-mesmo-segundo-e-o-banco-do-opencode-travou.md).
START_GAP = 1.5
START_LOCK = threading.Lock()
# The use of a plan is read at most once a minute, and a reader that fails or is slow knows nothing.
USE_TTL = 60
USE_TIMEOUT = 15
USE_LOCK = threading.Lock()
READER = ("import datetime, json, lib_pacing_sources as sources; "
          "print(json.dumps(sources.glm_subscriptions(datetime.datetime.now(datetime.timezone.utc))))")
PLAN_PREFIX = "zai-coding/"
RAN_OUT = "ran out"
_use_cache: dict[str, tuple[float, float | None]] = {}


def secrets(path: Path | None = None) -> dict[str, str]:
    """Provider keys saved by the panel. A key already in the environment wins."""
    path = path or Path(os.environ.get("LLMS_SURF_SECRETS", "~/.config/llms-surf/secrets.env")).expanduser()
    found = {}
    if path.exists():
        for line in path.read_text().splitlines():
            name, sep, value = line.partition("=")
            if sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", name) and value.strip():
                found[name] = value.strip().strip("'\"")
    return {k: v for k, v in found.items() if not os.environ.get(k)}


def oracle_of(spec: str) -> str | None:
    match = ORACLE.search(spec)
    return match.group(1) if match else None


def run(cmd: list[str], cwd: Path, timeout: int, env: dict | None = None) -> tuple[int, str]:
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, text=True, errors="replace", start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        out = proc.communicate(timeout=timeout)[0]
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)  # what the command started must not outlive it
        return 124, proc.communicate()[0] or ""


def git(cwd: Path, *args: str) -> str:
    return run(["git", "-c", "user.name=dispatch-fleet", "-c", "user.email=fleet@localhost", *args], cwd, 120)[1]


def clone(source: Path, target: Path) -> None:
    """A private copy with one base commit. Uncommitted work in the source is part of the base."""
    shutil.rmtree(target, ignore_errors=True)
    # The source may hold fleet.json and its fleet-out: the copy must not meet itself.
    skip = shutil.ignore_patterns(".git", ".dispatch", "__pycache__", *(["fleet-out"] if target.is_relative_to(source) else []))
    shutil.copytree(source, target, symlinks=True, ignore=skip)
    git(target, "init", "-q")
    # Untracked files of our own tooling must not look like the model's work.
    (target / ".git/info").mkdir(exist_ok=True)
    (target / ".git/info/exclude").write_text("\n".join(IGNORED) + "\n")
    git(target, "add", "-A")
    git(target, "commit", "-qm", "fleet base")


def tokens(log: Path) -> dict[str, int]:
    total = {"steps": 0, "input": 0, "output": 0, "cached": 0}
    if log.exists():
        for line in log.read_text(errors="replace").splitlines():
            if '"step_finish"' not in line:
                continue
            try:
                used = json.loads(line)["part"]["tokens"]
            except (ValueError, KeyError, TypeError):
                continue
            total["steps"] += 1
            total["input"] += used.get("input", 0)
            total["output"] += used.get("output", 0) + used.get("reasoning", 0)
            total["cached"] += used.get("cache", {}).get("read", 0)
    return total


def last_reason(log: Path) -> str | None:
    """Why the model's last turn ended: stop, tool-calls, length, or anything else when the connection broke."""
    reason = None
    if log.exists():
        for line in log.read_text(errors="replace").splitlines():
            if '"step_finish"' in line:
                try:
                    reason = json.loads(line)["part"].get("reason")
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return reason


def model_id(model: str) -> str:
    return "fleet/" + model


def lane_env(lanes: dict, out: Path) -> dict[str, str]:
    """Environment for the runner. Models not measured yet stay in a private registry copy."""
    registry = json.loads((ROOT / "model-registry.json").read_text())
    providers: dict = {}
    for lane in lanes.values():
        provider, _, name = lane["model"].partition("/")
        registry["models"].append({"id": model_id(lane["model"]), "provider": provider, "tier": "token-plan",
                                   "cli_hints": {"opencode": lane["model"]}, "fallback": []})
        providers.setdefault(provider, {"models": {}})["models"][name] = {"name": name}
    path = out / "registry.json"
    path.write_text(json.dumps(registry))
    adapter = ROOT / "adapters/opencode"
    env = {**os.environ, **secrets()}
    env.update(DISPATCH_RUNNER=str(adapter / "runner.sh"), DISPATCH_RUNNER_NAME="opencode",
               CAPABILITIES_FILE=str(adapter / "capabilities.env"), DISPATCH_RUNNER_FORMAT_JSON="1",
               LOG_DIR=os.environ.get("LOG_DIR", str(ROOT / ".dispatch/logs")),
               PID_DIR=os.environ.get("PID_DIR", str(ROOT / ".dispatch/pids")),
               MODEL_REGISTRY=str(path), ORACFIT_ROOT=str(ROOT))
    env.setdefault("OPENCODE_CONFIG_CONTENT", json.dumps({"provider": providers}))
    return env


def plan_use() -> float | None:
    """The highest percentage among the windows of the Z.ai plan; None when the reader fails or is slow."""
    code, out = run([sys.executable, "-c", READER], ROOT / "bin", USE_TIMEOUT)
    if code:
        return None
    try:
        return max(float(window["used"]) for sub in json.loads(out) for window in sub["windows"])
    except (ValueError, TypeError, KeyError):
        return None


def lane_use(name: str, lane: dict) -> float | None:
    """How much of the lane's plan is used, in percent; None when nothing can tell."""
    forced = os.environ.get("DISPATCH_FLEET_USAGE")
    if forced is not None:
        try:
            doc = json.loads(forced)
        except ValueError:
            doc = None
        use = doc.get(name) if isinstance(doc, dict) else None
        return float(use) if isinstance(use, (int, float)) and not isinstance(use, bool) else None
    if not lane["model"].startswith(PLAN_PREFIX):
        return None  # no reader for this plan yet
    with USE_LOCK:
        hit = _use_cache.get("plan")
        if hit is None or time.monotonic() - hit[0] > USE_TTL:
            hit = _use_cache["plan"] = (time.monotonic(), plan_use())
        return hit[1]


def gate(item: dict) -> list[str]:
    """Every reason this item cannot start, at once: one round of fixes instead of one per gate."""
    spec, work = item["spec_path"], item["work"]
    problems = []
    for cmd in (["bash", str(ROOT / "bin/check-spec.sh"), str(spec)],
                [sys.executable, str(ROOT / "bin/check-spec-facts.py"), str(spec), str(work)],
                [sys.executable, str(ROOT / "bin/check-oracle.py"), str(spec), str(work)]):
        code, out = run(cmd, work, 600)
        if code:
            problems.append(out.strip())
    if item["reference"]:
        applied, out = run(["git", "apply", str(item["reference"])], work, 60)
        passed, words = judge(item) if applied == 0 else (False, out)
        if not passed:
            problems.append("the oracle rejects the reference answer: " + words)
        clone(item["source"], work)  # git clean cannot tell an ignored answer from an ignored dependency
    else:
        git(work, "stash", "-u", "-q")  # an oracle may build files; the model starts from the base
        git(work, "stash", "drop", "-q")
    return problems


def dispatch(item: dict, lane: dict, env: dict, attempt: int, spec: Path) -> tuple[int, Path]:
    task = f"{item['run']}-{item['name']}-{attempt}"
    log = Path(env["LOG_DIR"]) / f"dispatch-{task}.log"
    done = Path(env["PID_DIR"]) / f"dispatch-{task}.exit"
    pid_file = Path(env["PID_DIR"]) / f"dispatch-{task}.pid"
    env = {**env, "ORACFIT_WORKDIR": str(item["work"]), "DISPATCH_TIMEOUT": str(item["timeout"]), "DISPATCH_KEEP_EXIT": "1",
           # A reasoning model can think for minutes before it writes a long file: that is not a hang.
           "DISPATCH_SILENT_LIMIT": str(item["silent_limit"])}
    # The gate already ran on this item; half-done work no longer matches the facts in its spec.
    if attempt > 1:
        env["DISPATCH_RESUME"] = "1"
    with START_LOCK:
        code, out = run(["bash", str(ROOT / "bin/dispatch.sh"), model_id(lane["model"]), str(spec), task],
                        item["work"], 700, env)
        time.sleep(START_GAP)
    if code:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(out)
        return code, log
    deadline = time.time() + item["timeout"] + 120
    while time.time() < deadline and not done.exists():
        try:
            os.kill(int(pid_file.read_text()), 0)
        except (OSError, ValueError):
            time.sleep(2)  # the exit file is written right after the process ends
            break
        time.sleep(2)
    # The finalizer runs the same oracle for the ledger, in the same folder: let it end before we judge.
    meta, limit = done.with_suffix(".meta"), time.time() + item["oracle_timeout"] + 60
    while meta.exists() and time.time() < limit:
        time.sleep(0.5)
    try:
        return int(done.read_text()), log
    except (OSError, ValueError):
        return 124, log
    finally:
        done.unlink(missing_ok=True)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def protect(item: dict) -> None:
    """Remember the read-only files: a path inside the item's own copy first, then one next to fleet.json."""
    for name in item.get("read_only", []):
        inside = item["work"] / name
        path = inside if inside.exists() else (item["base"] / Path(name).expanduser()).resolve()
        item["protected"][path] = path.read_bytes()


def judge(item: dict) -> tuple[bool, str]:
    touched = []
    for path, original in item["protected"].items():
        if not path.is_file() or digest(path.read_bytes()) != digest(original):
            if path.is_dir():
                shutil.rmtree(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(original)
            touched.append(path.name)
    if touched:
        return False, "you edited read-only files, now restored: " + ", ".join(touched)
    code, out = run(["bash", "-c", item["oracle"]], item["work"], item["oracle_timeout"])
    return code == 0, out.strip()[-1500:]


def retry_spec(item: dict, attempt: int, words: str) -> Path:
    path = item["dir"] / f"spec-{attempt}.md"
    path.write_text(item["spec_path"].read_text() + f"""

## Refinement (attempt {attempt})
Your previous work is still in this folder. Do not start over. The oracle said:

```
{words}
```

Fix only what it names, then run the oracle again.
""")
    return path


def halt(name: str, lanes: dict, closed: dict) -> None:
    """Close a lane whose plan is at its stop_at or beyond, as one that ran out, and say it once."""
    stop = lanes[name].get("stop_at")
    if name in closed or stop is None:
        return
    use = lane_use(name, lanes[name])
    if use is None or use < stop:
        return
    with USE_LOCK:
        if name in closed:
            return
        closed[name] = f"at {use:g}%, stop_at {stop}"
    print(f"lane {name} stopped: its plan is at {use:g}%, stop_at {stop}", flush=True)


def open_lane(lane_name: str | None, lanes: dict, closed: dict) -> str | None:
    """The lane this attempt runs on: one at its stop_at is closed first, then the closed ones are skipped."""
    tried = set()  # fallbacks may form a circle that never comes back to the first lane
    while lane_name is not None and lane_name not in tried:
        halt(lane_name, lanes, closed)
        if lane_name not in closed:
            return lane_name
        tried.add(lane_name)
        lane_name = lanes[lane_name].get("fallback")
    return None


def work_on(item: dict, lanes: dict, closed: dict, env: dict) -> dict:
    lane_name, words, started = item["lane"], "", time.time()
    used = {"steps": 0, "input": 0, "output": 0, "cached": 0}
    result = {"name": item["name"], "passed": False, "attempts": 0, "fingerprint": item["fingerprint"]}
    start = git(item["work"], "rev-parse", "HEAD").strip()  # a model may commit: compare with this, never with HEAD
    attempt = cuts = waits = 0
    while attempt - cuts - waits < item["attempts"]:
        attempt += 1
        lane_name = open_lane(lane_name, lanes, closed)
        if lane_name is None:
            result["why"] = "no plan left"
            break
        spec = item["spec_path"] if attempt == 1 else retry_spec(item, attempt, words)
        code, log = dispatch(item, lanes[lane_name], env, attempt, spec)
        result.update(attempts=attempt, lane=lane_name, log=str(log))
        spent = result.setdefault("by_lane", {}).setdefault(lane_name, dict.fromkeys(used, 0))
        for key, value in tokens(log).items():
            used[key] += value
            spent[key] += value
        passed, words = judge(item)
        if passed:
            result["passed"] = True
            break
        use = lane_use(lane_name, lanes[lane_name]) if code == RATE_LIMIT_EXIT else None
        if use is not None and use < QUOTA_LEFT_BELOW:
            if waits == RATE_REFUSALS:
                result["why"] = f"{lane_name} refused {waits + 1} calls with its plan at {use:g}%: too many at once"
                break
            pause = RATE_WAITS[min(waits, len(RATE_WAITS) - 1)]
            print(f"{item['name']}: too many calls at once on {lane_name} (plan at {use:g}%), "
                  f"waiting {pause} s", flush=True)
            time.sleep(pause)
            waits += 1
            words = words or "the provider refused the call before the work was finished"
        elif code in QUOTA_EXITS:
            closed[lane_name] = RAN_OUT
            words = words or "the plan ran out before the work was finished"
        elif not git(item["work"], "status", "--porcelain").strip() and git(item["work"], "rev-parse", "HEAD").strip() == start:
            words = "you changed no file. " + words
        reason = last_reason(log)
        if reason == "length":
            words = ("your last turn reached the output limit while you were still thinking, so it was lost. "
                     "Write to files early and in small steps. " + words)
        elif reason not in (None, "stop", "tool-calls") and cuts < MAX_CUTS:
            cuts += 1  # the provider dropped the answer: that is not the model's failure
        result["why"] = words[-300:]
    if result["passed"]:
        result.pop("why", None)
    git(item["work"], "add", "-A")
    patch = run(["git", "diff", "--cached", "--binary", start], item["work"], 120)[1]
    (item["dir"] / "change.patch").write_text(patch)
    result.update(seconds=round(time.time() - started), tokens=used, patch=str(item["dir"] / "change.patch"),
                  files=git(item["work"], "diff", "--cached", "--name-only", start).split())
    return result


def passed_before(out: Path) -> dict[str, dict]:
    """The newest result of every item in the ledger, by name: what --resume reads."""
    newest: dict[str, dict] = {}
    try:
        lines = (out / "results.jsonl").read_text().splitlines()
    except OSError:
        return newest
    for line in lines:
        try:
            row = json.loads(line)
            newest[row["name"]] = row
        except (ValueError, KeyError, TypeError):
            continue
    return newest


def keeps(item: dict, newest: dict[str, dict]) -> bool:
    """The item already passed with this very spec: its clone, its patch and its results stay as they are."""
    row = newest.get(item["name"])
    return bool(row and row.get("passed") and row.get("fingerprint") == item["fingerprint"])


def load(path: Path, only: str | None) -> tuple[dict, list[dict]]:
    doc, base = json.loads(path.read_text()), path.resolve().parent
    # Two fleets may start in the same second: the process id keeps their logs and pid files apart.
    out, run_id, items = base / "fleet-out", f"f{time.strftime('%d%H%M%S')}p{os.getpid()}", []
    names = [i["name"] for i in doc["items"]]
    if len(set(names)) != len(names):
        raise ValueError("two items have the same name")
    for raw in doc["items"]:
        if only and raw["name"] != only:
            continue
        if raw["lane"] not in doc["lanes"]:
            raise ValueError(f"{raw['name']}: unknown lane {raw['lane']}")
        spec = (base / Path(raw["spec"]).expanduser()).resolve()
        text = spec.read_text()
        oracle = oracle_of(text)
        if not oracle:
            raise ValueError(f"{raw['name']}: the spec has no oracle command")
        folder = out / raw["name"]
        reference = raw.get("reference")
        items.append({"attempts": 3, "timeout": 1500, "oracle_timeout": 300, "silent_limit": 900, **raw, "spec_path": spec,
                      "fingerprint": digest(text.encode()),
                      "reference": (base / Path(reference).expanduser()).resolve() if reference else None,
                      "oracle": oracle, "base": base, "protected": {}, "dir": folder, "work": folder / "work", "run": run_id,
                      "source": (base / Path(raw["workdir"]).expanduser()).resolve()})
    if not items:
        raise ValueError(f"no item named {only}" if only else "no items")
    out.mkdir(exist_ok=True)
    return doc["lanes"], items


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fleet", type=Path)
    parser.add_argument("--gate-only", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--resume", action="store_true",
                        help="run only the items that have not passed with this very spec")
    args = parser.parse_args()
    try:
        lanes, items = load(args.fleet, args.only)
    except (OSError, ValueError, KeyError) as err:
        print(f"dispatch-fleet: {err}", file=sys.stderr)
        return 3
    newest = passed_before(items[0]["dir"].parent) if args.resume and items else {}
    blocked, kept, todo = 0, 0, []
    for item in items:
        if keeps(item, newest):
            kept += 1
            print(f"{'kept':<7} {item['name']}", flush=True)
            continue
        clone(item["source"], item["work"])
        protect(item)
        problems = gate(item)
        blocked += bool(problems)
        todo.append(item)
        print(f"{'BLOCKED' if problems else 'ready  '} {item['name']}", flush=True)
        for text in problems:
            print("    " + text.replace("\n", "\n    "))
    if blocked or args.gate_only:
        return 3 if blocked else 0
    if not todo:
        return 0 if kept else 1

    env, closed, lock = lane_env(lanes, items[0]["dir"].parent), {}, threading.Lock()
    results: list[dict] = []
    waiting: dict[str, queue.Queue] = {name: queue.Queue() for name in lanes}
    for item in todo:
        waiting[item["lane"]].put(item)

    def worker(name: str) -> None:
        while True:
            try:
                item = waiting[name].get_nowait()
            except queue.Empty:
                return
            try:
                result = work_on(item, lanes, closed, env)
            except Exception as err:  # one broken item must not stop the others
                result = {"name": item["name"], "passed": False, "why": f"{type(err).__name__}: {err}"}
            with lock:
                results.append(result)
                with open(item["dir"].parent / "results.jsonl", "a") as ledger:
                    ledger.write(json.dumps({"run": item["run"], **result}) + "\n")
                used = result.get("tokens", {})
                print(f"{'PASSED' if result['passed'] else 'FAILED'} {result['name']} lane={result.get('lane')} "
                      f"attempts={result.get('attempts')} {result.get('seconds')}s out={used.get('output')} "
                      f"files={','.join(result.get('files', []))} {result.get('why', '')[:300]}", flush=True)

    threads = [threading.Thread(target=worker, args=(name,)) for name, lane in lanes.items()
               for _ in range(int(lane.get("parallel", 1)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    ran_out = sorted(name for name, why in closed.items() if why == RAN_OUT)
    if ran_out:
        print("plans that ran out: " + ", ".join(ran_out))
    return 0 if (results or kept) and all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
