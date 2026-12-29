# Delegations — one to-do list of everything handed to an agent

Page: `panel/dispatches.html` (menu: Despachos). API: `GET /api/gui/delegations` (the list) and
`GET /api/gui/delegations/<id>` (one, with its thoughts and calls). Code: `bin/lib_dispatches.py` (joins
every source), `bin/lib_delegations.py` (the store and the queue), `bin/lib_mcp.py` (the connector),
mounted by `bin/oracfit-panel-server.py`. How the pages fit together: [one-panel.md](one-panel.md).

Each row is one delegation: title, agent/model, state (`queued`, `running`, `done`, `failed`),
its steps with times, and the agent's reasoning notes. The page refreshes every 4 seconds.

## Sources (each declared on the page, present or absent)

| Source | Where | What it gives |
|---|---|---|
| store | `<workdir>/.dispatch/logs/delegations.jsonl` | items opened through the connector (`track`, `delegate`) |
| dispatch | `<workdir>/.dispatch/logs/events.jsonl` | for a `delegate` item: run started, attempts, oracle verdict, thinking |
| agy-ponte | `--agy-queue DIR`, `ORACFIT_AGY_QUEUE`, or `~/agy-ponte` if it exists | the Antigravity git queue, read-only, one queue per machine (`tarefas/` = default machine, `tarefas-<machine>/`): queued / running / done / failed per task file, plus the quota left from `_cota.json` |

## The llms.surf connector (MCP)

`POST /mcp` on the same address as the panel speaks MCP (Streamable HTTP, JSON answers).
Tools: `delegate`, `track`, `step`, `finish`, `status`, `events`, and for the Kanban `boards`, `card`,
`card_update`.

- `track` / `step` / `finish`: an agent that works somewhere else (a cloud chat, a thread) reports
  its own work, so it shows up in the list as it goes. `step` with `kind: "thinking"` adds reasoning.
- `delegate`: starts a real dispatch on the panel's machine through the same path as the GUI form
  (`oracfit daemon` + `bin/oracfit-dispatch-gui.sh`). Only when the panel runs with
  `--enable-dispatch`; the spec must have an `## Oracle` section.

Auth: same token as the panel (`--auth-token`). Bearer header or cookie work; because claude.ai
custom connectors take only a URL, the token can also be the last path segment:
`https://<panel address>/mcp/<token>`. The server never logs the token. Treat that URL as a secret.

Add it to Claude: claude.ai → Settings → Connectors → Add custom connector → paste that URL.
New chats and threads then see the llms.surf tools.

## Antigravity adapter

`adapters/antigravity/` runs `agy -p … --output-format json`, the same call the queue uses.
Before a model can be used, it needs a `model-registry.json` entry with `cli_hints.agy`, measured
on the machine that has `agy` (`fluxos/verify/SKILL.md`). See `adapters/antigravity/DISCOVERY.md`
for what is proven and what is not yet (live streaming of reasoning).

Test: `bash tests/test-delegations.sh`.

## Owner actions, live feed, objectives

- **Actions** (task page `task.html?id=…` and the lists): start (moves a parked task into the queue), retry (removes the queue's
  error file), message (new task on the same queue pointing at the original and its answer),
  discard (moves the task file to `descartadas/` in the queue repo; never deletes; refused while
  running). Each is one commit pushed to the queue repo, under the queue runner's own git lock.
  Off unless `ORACFIT_AGY_ACTIONS=1` is set for the panel service. POST
  `/api/gui/delegations/action` needs the session, the `X-CSRF-Token` from `/api/gui/csrf`, and a
  same-site `Origin`; discard also needs `confirm: true`. Every attempt goes to
  `<logs>/delegation-actions.jsonl`.
