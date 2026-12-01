# FreeLLMAPI sidecar

llms.surf uses [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi) (MIT) as the executor
for free-tier models and blind battles. It is **not forked**: the upstream image runs as a
managed sidecar, so every upstream release can be adopted without merge conflicts.

| Piece | Where |
|---|---|
| Pinned image digest | `core/freellmapi.lock` |
| Start / status / update / logs / stop | `bin/freellmapi.sh up\|status\|update\|logs\|down` |
| Panel page | `panel/freellmapi.html` (`/api/gui/freellmapi`, read-only) |
| Client and battles | `bin/lib_freellmapi.py`, `bin/arena_battle.py` |

## Security model

- Published on `127.0.0.1` only; non-root user; all Linux capabilities dropped; no privilege escalation.
- Provider keys are entered in the FreeLLMAPI dashboard and stored **only there**, encrypted at rest
  with `ENCRYPTION_KEY` from `~/freellmapi/.env` (mode 600 — back it up).
- llms.surf reads one secret: the gateway's unified key, from `~/.config/llms.surf/freellmapi.key`
  (mode 600). Never from an environment variable (incident E5). The panel reports only whether that
  file exists and whether its mode is private.
- Law L5: `freellmapi` must be added to `data/free-provider-allowlist.json` by a human.
- Outbound traffic: prompts go to the provider of the model that answers; the gateway also pulls its
  model catalog from `api.freellmapi.co` every 12h (no prompts, no keys, per upstream).

## Updating

`bin/freellmapi.sh update` pulls `:latest`. If the digest changed it backs up the data volume to
`~/freellmapi/backups/`, starts a **candidate** on `127.0.0.1:3091` with a copy of the data, and
requires: health OK, `/v1/models` refusing an unauthenticated call, and (when the gateway key file
exists) one ready model answering a one-word chat. Only then is the lock bumped and the main
gateway restarted. A failing candidate changes nothing. Commit `core/freellmapi.lock` afterwards.

Contributing upstream (for example, a way to pin a request to one model with no fallback) is
preferred over patching a fork.
