#!/usr/bin/env bash
# panel-release.sh — put a branch of the panel on the air on this machine, or go back.
#
#   bin/panel-release.sh check  <branch>   what would change; changes nothing
#   bin/panel-release.sh go     <branch>   switch, restart, look at the pages; goes back by itself on a problem
#   bin/panel-release.sh back              return to what was running before the last `go`
#
# It needs no agent: one command, one line of result per step. The queue, the logs and the boards are
# not touched. What was running is written to ~/.config/llms-surf/panel-previous before the switch.
# The code going back may be older than this script, so `go` leaves a copy beside that file.
# Settings: PANEL_ROOT (this checkout), PANEL_SERVICE (llms-surf-painel), PANEL_PORT (8799), PANEL_TOKEN_FILE.
set -uo pipefail
ROOT="${PANEL_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
SERVICE="${PANEL_SERVICE:-llms-surf-painel}"; PORT="${PANEL_PORT:-8799}"  # english-ok: the service's own name
TOKEN_FILE="${PANEL_TOKEN_FILE:-$HOME/.config/llms-surf/painel-fixo-token}"  # english-ok: the file's own name
STATE="$HOME/.config/llms-surf/panel-previous"
PAGES="home.html projects.html board.html dispatches.html pending.html subscriptions.html media.html fronts.html"
DATA="home projects delegations open boards pace cockpit"

say() { echo "panel-release: $*"; }
die() { say "$*" >&2; exit 1; }
g() { git -C "$ROOT" "$@"; }

restart() {
  systemctl --user restart "$SERVICE" 2>/dev/null && return 0
  # a shell without the user's session bus address (ssh, a queue task) can still reach it
  XDG_RUNTIME_DIR="/run/user/$(id -u)" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
    busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager \
    RestartUnit ss "$SERVICE.service" replace >/dev/null
}

code() {  # code <path> [with token]: the token goes through a file descriptor, never the command line
  if [ -n "${2:-}" ] && [ -r "$TOKEN_FILE" ]; then
    curl -s -m 20 -o /dev/null -w '%{http_code}' -K <(printf 'header = "Authorization: Bearer %s"\n' "$(cat "$TOKEN_FILE")") "http://127.0.0.1:$PORT$1"
  else
    curl -s -m 20 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT$1"
  fi
}

healthy() {
  local p c bad=0
  for _ in $(seq 40); do [ "$(code /login)" != 000 ] && break; sleep 0.5; done
  for p in $PAGES; do [ -f "$ROOT/panel/$p" ] || continue; c=$(code "/$p" t); [ "$c" = 200 ] || { say "page $p answered $c"; bad=1; }; done
  if [ -f "$ROOT/bin/lib_dispatches.py" ]; then
    for p in $DATA; do c=$(code "/api/gui/$p" t); [ "$c" = 200 ] || { say "data $p answered $c"; bad=1; }; done
  fi
  if [ -r "$TOKEN_FILE" ]; then
    c=$(code /api/gui/home); [ "$c" = 401 ] || { say "without the password the data answered $c, not 401"; bad=1; }
  fi
  return $bad
}

switch_to() {  # switch_to <commit> <branch or empty>
  if [ -n "$2" ]; then g checkout -q -B "$2" "$1"; else g checkout -q --detach "$1"; fi
}

go_back() {
  [ -s "$STATE" ] || die "nothing recorded to go back to"
  read -r commit branch < "$STATE"
  switch_to "$commit" "${branch:-}" || die "could not return to $commit; the checkout is as it was"
  restart || die "the code is back at ${commit:0:7} but the service did not restart"
  healthy && say "back at ${commit:0:7} (${branch:-detached}), pages answer" || die "back at ${commit:0:7}, but some page does not answer"
}

case "${1:-}" in
  check|go)
    BRANCH="${2:-}"; [ -n "$BRANCH" ] || die "which branch?"
    g fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" || die "could not fetch $BRANCH"
    NEW=$(g rev-parse "origin/$BRANCH"); OLD=$(g rev-parse HEAD); OLD_BRANCH=$(g symbolic-ref -q --short HEAD || true)
    say "running now: ${OLD:0:7} (${OLD_BRANCH:-detached}); $BRANCH is at ${NEW:0:7}"
    CHANGED=$(g status --porcelain --untracked-files=no)
    [ -z "$CHANGED" ] || die "files changed by hand here, nothing done: $(echo "$CHANGED" | head -5 | tr '\n' ' ')"
    MISSING=$(g rev-list --count "$NEW..$OLD")
    [ "$MISSING" = 0 ] || say "attention: $MISSING commit(s) running now are not in $BRANCH; they stay reachable at ${OLD:0:7}"
    [ "$1" = check ] && { say "check only, nothing changed"; exit 0; }
    [ "$NEW" = "$OLD" ] && { say "already on it"; exit 0; }
    mkdir -p "$(dirname "$STATE")"; echo "$OLD $OLD_BRANCH" > "$STATE"
    COPY="$(dirname "$STATE")/panel-release.sh"; [ "$0" -ef "$COPY" ] || cp "$0" "$COPY"
    switch_to "$NEW" "$BRANCH" || die "could not switch; the checkout is as it was"
    if restart && healthy; then say "on the air: ${NEW:0:7} ($BRANCH). To undo: PANEL_ROOT=$ROOT bash $COPY back"; exit 0; fi
    say "problem after the switch, going back"; go_back; exit 1 ;;
  back) go_back ;;
  *) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
