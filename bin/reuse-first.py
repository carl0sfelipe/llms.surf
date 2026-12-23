#!/usr/bin/env python3
"""reuse-first.py — before a spec asks a model to write something, look for it already written.

Searches GitHub (and a repository.best server, when REPOSITORY_BEST_URL is set), then sorts what it
finds by three facts a person would check: may I use it, is somebody still there, do several people
work on it. It never downloads code and it costs no model tokens.

  bin/reuse-first.py "surf game threejs" ["ocean waves webgl" ...] [--min-stars 20] [--json]

Verdicts:
  use      permissive licence, a push in the last 12 months, 3 or more contributors, enough stars
  look     permissive licence, but one of the other facts is missing: read it before you trust it
  copyleft may be used only if your project accepts the same licence
  idea     no licence found: learn from it, copy nothing
Exit: 0 something to use or look at · 1 nothing found · 2 usage · 3 search unavailable
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PERMISSIVE = {"MIT", "APACHE-2.0", "BSD-2-CLAUSE", "BSD-3-CLAUSE", "ISC", "0BSD", "UNLICENSE", "CC0-1.0", "ZLIB", "MIT-0", "BSL-1.0"}
COPYLEFT = re.compile(r"^(A|L)?GPL|^MPL|^EUPL|^OSL", re.I)
ORDER = {"use": 0, "look": 1, "copyleft": 2, "idea": 3}
API = os.environ.get("REUSE_FIRST_API", "https://api.github.com")


def get(url: str):
    headers = {"User-Agent": "reuse-first", "Accept": "application/json"}
    if os.environ.get("GITHUB_TOKEN") and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12) as reply:
        return json.loads(reply.read()), reply.headers


def contributors(full_name: str) -> int | None:
    try:
        rows, headers = get(f"{API}/repos/{full_name}/contributors?per_page=1&anon=1")
    except (OSError, ValueError):
        return None  # unknown is not zero
    last = re.search(r'[?&]page=(\d+)>; rel="last"', headers.get("Link") or "")
    return int(last.group(1)) if last else len(rows)


def judge(repo: dict, people: int | None, min_stars: int, today: dt.date) -> tuple[str, str]:
    licence = (repo.get("licence") or "").upper()
    if COPYLEFT.match(licence):
        return "copyleft", licence
    if licence not in PERMISSIVE:
        return "idea", "no usable licence" if licence in ("", "NOASSERTION") else licence
    missing = []
    age = (today - dt.date.fromisoformat(repo["pushed"][:10])).days if repo.get("pushed") else None
    if age is None or age > 365:
        missing.append("no push in 12 months")
    if people is None:
        missing.append("contributors unknown")
    elif people < 3:
        missing.append(f"{people} contributor(s)")
    if repo["stars"] < min_stars:
        missing.append(f"under {min_stars} stars")
    return ("look", ", ".join(missing)) if missing else ("use", "")


def search(query: str) -> list[dict]:
    found = []
    rows, _ = get(f"{API}/search/repositories?" + urllib.parse.urlencode({"q": query + " archived:false", "sort": "stars", "per_page": 8}))
    for r in rows.get("items", []):
        found.append({"name": r["full_name"], "stars": r["stargazers_count"], "licence": (r.get("license") or {}).get("spdx_id"),
                      "pushed": r.get("pushed_at") or "", "about": r.get("description") or "", "query": query})
    base = os.environ.get("REPOSITORY_BEST_URL")
    if base:
        try:
            rows, _ = get(base.rstrip("/") + "/api/search?" + urllib.parse.urlencode({"q": query}))
        except (OSError, ValueError):
            rows = {}  # a second opinion, not a requirement
        for r in filter(None, [rows.get("primary"), *(rows.get("fusion") or [])]):
            found.append({"name": r["full_name"], "stars": r.get("stars") or 0, "licence": r.get("license_spdx"),
                          "pushed": r.get("pushed_at") or "", "about": r.get("description") or "", "query": query})
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description="Look for mature open source before writing code.")
    parser.add_argument("query", nargs="+")
    parser.add_argument("--min-stars", type=int, default=20)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    repos: dict[str, dict] = {}
    try:
        with ThreadPoolExecutor(4) as pool:
            for rows in pool.map(search, args.query):
                for r in rows:
                    repos.setdefault(r["name"], r)
            names = [n for n, r in repos.items() if (r["licence"] or "").upper() in PERMISSIVE]
            people = dict(zip(names, pool.map(contributors, names)))
    except urllib.error.HTTPError as err:
        print(f"reuse-first: GitHub answered {err.code}" + (" (rate limit: set GITHUB_TOKEN)" if err.code in (403, 429) else ""), file=sys.stderr)
        return 3
    except (OSError, ValueError) as err:
        print(f"reuse-first: search unavailable: {err}", file=sys.stderr)
        return 3
    today = dt.datetime.now(dt.timezone.utc).date()
    for name, r in repos.items():
        r["contributors"] = people.get(name)
        r["verdict"], r["why"] = judge(r, people.get(name), args.min_stars, today)
    rows = sorted(repos.values(), key=lambda r: (ORDER[r["verdict"]], -r["stars"]))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    else:
        for r in rows:
            print(f"{r['verdict']:<8} {r['stars']:>6}★ {r['name']} [{r['licence'] or 'none'}] {r['why']}\n{'':17}{r['about'][:110]}")
    return 0 if any(r["verdict"] in ("use", "look") for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