- **Live feed**: the queue runner writes `<answers dir>/<name>.live.jsonl` while a task runs.
  `GET /api/gui/live?id=…&offset=N` returns the whole lines after byte N. The task page reads the same
  log through the detail endpoint, every 3 s while the task runs. Field names are read in English
  or the queue's Portuguese (`t`/`ts`/`hora`, `type`/`tipo`, `content`/`texto`/`conteudo`; the runner's format is in the queue README). Running tasks carry
  `live_tail` (last 3 events) for the home cards.
- **Objectives**: `objetivos.yml` at the root of the queue repo, plan > objective > task. A task
  may list queue task names under `delegacoes`; its state then follows them (failed → blocked,
  running → doing, queued → queued, all done → done). `GET /api/gui/objectives`, page
  `objectives.html`.

## Fronts, media gallery and review

- **Fronts**: `GET /api/gui/fronts`, page `fronts.html`. One card per plan of `objetivos.yml`: the
  queue tasks it links that run now (with the last live event), the ones queued or failed, what came
  out last (answers and media, newest first) and how many items wait for the owner. Queue tasks that
  no plan names go to one card without a front.
- **Gallery**: `GET /api/gui/media`, page `media.html`. Every video, image and audio file of
  `<answers dir>/midia/` on each machine queue and of the folders in `ORACFIT_MEDIA_DIRS`
  (separated by `:`). A file belongs to the queue tasks whose name starts with the same number
  (`030-chamada-v2.mp4` → `030-…`), so it reaches a front through them. Only the extensions the
  server knows are media; anything else in those folders is neither listed nor served.
- **Files**: `GET /api/gui/media/file?path=…` serves a file only when its real path is inside one
  of those folders — a link that points elsewhere resolves outside and is refused (403). One
  `bytes=` range answers 206, past the end 416.
- **Review**: `POST /api/gui/media/review` with `{path, decision: approve|reject, note}` needs the
  session, `X-CSRF-Token` and a same-site `Origin`. Each decision is one line in
  `<logs>/media-reviews.jsonl` (`ts`, `path`, `sha256`, `decision`, `note`). The state of a file is
  the last decision recorded for its sha256: a new or changed file is pending again, and an identical
  copy shares the state. The queue is never written.
- **Waiting for the owner** (`waiting` in `/api/gui/home` and in `/api/gui/fronts`, the block at the
  top of the home page and of Frentes): media without a decision, plus tasks that stopped on a
  question for the owner — a queue answer whose last line is a question, or an oracfit run whose
  last event is `run_finished` with status `owner_question`.

Tests: `bash tests/test-media.sh`.

## Subscription cockpit (Pacing Governor phases 1–2) and provider keys

- `bin/lib_pacing.py`: the JSON contract (`schema_version` 1.0, `subscriptions[].windows[]`), a
  resilient reader that keeps the last valid state and flags old telemetry, and the pure math:
  useful quota, target and current pace, PI, tank ETA, zones, effective PI = worst window.
- `bin/lib_pacing_sources.py`: the owner's file (`ORACFIT_SUBSCRIPTIONS` or
  `~/.config/llms-surf/subscriptions.json`; without it `data/subscriptions.example.json`, labelled
  as an example) plus real Antigravity quota from each queue's `_cota.json`, with the burn rate
  measured from that file's git history (marked as estimated).
- `panel/subscriptions.html` + `panel/cockpit.js`: one card per subscription, one gauge per window
  (green sweet spot at 12 o'clock), "Seca em / Reset em", the governing window marked.
- `panel/keys.html` + `bin/lib_secrets.py`: one field per provider (`data/providers.json`), saved to
  `ORACFIT_SECRETS_FILE` or `~/.config/llms-surf/secrets.env` (0600, 0700 dir, atomic write). The
  value is never sent back: the list shows only configured / last 4 characters / when saved. Test
  button: the provider's HTTPS endpoint (status code only) or its CLI (exit code only). Every
  change goes to `<logs>/keys-audit.jsonl` without the value.
Tests: `bash tests/test-pacing.sh`.
