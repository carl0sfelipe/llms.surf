#!/bin/bash
# tests/test-reuse-first.sh — the verdict of reuse-first.py follows the facts, against a local fake API.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 - "$REPO_ROOT/bin/reuse-first.py" <<'PY'
import datetime as dt, http.server, json, os, subprocess, sys, threading
now, old = dt.date.today().isoformat() + "T00:00:00Z", "2020-01-01T00:00:00Z"
def repo(name, stars, licence, pushed): return {"full_name": name, "stargazers_count": stars, "license": licence and {"spdx_id": licence}, "pushed_at": pushed, "description": "x"}
ITEMS = [repo("a/good", 900, "MIT", now), repo("a/stale", 900, "MIT", old), repo("a/alone", 900, "MIT", now), repo("a/none", 9000, None, now), repo("a/gpl", 9000, "AGPL-3.0", now), repo("a/hidden", 900, "MIT", now)]
class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        if self.path.startswith("/limit"): self.send_response(403); self.end_headers(); return
        if "/a/hidden/" in self.path: self.send_response(500); self.end_headers(); return
        body = {"items": ITEMS if "surf" in self.path else []} if "/search/" in self.path else [{}]
        self.send_response(200)
        if "/contributors" in self.path and "/a/alone/" not in self.path: self.send_header("Link", '<http://x/?per_page=1&page=12>; rel="last"')
        self.end_headers(); self.wfile.write(json.dumps(body).encode())
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_port}"
def run(query, api=base):
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "REPOSITORY_BEST_URL")}
    return subprocess.run([sys.executable, sys.argv[1], query, "--json"], capture_output=True, text=True, env={**env, "REUSE_FIRST_API": api})
out = run("surf"); assert out.returncode == 0, out.stderr
got = {r["name"]: r for r in json.loads(out.stdout)}
assert {k: v["verdict"] for k, v in got.items()} == {"a/good": "use", "a/stale": "look", "a/alone": "look", "a/none": "idea", "a/gpl": "copyleft", "a/hidden": "look"}
assert json.loads(out.stdout)[0]["name"] == "a/good" and got["a/hidden"]["why"] == "contributors unknown"
assert run("nothing").returncode == 1 and run("surf", base + "/limit").returncode == 3
PY
echo "PASS test-reuse-first"
