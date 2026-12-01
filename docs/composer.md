# The composer: three local paths into one prompt

Milestone 3. Before a model receives a task, `bin/lib_composer.py` decides
what it should know, from three **local** paths, deterministically, within a
token budget, with provenance on every injected line. **Nothing leaves the
machine**: no embeddings service, no remote call, no new dependency (stdlib
only).

```
compose(spec, model, budget_tokens) -> ComposedContext
```

```bash
bin/compose.sh --spec FILE --model ID [--budget N] [--telemetry-dir D]
              [--vaccines-dir D] [--library-dir D] [--docs-dir D] [--workdir D]
```

One JSON log on stdout: the composed context (rendered text, items, decision
log, `runner_args`); errors as JSON on stderr.

## The three paths

| # | Path | Module | Reads | Produces |
|---|---|---|---|---|
| 1 | Dynamic RAG | `bin/lib_rag.py` | the spec's `backend_contract.files` (in the workdir), the spec library (community + local, **never quarantine**), `docs/` | BM25-ranked chunks |
| 2 | Model as a Memory (MAM) | `bin/lib_mam.py` | `failure_trace.reason` in `.dispatch/telemetry/runs.jsonl` | short, factual pitfall notes with counts |
| 3 | Vaccines | `bin/lib_vaccines.py` | telemetry failure traces → candidates; a human-edited registry | corrective instructions (prompt) or declared adapters |

### 1. Dynamic RAG (`lib_rag.py`)

- **Chunking** by lines, at most 20 lines per chunk, never across files. The
  chunk id is `path:start-end` (1-based, inclusive), so the same file content
  always yields the same ids. `src/example.ts:1-20`, `docs/composer.md:41-60`.
- **Ranking**: Okapi BM25 (`k1=1.2`, `b=0.75`) over lowercase word tokens.
  Ties are broken by chunk id, ascending. A chunk that matches no query term is
  never returned.
- **Query** = the spec's `backend_contract.interface` plus its `constraints`,
  nothing else.
- **Quarantine is never read**, not even if a quarantined path is handed in:
  the corpus is built from `community_entries()` and `local_entries()` only,
  and every entry is re-checked against `is_quarantine_path`.
- Under `docs/`, the `research/`, `stories/` and `go-live/` subdirectories are
  skipped: they are narratives and dated records, not guidance.

### 2. Model as a Memory (`lib_mam.py`)

For `(model, task_class)` the last 20 runs are read and their reasons are
clustered by prefix (`search_matched_0_times`, `oracle_fail`,
`search_matched_N_times` with N>0 → one cluster, ...). Each cluster becomes one
note with its counts:

> 3 of your last 5 attempts on MECANICO_TRANSFORM: your SEARCH text was not
> found verbatim in the current file; copy it exactly from the lines shown.

Rules that keep the notes honest:

- **Only reasons about the model's own output.** `gateway_error`,
  `rerouted_to`, `oracle_timeout` and `repair_unavailable` are infrastructure;
  the model cannot learn from them and is never blamed for them.
- **Cold start = no notes.** A model with fewer than 3 own-output failures in
  the window gets an empty list. Nothing is invented, no generic tips.
- Every note carries `count`, `of` and `window`, so it can be verified against
  `runs.jsonl`.

### 3. Vaccines (`lib_vaccines.py`)

What a **vaccine** means here: a **reviewed corrective instruction**, or a
**declared adapter**. Both live in a registry a human writes.

- `collect()` scans telemetry failure traces (own-output reasons only) and
  proposes **candidates** to `.dispatch/vaccines/candidates.jsonl`:
  `{id, task_class, pattern, evidence_n, models, status: "candidate"}`.
  A candidate is a proposal; **nothing reads it at compose time**.
- A human promotes a candidate into `.dispatch/vaccines/registry.json` with a
  `kind`:
  - `prompt` — `{id, task_class, kind, instruction, models?}`. A corrective
    instruction the composer injects as text.
  - `adapter` — `{id, task_class, kind, path, runner_flag, models?}`. A
    LoRA/adapter **file path** plus a runner flag template, e.g.
    `"--lora {path}"` for llama.cpp. The composer only **declares** it: it
    hands the formatted flag to a local runner through `runner_args`.
- The registry is **validated before any use** (`validate_registry`): ids are
  unique and well-formed, `task_class` is known, a `prompt` entry has a
  non-empty instruction, an `adapter` entry's file **exists on disk** and its
  `runner_flag` contains `{path}`. An invalid registry is a compose **error**,
  never a silent skip.

