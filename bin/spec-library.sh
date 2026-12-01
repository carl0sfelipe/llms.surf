#!/bin/bash
# spec-library.sh — thin wrapper over bin/lib_spec_library.py (Milestone 2).
#
# Spec libraries (community, local, quarantine), the encrypted private relay
# (seal / receive) and the mandatory review gate (review / approve / reject).
#
# Usage: bin/spec-library.sh <command> [args]
#   list [--source community|local|quarantine]
#   show ID
#   add FILE
#   seal FILE --out BUNDLE --passphrase-file FILE [--sender LABEL]
#   receive BUNDLE --passphrase-file FILE
#   review ID [--workdir DIR] [--oracle-timeout SECONDS]
#   approve ID
#   reject ID
#   (every command accepts --library-dir DIR; default <repo>/.dispatch/library)
#
# Output: one JSON log on stdout; review prints the diff on stderr; errors as
# JSON on stderr. Exit: 0 ok, 1 failure, 2 usage, 3 refused by the review gate.
# Docs: docs/spec-library.md
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/lib_spec_library.py" "$@"
