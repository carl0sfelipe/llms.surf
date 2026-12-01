#!/bin/bash
# test-spec-library.sh — Milestone 2 unit tests (spec libraries, encrypted relay, review gate).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/tests/test_spec_library.py"
