#!/usr/bin/env bash
# keep-going-install.sh — keep the sweep of bin/keep-going.py running on this computer, so that a job which stopped for lack of quota starts again on its own.
#
#   bin/keep-going-install.sh install [--quota-cmd CMD] [--jobs-dir DIR] [--print]
#   bin/keep-going-install.sh status
#   bin/keep-going-install.sh remove
#
# One systemd user timer and its service, nothing else: `remove` takes both away and leaves the job
# files. `install` runs one dry sweep with the given settings before keeping anything, and running it
# again replaces the settings. `--print` shows the two unit files and installs nothing.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME=llms-surf-keep-going; UNITS="$HOME/.config/systemd/user"; SERVICE="$UNITS/$NAME.service"; TIMER="$UNITS/$NAME.timer"
say() { echo "keep-going-install: $*"; }
die() { say "$*" >&2; exit 1; }
ctl() { XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" systemctl --user "$@"; }
plain() { case $1 in *[\"\\%\$\']* | *$'\n'*) die "$2 has a character a service file cannot carry" ;; esac; }

service_unit() { # $1: the command that reads quotas (empty: whatever bin/lib_quota.py runs), $2: jobs dir, $3: saved report
  echo "[Unit]"; echo "Description=Starts again the jobs that stopped for lack of quota"
  echo "[Service]"; echo "Type=oneshot"
  echo "KillMode=process" # a run started by the sweep must outlive it
  echo "Environment=PYTHONDONTWRITEBYTECODE=1"; echo "Environment=\"PATH=$PATH\""
  [ -z "$3" ] || echo "Environment=\"ORACFIT_QUOTA_REPORT=$3\""
  [ -z "$1" ] || echo "Environment=\"ORACFIT_QUOTA_CMD=$1\""; [ -z "$2" ] || echo "Environment=\"ORACFIT_JOBS_DIR=$2\""
  echo "ExecStart=/usr/bin/env python3 \"$ROOT/bin/keep-going.py\" sweep"
}
timer_unit() {
  echo "[Unit]"; echo "Description=Every 15 minutes, and at boot: start again what may start again"
  echo "[Timer]"; echo "OnBootSec=3min"; echo "OnCalendar=*:0/15"; echo "Persistent=true"
  echo "[Install]"; echo "WantedBy=timers.target"
}

case "${1:-}" in
  install)
    shift; QUOTA=""; DIR=""; PRINT=""
    while [ $# -gt 0 ]; do
      [ "$1" != --print ] || { PRINT=1; shift; continue; }
      [ $# -ge 2 ] || die "$1 needs a value"
      case $1 in --quota-cmd) QUOTA=$2 ;; --jobs-dir) DIR=$2 ;; *) die "unknown option $1" ;; esac; shift 2
    done
    case $DIR in ""|/*) ;; *) die "--jobs-dir needs an absolute path" ;; esac
    REPORT="${ORACFIT_QUOTA_REPORT:-}"
    for v in "$QUOTA" "$DIR" "$REPORT" "$ROOT" "$PATH"; do plain "$v" "a setting"; done
    if [ -n "$PRINT" ]; then
      echo "$SERVICE"; service_unit "$QUOTA" "$DIR" "$REPORT" | sed 's/^/    /'
      echo "$TIMER"; timer_unit | sed 's/^/    /'; exit 0
    fi
    OUT=$(env ${QUOTA:+ORACFIT_QUOTA_CMD="$QUOTA"} ${DIR:+ORACFIT_JOBS_DIR="$DIR"} python3 "$ROOT/bin/keep-going.py" sweep --dry-run --json 2>&1) \
      || die "the sweep did not run with these settings, nothing installed: $(echo "$OUT" | head -2 | tr '\n' ' ')"
    mkdir -p "$UNITS"
    service_unit "$QUOTA" "$DIR" "$REPORT" > "$SERVICE" || die "cannot write $SERVICE"
    timer_unit > "$TIMER" || die "cannot write $TIMER"
    ctl daemon-reload && ctl enable -q --now "$NAME.timer" || die "the unit files are in place, but systemd did not start the timer"
    say "on: a sweep every 15 minutes ($TIMER). To undo: $0 remove" ;;
  status)
    [ -f "$TIMER" ] || { say "not installed"; exit 1; }
    ctl is-active -q "$NAME.timer" || { say "installed, but the timer is not running"; exit 1; }
    say "on"; ctl list-timers --no-pager "$NAME.timer" ;;
  remove)
    [ -f "$TIMER" ] || { say "nothing to remove"; exit 0; }
    ctl disable -q --now "$NAME.timer" 2>/dev/null; rm -f "$TIMER" "$SERVICE"; ctl daemon-reload
    say "removed; the job files and the runs already started stay" ;;
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
