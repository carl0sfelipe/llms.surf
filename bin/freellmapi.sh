#!/bin/bash
# freellmapi.sh — run the FreeLLMAPI gateway as a managed sidecar of llms.surf (no fork).
#
# The upstream image is used as-is, pinned by digest in core/freellmapi.lock, with
# hardening on top: published on 127.0.0.1 only, non-root user, no Linux capabilities,
# no privilege escalation. Provider keys live only inside the gateway (encrypted at rest
# with ENCRYPTION_KEY from $FREELLMAPI_DIR/.env); llms.surf never reads them.
#
# Usage:
#   freellmapi.sh up        create .env if missing, write compose from the lock, start, wait healthy
#   freellmapi.sh status    running digest vs lock + gateway status (JSON, no key material)
#   freellmapi.sh update    pull :latest; if new, back up data, start a CANDIDATE on a spare port
#                           with a copy of the data, smoke-test it, and only then bump the lock
#                           and restart. A failing candidate changes nothing.
#   freellmapi.sh logs      follow gateway logs
#   freellmapi.sh down      stop the gateway (data volume kept)
#   freellmapi.sh render    print the compose file that `up` would write (no side effects)
#
# Env: FREELLMAPI_DIR (default ~/freellmapi), FREELLMAPI_PORT (3001),
#      FREELLMAPI_CANDIDATE_PORT (3091), FREELLMAPI_KEY_FILE (gateway key file for smoke tests).
# Exit: 0 ok · 1 failure (nothing changed on update) · 2 usage
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCK="$ROOT/core/freellmapi.lock"
DIR="${FREELLMAPI_DIR:-$HOME/freellmapi}"
PORT="${FREELLMAPI_PORT:-3001}"
CANDIDATE_PORT="${FREELLMAPI_CANDIDATE_PORT:-3091}"
VOLUME="freellmapi_freellmapi-data"
CANDIDATE="freellmapi-candidate"

log() { printf '{"event":"freellmapi","msg":"%s"}\n' "$*" >&2; }
fail() { log "error: $*"; exit 1; }

lock_field() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$LOCK" "$1"; }
pinned_ref() { printf '%s@%s' "$(lock_field image)" "$(lock_field digest)"; }

render_compose() {
  local ref="$1" port="$2" volume_name="$3"
  cat <<EOF
# Written by llms.surf bin/freellmapi.sh — edit core/freellmapi.lock, not this file.
services:
  freellmapi:
    image: $ref
    env_file:
      - .env
    environment:
      NODE_ENV: production
      PORT: 3001
    ports:
      - "127.0.0.1:$port:3001"
    volumes:
      - data:/app/server/data
    user: "1000:1000"
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "node", "-e", "fetch('http://127.0.0.1:3001/api/ping').then((r)=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))"]
      interval: 30s
      timeout: 5s
      start_period: 15s
      retries: 3
volumes:
  data:
    name: $volume_name
    external: true
EOF
}

ensure_docker() {
  docker info >/dev/null 2>&1 && return 0
  if command -v colima >/dev/null 2>&1; then
    log "docker is down; starting colima"
    colima start >/dev/null 2>&1 || fail "colima did not start"
    docker info >/dev/null 2>&1 && return 0
  fi
  fail "docker is not running"
}

ensure_env() {
  mkdir -p "$DIR"
  [ -f "$DIR/.env" ] && return 0
  ( umask 077
    printf '# At-rest encryption key for stored provider keys. Back this file up.\nENCRYPTION_KEY=%s\n' \
      "$(openssl rand -hex 32)" > "$DIR/.env" )
  log "wrote $DIR/.env with a fresh ENCRYPTION_KEY"
}

wait_healthy() {
  local port="$1" i
  for i in $(seq 1 45); do
    curl -fsS "http://127.0.0.1:$port/api/ping" >/dev/null 2>&1 && return 0
    sleep 2
  done
  return 1
}

ensure_volume() {
  docker volume inspect "$1" >/dev/null 2>&1 || docker volume create "$1" >/dev/null
}

cmd_up() {
  ensure_docker
  ensure_env
  ensure_volume "$VOLUME"
  render_compose "$(pinned_ref)" "$PORT" "$VOLUME" > "$DIR/docker-compose.yml"
  ( cd "$DIR" && docker compose up -d >/dev/null 2>&1 ) || fail "compose up failed"
  wait_healthy "$PORT" || fail "gateway did not become healthy on 127.0.0.1:$PORT"
  log "up: $(pinned_ref) on 127.0.0.1:$PORT"
}

running_digest() {
  local id
  id="$(cd "$DIR" 2>/dev/null && docker compose ps -q freellmapi 2>/dev/null || true)"
  [ -n "$id" ] || { echo "not-running"; return; }
  docker inspect --format '{{.Image}}' "$id" | xargs docker image inspect --format '{{index .RepoDigests 0}}' 2>/dev/null \
    | sed 's/.*@//' || echo "unknown"
}

