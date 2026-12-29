#!/usr/bin/env bash
# session-report-install.sh — keep bin/session-report.py running on this computer, so a panel elsewhere sees its agents.
#
#   bin/session-report-install.sh install --panel https://panel.example [--machine NAME] [--token-file FILE]
#                                         [--transcripts "GLOB GLOB"] [--marks-to DIR]
#   bin/session-report-install.sh status
#   bin/session-report-install.sh remove
#
# One systemd user service, nothing else: `remove` takes it away. The token stays in its file (mode 600)
# and is never written to the unit. `install` checks once that the panel accepts it before keeping
# anything, and running it again replaces the settings.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME=llms-surf-sessions; UNIT="$HOME/.config/systemd/user/$NAME.service"
say() { echo "session-report-install: $*"; }
die() { say "$*" >&2; exit 1; }
ctl() { XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" systemctl --user "$@"; }
plain() { case $1 in *[\"\\%\$\']* | *$'\n'*) die "$2 has a character a service file cannot carry" ;; esac; }

case "${1:-}" in
  install)
    shift; PANEL=""; MACHINE=""; TOKEN="$HOME/.config/llms-surf/panel-token"; GLOBS=""; MARKS=""
    while [ $# -gt 0 ]; do
      [ $# -ge 2 ] || die "$1 needs a value"
      case $1 in --panel) PANEL=$2 ;; --machine) MACHINE=$2 ;; --token-file) TOKEN=$2 ;; --transcripts) GLOBS=$2 ;; --marks-to) MARKS=$2 ;; *) die "unknown option $1" ;; esac; shift 2
    done
    [ -n "$PANEL" ] || die "which panel? --panel https://..."
    [ -s "$TOKEN" ] || die "no token in $TOKEN"
    [ -z "$(find "$TOKEN" -maxdepth 0 -perm /077)" ] || die "$TOKEN can be read by others: chmod 600 it first"
    for v in "$PANEL" "$MACHINE" "$TOKEN" "$GLOBS" "$MARKS" "$ROOT"; do plain "$v" "a setting"; done
    ARGS=(--panel "$PANEL" --token-file "$TOKEN" --quotas); [ -z "$MARKS" ] || ARGS+=(--marks-to "$MARKS")
    OUT=$(env ORACFIT_TRANSCRIPTS="$GLOBS" ${MACHINE:+ORACFIT_MACHINE="$MACHINE"} python3 "$ROOT/bin/session-report.py" "${ARGS[@]}" --once 2>&1) || die "the panel did not accept it, nothing installed: $(echo "$OUT" | head -2 | tr '\n' ' ')"
    mkdir -p "$(dirname "$UNIT")"
    {
      echo "[Unit]"; echo "Description=Agent sessions of this computer -> llms.surf panel"; echo "StartLimitIntervalSec=0"
      echo "[Service]"; echo "Environment=PYTHONDONTWRITEBYTECODE=1"
      echo "Environment=\"ORACFIT_TRANSCRIPTS=$GLOBS\""; [ -z "$MACHINE" ] || echo "Environment=\"ORACFIT_MACHINE=$MACHINE\""
      printf 'ExecStart=/usr/bin/env python3 "%s/bin/session-report.py"' "$ROOT"; printf ' "%s"' "${ARGS[@]}"; echo
      echo "Restart=always"; echo "RestartSec=30"; echo "Nice=10"; echo "MemoryMax=300M"
      echo "[Install]"; echo "WantedBy=default.target"
    } > "$UNIT"
    ctl daemon-reload && ctl enable -q "$NAME" && ctl restart "$NAME" || die "the service file is in place, but systemd did not start it"
    say "on: $OUT. To undo: $0 remove" ;;
  status)
    [ -f "$UNIT" ] || { say "not installed"; exit 1; }
    ctl is-active -q "$NAME" && say "running" || { say "installed, but not running"; exit 1; } ;;
  remove)
    [ -f "$UNIT" ] || { say "nothing to remove"; exit 0; }
    ctl disable -q --now "$NAME"; rm -f "$UNIT"; ctl daemon-reload; say "removed" ;;
  *) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
