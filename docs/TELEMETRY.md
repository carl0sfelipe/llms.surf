# Telemetria — Oracfit

## O que é coletado

Apenas agregados de execução:

- `run_id`, `mode` (flash, frontier), `result` (ok, fail, softfail)
- `flash_work_s`, `frontier_wait_s` (duração em segundos)
- `oracle_exit`, `attempt`, `classify`

## O que NÃO é coletado

- Código fonte, secrets, variáveis de ambiente, caminhos absolutos
- Full spec body, the full log file (only a 40-line `log_tail`), or intermediate payloads

## Arquivo de uso

O escritor `bin/emit-usage-feedback.sh` grava uma linha por dispatch em:

```
.dispatch/usage/usage.jsonl
```

O diretório padrão é o de uso do repositório. `ORACFIT_USAGE_DIR` redefine
esse diretório. Cada linha é um objeto JSON com os campos `ts`, `source`,
`task`, `result`, `mode`, `exit_code`, `workdir`, `spec`, `spec_sha256`,
`spec_bytes`, `oracle`, `host`, `user`, `uname`, `pwd`, `harness`,
`term_program`, `git_head`, `git_branch`, `git_dirty`, `logs`, `log_tail`,
`dispatch_env` e `extra`.

Registros em markdown também podem aparecer em `incidents/uso/` (diretório
`ORACFIT_USO_DIR` se definida).

### `logs` and `log_tail`

`logs` lists every task log under `LOG_DIR`: each entry is `path|size;`.
The writer matches `<task>-*.log` and `dispatch-<task>.log`. A log whose
mtime cannot be read stays in this index, with its size; it is never
chosen as the newest log.

`log_tail` is the tail (the last 40 lines) of the newest task log. The
usage report's `latest_log` row in the context table points at that same
file (not `—`).

mtime is read with the `stat` form detected once on the machine:
`stat -c %Y` when that form works on a known file, otherwise `stat -f %m`.
The two forms must not be chained inside a value capture: on GNU
coreutils the BSD form (`stat -f`) prints filesystem status to stdout, the
captured value is no longer an integer, the `-ge` comparison fails, and
no log is ever chosen.

### Slot `extra`

`extra` é sempre um objeto JSON. Se o `--extra-json` parseia como objeto,
esse objeto vai no slot como está. Se o texto não parseia, ou parseia mas
não é objeto, o slot vira `{"raw": "<texto original>"}`. Texto cru nunca
entra no slot.

### Keys the simple dispatch adds to `extra`

`bin/ledger-finalize.sh` writes `runner_exit`, `oracle_status`, `duration_s`
and `session_id`, plus the token counters a source reported for the run:
`tokens_input`, `tokens_output`, `tokens_cache_read`, `tokens_cache_write`. A
counter that no source reported is left out, never written as zero.

### Slots `mode` e `exit_code`

São um inteiro JSON ou `null`. Texto que não é inteiro vira `null` — a
linha continua parseando.

### Arquivo de rejeitadas

Antes do append, a linha montada é validada. O que não parseia **não**
entra em `usage.jsonl`: vai para `usage.jsonl.rejected` no mesmo
diretório, uma linha por rejeição, cada uma um objeto JSON com o motivo
e o texto original. O escritor avisa no stderr e continua — o incidente
em markdown ainda é gravado.

## Reparo da base

```
python3 bin/oracfit-usage-json.py repair <arquivo> [--in-place] [--out <arquivo>]
```

Lê linha a linha. Linha que já parseia como objeto sai byte a byte. Linha
da classe "dados extras" (chave sobrando depois do valor) é cortada no
fim do primeiro valor JSON completo de nível superior e revalidada. Linha
que não pode ser reparada vai para `<arquivo>.unrecoverable` e aparece no
relatório. Nenhuma linha some em silêncio: reparadas + irrecuperáveis =
as que não parseavam.

Saída padrão: `<arquivo>.repaired`. `--out` define o caminho. `--in-place`
grava no próprio arquivo depois de copiar o original para `<arquivo>.bak`.
Rodar o reparo sobre a saída já reparada não muda nada.

O relatório no stdout conta: total, já parseavam, reparadas, irrecuperáveis.

## Desativação

| Variável | Efeito |
|---|---|
| `ORACFIT_TELEMETRY=0` | Desliga toda coleta |
| `DISPATCH_USAGE_FEEDBACK=0` | Desliga o escritor de uso |
| `ORACFIT_USAGE_DIR` | Diretório de `usage.jsonl` e `usage.jsonl.rejected` |
| `ORACFIT_USO_DIR` | Diretório dos incidentes de uso em markdown |
| `LOG_DIR` | Diretório de logs do dispatch |

## Envio remoto (opcional)

Se a env var `ORACFIT_TELEMETRY_URL` estiver definida, os registros são
enviados via POST para a URL fornecida. Falhas de rede são ignoradas
(fail-open). Nenhuma URL remota é hardcoded. Durante desenvolvimento do
harness, apenas o arquivo local é escrito por padrão.

