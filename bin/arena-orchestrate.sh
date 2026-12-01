#!/bin/bash
# arena-orchestrate.sh — thin wrapper over bin/arena_orchestrator.py (Milestone 4).
#
# Time-flexible multi-track blind tournament judged by the spec oracle: one spec,
# 4 or 5 tracks (gateway models, external answer files, a local runner, a human),
# each with its own deadline. The backend contract is locked at open (sha256 of
# the spec, its contract files and the hidden oracle) and re-verified before any
# answer is judged. Close never blocks on a slow track; several passers need a
# blind pick; no passer goes to the salvage queue (re-judge an edited answer).
#
# Usage: bin/arena-orchestrate.sh [--arena-dir DIR] [--telemetry-dir DIR] <command>
#   open TOURNAMENT_FILE [--id ID]      lock the contract, open the lanes, write prompt.txt
#   status ID                           blind view + per-track deadlines
#   ingest ID                           pull inbox/<track>/*.txt and judge them
#   run-track ID TRACK [--base-url URL] run a gateway or local track now
#   close ID                            judge what arrived, mark the rest missing, settle
#   pick ID LABEL --by human|opus       decide between several passers, blind
#   salvage ID LABEL --answer-file F --by human|opus
#                                       re-judge an edited answer against the locked contract
#
# Output: one JSON log on stdout; progress events as JSON lines on stderr.
# Exit: 0 ok, 1 failure (JSON error on stdout), 2 usage.
# Docs: docs/arena.md
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/arena_orchestrator.py" "$@"
