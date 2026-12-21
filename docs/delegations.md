# Delegations — one to-do list of everything handed to an agent

Page: `panel/delegations.html` (sidebar, "Observar" group → Delegations). API: `GET /api/gui/delegations`.
Code: `bin/lib_delegations.py` (the list), `bin/lib_mcp.py` (the connector), mounted by
`bin/oracfit-panel-server.py`.

Each row is one delegation: title, agent/model, state (`queued`, `running`, `done`, `failed`),
its steps with times, and the agent's reasoning notes. The page refreshes every 3 seconds.

## Sources (each declared on the page, present or absent)

| Source | Where | What it gives |
|---|---|---|
| store | `<workdir>/.dispatch/logs/delegations.jsonl` | items opened through the connector (`track`, `delegate`) |
| dispatch | `<workdir>/.dispatch/logs/events.jsonl` | for a `delegate` item: run started, attempts, oracle verdict, thinking |
| agy-ponte | `--agy-queue DIR`, `ORACFIT_AGY_QUEUE`, or `~/agy-ponte` if it exists | the Antigravity git queue, read-only, one queue per machine (`tarefas/` = default machine, `tarefas-<machine>/`): queued / running / done / failed per task file, plus the quota left from `_cota.json` |

## The llms.surf connector (MCP)

`POST /mcp` on the same address as the panel speaks MCP (Streamable HTTP, JSON answers).
Tools: `delegate`, `track`, `step`, `finish`, `status`, `events`.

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