## Universal telemetry (llmsurf.event.v1)

Any harness can emit `llmsurf.event.v1` events (JSON Lines, schema in
`core/telemetry/schema.json`) to a local collector. Everything stays in
`~/.local/share/llmsurf/`: `telemetry/<org>/<project>/<YYYY-MM-DD>.jsonl`, heavy content in
`payloads/<sha256>.json`, the spool in `spool/`, the Codex cursor in `cursors/`.

| Variable | Effect |
|---|---|
| `LLMSURF_CAPTURE` | `metadados` (default, metadata only, no text), `tracos` (errors and stack traces, redacted), `completo` (prompts and outputs, redacted) |
| `LLMSURF_ORG` / `LLMSURF_PROJECT` | organization (default `local`) and project (default: git root of the cwd) |
| `LLMSURF_DOMAIN_TAGS`, `LLMSURF_SPEC_REF` | domain tags (csv) and the spec of the work, added to the events |
| `LLMSURF_COLLECTOR_URL` | default `http://127.0.0.1:4318` |
| `LLMSURF_TELEMETRY_URL` | optional remote sending (fail-open); without it nothing leaves the machine |
| `LLMSURF_HOME` | replaces `~/.local/share/llmsurf` |
| `ORACFIT_TELEMETRY=0` | turns everything off (hooks, emitter, collector, importer) |

Redaction runs before anything is stored, at every level: known key and token patterns, high
entropy strings, e-mails, `SENSITIVE_NAME=value` pairs, values of sensitive environment variables;
`$HOME` becomes `~`. An unknown (or 0) `cost_usd` is always `null`.

```
bin/llmsurf-collector                 # HTTP on 127.0.0.1:4318 (POST /v1/events, /v1/logs, /v1/metrics OTLP http/json)
bin/llmsurf-collector --file f.jsonl  # import JSONL (or - for stdin)
bin/llmsurf-collector --drain         # process the spool again
bin/llmsurf-collector --usagebar      # one quota usage event (ai-usagebar usage --json)
```

With no collector running, the adapters write to the spool and the collector drains it when it
starts and every 30 s. There is no systemd service: start the collector by hand.

Install, one line per harness (`$REPO` is this repository):

- **Claude Code**: `claude plugin marketplace add $REPO/adapters/claude-code/telemetry && claude plugin install llmsurf-telemetry@llmsurf-local --scope user`. For real tokens and cost, merge `adapters/claude-code/telemetry/settings-otel.json` into `settings.json`.
- **OpenCode**: `cp $REPO/adapters/opencode/telemetry/{llmsurf-telemetry.ts,emit.py,llmsurf_telemetry.py,schema.json} ~/.config/opencode/plugin/`
- **Codex**: `python3 $REPO/adapters/codex/telemetry/import_sessions.py` (incremental, with a cursor)
- **Any script**: `bin/llmsurf-emit tool_result --session S --harness outro --tool make --ok true --duration-ms 840`
- **llms.surf dispatch**: emits one `session_end` per dispatch in `bin/emit-usage-feedback.sh`, besides `usage.jsonl`.

The adapters carry a copy of the library. After editing it, run
`bash adapters/claude-code/telemetry/sync-lib.sh`; `tests/telemetry` fails when the copies drift.

`bin/llmsurf-dataset export --org acme --desde 2026-12-01 [--project P] [--out DIR] [--com-payloads]`
writes `<out>/<domain>/{sessions,errors}.jsonl` and `manifest.json`. There is no oracle here:
`oracle_exit` is `null` and `label` is a heuristic (1 when no tool error was left unsolved).

## Local empirical store (Smart Auto Mode, Milestone 1)

`bin/lib_local_telemetry.py` keeps per-run outcomes for routing, 100% local:

- `.dispatch/telemetry/runs.jsonl` — append-only, one redacted record per run
  (`run_id`, `task_class`, `model`, `effort`, `model_family`, `model_size_b`,
  `hardware_tier`, `oracle_pass`, `latency_ms`, `salvage_pick`, `lost_battle`,
  `failure_trace`, `ts`).
- `.dispatch/telemetry/index.json` — deterministic aggregate per
  `task_class|model`, and per `task_class|model|effort` when the effort is
  known, rebuilt on every write.
- `bin/dispatch-mode.sh` writes one record per judged attempt, in every mode.
  A quota or rate-limit failure is not a judged attempt.
- No network code at all (it never reads `ORACFIT_TELEMETRY_URL`); secrets,
  tokens and absolute host paths are redacted before writing.
- `ORACFIT_TELEMETRY=0` disables it; `ORACFIT_TELEMETRY_DIR` moves it.

`bin/classify_auto.py` (also `bin/classify-dispatch.sh --auto --spec FILE`)
reads this index to choose a model and an effort per task class
(`docs/routing.md`). A stage with `model_ref: auto` runs what it chose. In other
modes `ORACFIT_CLASSIFY_AUTO=1` only logs the choice and exports it as
`ORACFIT_AUTO_MODEL`; the mode keeps its own model.
