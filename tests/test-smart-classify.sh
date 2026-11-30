#!/bin/bash
# test-smart-classify.sh — Milestone 1 unit tests (spec schema, local telemetry, classify_auto).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/tests/test_smart_classify.py"