```bash
python3 bin/lib_vaccines.py collect   [--telemetry-dir D] [--vaccines-dir D] [--min-evidence N]
python3 bin/lib_vaccines.py validate  [--vaccines-dir D]
python3 bin/lib_vaccines.py promote --candidate ID --kind prompt   --instruction "..." [--vaccines-dir D]
python3 bin/lib_vaccines.py promote --candidate ID --kind adapter  --path FILE [--runner-flag "--lora {path}"]
```

`promote` validates the entry with the same rules as the whole registry
**before** writing anything.

## Budget, order, provenance

Sections are filled in priority order: **vaccines (prompt kind) → MAM notes →
RAG chunks**.

- Fill by priority until the budget is reached. Within a section, items are
  taken in their own order (vaccines in registry order, notes most-frequent
  first, chunks by BM25 rank). The **first item that does not fit ends that
  section and every one after it** — nothing behind a dropped item is pulled
  forward, because the order *is* the ranking and skipping would silently
  re-rank.
- **A chunk is never cut in half.** An item is injected whole or reported as
  dropped.
- **`tokens_est` is an estimate: chars / 4, rounded up.** It is not a
  tokenizer count. The budget is enforced against the estimate; the real
  tokenizer of a given model may count differently. Treat the budget as a
  ceiling in estimated tokens, and keep a margin.
- **Provenance on every line.** Each item carries `source` (`vaccine:<id>`,
  `mam:<model>`, `rag:<contract|library|docs>`), `id` (vaccine id, note
  cluster, or chunk id `path:start-end`), `tokens_est`, `why` (one line:
  "reviewed registry entry", "3 of 5 local runs failed this way", "BM25 rank
  1, score 96.88") and the exact `text` injected.
- **Decision log.** Every candidate item is logged as `injected` (with its
  priority) or `dropped`, with the reason `no_fit` (the first item that did
  not fit) or `budget_exhausted` (everything after it).

### Deterministic

Same inputs → byte-identical output. No clocks, no randomness, no environment
reads in any of the four modules (the test suite asserts this by AST). Chunk
ids, tie order, section order and the decision log are all a pure function of
(spec, model, workdir files, library, docs, telemetry, registry).

## `runner_args`

Adapter vaccines that match `(task_class, model)` become `runner_args`, e.g.
`["--lora /path/to/fix.safetensors"]`. **Remote models get an empty list**: an
adapter cannot be applied to a model one does not run. A model is treated as
local when its id contains one of `local`, `llama`, `qwen`, `gguf`, `mistral`,
`phi`, `gemma`, `deepseek`, `tinyllama` (case-insensitive). This is a hint,
not a guarantee; the runner is responsible for applying the flag.

## Arena integration (opt-in)

`bin/arena_battle.py` gains `--compose-budget N` on `run` and `prompt`:

- **Default 0 = off.** Existing behaviour and tests are unchanged: the prompt
  is exactly what it was.
- With `--compose-budget N`, the composed context is **prepended to the
  system prompt** (before "You edit code. Output only edit blocks."); the
  task itself (user message) is untouched.
- Memory and vaccines are **per model**, so each contestant gets its **own**
  composed context in a battle.
- `prompt` also needs `--model ID` when composing (the context is per model).

## What is NOT done here

- **No training.** Nothing trains, fine-tunes, merges or downloads a weight.
  An adapter entry is a *declaration* (a path and a flag); this milestone
  changes no parameters and makes no claim about any weight.
- **No remote calls.** No embeddings API, no vector store, no HTTP. BM25 over
  local text is the whole of retrieval.
- **No claim of measured improvement.** Whether composing a context raises a
  model's oracle pass rate is **not measured yet**. The arena records runs to
  telemetry either way; that is where such a measurement would come from.
- **No automatic promotion.** Candidates never reach a prompt until a human
  promotes them with a `kind`.

## Tests

`bash tests/test-composer.sh` (33 tests, temp dirs only, no network):
BM25 ranking and tie order, stable chunk ids, quarantine never retrieved,
MAM excludes infra errors and is empty on cold start, vaccine candidates from
synthetic traces, an adapter entry with a missing file refused, the budget
respected without cutting chunks, byte-identical output across runs, and the
arena `--compose-budget` flag off by default.
