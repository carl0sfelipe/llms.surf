#!/bin/bash
# test-arena-orchestrator.sh — multi-track blind tournament orchestrator (Milestone 4).
#
# Temp dirs only. The gateway track talks to the fake gateway of test_arena.py on
# 127.0.0.1; the critic-guard test isolates the guard's state and incidents dir.
# The panel's arena routes are exercised on a handler built without a socket.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python3 "$ROOT/tests/test_arena_orchestrator.py"
# Atomic salvage: answers split into atoms, recombined across donors, judged by the same oracle.
python3 "$ROOT/tests/test_atomic_salvage.py"