cmd_status() {
  local running pinned
  running="$(running_digest)"
  pinned="$(lock_field digest)"
  printf '{"pinned":"%s","running":"%s","in_sync":%s}\n' "$pinned" "$running" \
    "$([ "$running" = "$pinned" ] && echo true || echo false)"
  FREELLMAPI_URL="http://127.0.0.1:$PORT" python3 -c '
import json, os, sys
sys.path.insert(0, sys.argv[1])
import lib_freellmapi as g
status = g.gateway_status(os.environ["FREELLMAPI_URL"], sys.argv[2])
status.pop("models", None)
print(json.dumps(status, sort_keys=True))' "$ROOT/bin" "$ROOT/data/free-provider-allowlist.json"
}

smoke_test() {
  # Health, auth required on /v1, and (when a gateway key file exists) one real model answers.
  local port="$1"
  wait_healthy "$port" || { log "candidate never became healthy"; return 1; }
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/v1/models")"
  [ "$code" = "401" ] || [ "$code" = "403" ] || { log "candidate /v1/models without key returned $code (expected 401/403)"; return 1; }
  python3 - "$ROOT/bin" "$port" <<'PY' || return 1
import sys
sys.path.insert(0, sys.argv[1])
import lib_freellmapi as g
try:
    key = g.read_key()
except g.GatewayError:
    print('{"event":"freellmapi","msg":"no gateway key file: skipping the model smoke"}', file=sys.stderr)
    sys.exit(0)
gateway = g.Gateway(f"http://127.0.0.1:{sys.argv[2]}", key, timeout_s=60)
ready = gateway.ready_models()
if not ready:
    print('{"event":"freellmapi","msg":"candidate lists no ready model"}', file=sys.stderr); sys.exit(1)
reply = gateway.chat(ready[0], [{"role": "user", "content": "Reply with the single word: pong"}])
if "pong" not in reply.text.lower():
    print('{"event":"freellmapi","msg":"candidate chat smoke failed"}', file=sys.stderr); sys.exit(1)
PY
}

backup_volume() {
  local ref="$1" stamp out
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  mkdir -p "$DIR/backups"
  out="$DIR/backups/data-$stamp.tar.gz"
  docker run --rm --user 0 --entrypoint sh -v "$VOLUME:/from:ro" -v "$DIR/backups:/to" "$ref" \
    -c "tar -czf /to/data-$stamp.tar.gz -C /from ." || fail "volume backup failed"
  chmod 600 "$out"
  log "backup: $out"
}

cleanup_candidate() {
  ( cd "$DIR/candidate" 2>/dev/null && docker compose -p "$CANDIDATE" down >/dev/null 2>&1 ) || true
  docker volume rm "$CANDIDATE-data" >/dev/null 2>&1 || true
}

cmd_update() {
  ensure_docker
  local image latest_digest current ref
  image="$(lock_field image)"
  current="$(lock_field digest)"
  docker pull -q "$image:latest" >/dev/null || fail "pull failed"
  latest_digest="$(docker image inspect --format '{{index .RepoDigests 0}}' "$image:latest" | sed 's/.*@//')"
  if [ "$latest_digest" = "$current" ]; then
    log "already on the latest image ($current)"
    return 0
  fi
  ref="$image@$latest_digest"
  log "candidate $latest_digest (pinned $current)"
  backup_volume "$ref"
  mkdir -p "$DIR/candidate"
  cp "$DIR/.env" "$DIR/candidate/.env"
  chmod 600 "$DIR/candidate/.env"
  render_compose "$ref" "$CANDIDATE_PORT" "$CANDIDATE-data" > "$DIR/candidate/docker-compose.yml"
  cleanup_candidate
  docker volume create "$CANDIDATE-data" >/dev/null
  docker run --rm --user 0 --entrypoint sh -v "$VOLUME:/from:ro" -v "$CANDIDATE-data:/to" "$ref" \
    -c 'cp -a /from/. /to/ && chown -R 1000:1000 /to' || { cleanup_candidate; fail "data copy failed"; }
  ( cd "$DIR/candidate" && docker compose -p "$CANDIDATE" up -d >/dev/null 2>&1 ) || { cleanup_candidate; fail "candidate did not start"; }
  if ! smoke_test "$CANDIDATE_PORT"; then
    cleanup_candidate
    fail "candidate failed the smoke test; still on $current (backup kept)"
  fi
  cleanup_candidate
  python3 - "$LOCK" "$latest_digest" <<'PY'
import json, sys, datetime
path, digest = sys.argv[1], sys.argv[2]
data = json.load(open(path))
data.update({"digest": digest, "pinned_at": datetime.date.today().isoformat(),
             "verified_by": "bin/freellmapi.sh update: candidate on a data copy passed health, auth and chat smoke"})
open(path, "w").write(json.dumps(data, indent=2) + "\n")
PY
  cmd_up
  log "updated to $latest_digest — commit core/freellmapi.lock to share the pin"
}

case "${1:-}" in
  up) cmd_up ;;
  status) cmd_status ;;
  update) cmd_update ;;
  logs) cd "$DIR" && exec docker compose logs -f ;;
  down) cd "$DIR" && docker compose down ;;
  render) render_compose "$(pinned_ref)" "$PORT" "$VOLUME" ;;
  -h|--help|help) sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//' ;;
  *) sed -n '9,16p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
