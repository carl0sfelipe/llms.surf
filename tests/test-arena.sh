#!/bin/bash
# test-arena.sh — FreeLLMAPI client + blind arena tests (fake gateway on 127.0.0.1).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/tests/test_arena.py"
