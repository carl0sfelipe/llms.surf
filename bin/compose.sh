#!/bin/bash
# compose.sh — triple-path local injection composer (Milestone 3).
#
# Composes what a model should know before a task from three LOCAL paths:
#   1. vaccines   reviewed corrective instructions (prompt kind) from the registry
#   2. mam        per-model pitfall notes distilled from local telemetry
#   3. rag        BM25 chunks of contract files, the spec library and docs/
# Filled by priority within a token budget; every line carries provenance.
# Nothing leaves the machine: no network, no embeddings service, no training.
#
# Usage: bin/compose.sh --spec FILE --model ID [--budget N] [--telemetry-dir D]
#                         [--vaccines-dir D] [--library-dir D] [--docs-dir D] [--workdir D]
# Output: one JSON log on stdout (composed context + decision log); errors as JSON on stderr.
# Exit: 0 ok, 1 failure, 2 usage.
# Docs: docs/composer.md
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/lib_composer.py" "$@"
