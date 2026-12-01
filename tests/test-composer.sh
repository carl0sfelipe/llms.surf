#!/bin/bash
# test-composer.sh — Milestone 3 unit tests (BM25 retrieval, model memory, vaccines, composer, arena opt-in).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/tests/test_composer.py"
