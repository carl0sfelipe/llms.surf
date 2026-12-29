# The arena orchestrator: time-flexible multi-track blind tournaments + HITL salvage

Milestone 4. `bin/arena_battle.py` runs one battle: the models are all asked at
once, the oracle judges, one repair round, blind labels, a pick. A real
tournament is not like that. Answers arrive on **different clocks** — a gateway
answers in seconds, a person takes an afternoon, a local runner is started when
the machine is idle — and the judge must still compare them blindly, against
the **same contract**, days later.

`bin/arena_orchestrator.py` runs that tournament. It **reuses** `arena_battle`
for everything that touches a contestant (copies, hidden-oracle overlay,
`apply_answer`, `run_oracle`, `judge_contestant`, `collect_answers`,
`preflight_models`, prompt building) and adds only what a tournament needs:
tracks with deadlines, a locked contract, a critic pass, a settle rule and a
salvage flow. Stdlib only; no new dependency; nothing leaves the machine
except the gateway calls a `gateway` track makes.

```bash
bin/arena-orchestrate.sh [--arena-dir D] [--telemetry-dir D] COMMAND …
  open TOURNAMENT_FILE [--id ID]       lock the contract, open the lanes
  status ID                            one JSON view (blind until decided)
  ingest ID                            judge new inbox files (external + human)
  run-track ID TRACK [--base-url U]    run a gateway or local track now
  close ID                             judge on-time arrivals, mark the rest missing, settle
  pick ID LABEL --by human|opus        decide between several passers, blind
  salvage ID LABEL --answer-file F --by human|opus
                                       re-judge an edited answer against the locked contract
```

One JSON object on stdout (`event`, …); errors as one JSON object on stderr
(`event: arena_orchestrator_error`, `kind`, `error`) and exit 1. `open`
refuses a tournament whose id already exists under the arena dir.

Tournaments live in `.dispatch/arena/` (default; `--arena-dir`):

```
<arena>/<id>.key.json            full state, model names included (the key)
<arena>/<id>.json                blind view: same state without the label -> model mapping
<arena>/<id>/prompt.txt          the prompt every track answers (arena_battle.prompt_text)
<arena>/<id>/inbox/<track>/<model-or-name>.txt   external and human answers (drop zone)
<arena>/<id>/local/<track>/answer.txt            where a local command writes its answer
```

## The tournament file

A small JSON **or** YAML-subset file (two levels: `key:` and a `tracks:` list
of flat maps; inline `[a, b]` lists; `#` comments; no nested maps inside a
track). Paths are relative to the tournament file.

```yaml
id: rename-friday                 # optional, [A-Za-z0-9._-]{1,64}; default: the file name
spec: specs/rename.spec.json      # required
workdir: ../repo                  # default "."
oracle_timeout: 120               # seconds, per oracle run
compose_budget: 0                 # tokens for the M3 composer on gateway tracks (0 = off)
critic:
  command: "grep -q newName src/example.ts && echo APPROVED"   # exit 0 = approved
  timeout: 60                     # seconds; also the critic-guard budget
  guard: critic-guard             # critic-guard (default) | hash
tracks:
  - name: gateway
    kind: gateway                 # FreeLLMAPI models through arena_battle
    models: [good-a, bad-c]
    deadline: +2h
  - name: arena-ai
    kind: external                # answer files dropped into inbox/arena-ai/<model>.txt
    deadline: "2099-01-01T00:00:00Z"
  - name: local
    kind: local                   # a shell command that writes {answer}
    model: llama-3                # the name recorded in telemetry (optional)
    command: "cd {workdir} && llama-runner --prompt-file {prompt} > {answer}"
    timeout: 600                  # seconds, per run
    deadline: +1d
  - name: human
    kind: human                   # a person drops inbox/human/<name>.txt
    deadline: +5d
```

- 1–8 tracks (a tournament is designed for 4 or 5), unique names.
- `deadline` is `+N[s|m|h|d]` counted from `open`, or an ISO-8601 timestamp
  (no timezone = UTC).
- A `gateway` track needs `models`; a `local` track needs `command`. The
  command runs with `cwd = workdir` **from the tournament file** — it is
  trusted configuration, never request input. Placeholders are literal
  `{prompt}`, `{answer}`, `{spec}`, `{workdir}` (plain text replacement, shell
  braces are left alone). It runs once per track (`run-track`); a second run is
  refused unless the first one failed before producing an answer.
- `open` also runs `arena_battle.check_oracle_strength` (an oracle that passes
  the untouched copy is refused here, as in a battle) and writes `prompt.txt`.

## Tracks and deadlines

| kind | source | how it is judged |
|---|---|---|
| `gateway` | FreeLLMAPI models via `arena_battle.collect_answers` | `run-track` asks every model, judges each one (one repair round as in a battle); labels follow model-id order |
| `external` | files in `inbox/<track>/<model>.txt` | `ingest`/`close` read new files; the file stem is the model name |
| `local` | a shell command writing `answer.txt` | `run-track` runs it, then judges the file; `model` is the recorded name |
| `human` | files in `inbox/<track>/<name>.txt` | like `external`; the stem is the person's name |

Per-track status: `waiting` (nothing judged yet), `judged`, `late` (an
arrival passed the deadline), `missing` (closed with nothing on time). The
blind view carries `remaining_s` per track and the declared deadline.

- Labels are **A, B, C… in arrival order**. Trickle-in arrivals make a
  shuffle impossible, so blindness comes from hiding the label→model mapping,
  not from shuffling.
- **Arrival time is the file's mtime** (ingest) or the start of the run
  (`run-track`). An arrival after the deadline is judged (the oracle result is
  information) but flagged `late`: it is recorded with `failure_trace.late`
  and can neither win nor enter the salvage queue.
- `close` ingests first, marks every still-`waiting` track `missing`, settles,
  and never waits for anything. `ingest` after `close` is refused.
- `ingest` is idempotent: a file already judged is skipped; stems must match
  `[A-Za-z0-9._-]{1,64}`.

## The locked contract

At `open` the tournament records, in `<id>.key.json` → `lock`:

- `spec_sha256` — the spec file;
- `files` — sha256 of every `backend_contract.files` path (resolved inside the
  workdir);
- `hidden` — sha256 of every file under the spec's `oracle.hidden_dir`.

`open` refuses a contract file that lives inside the hidden oracle dir. Before
**any** judging (`ingest`, `run-track`, `close`, `salvage`) the orchestrator
recomputes all three; a difference raises `ContractDrift` (a typed
`arena_battle.BattleError`, `kind: ContractDrift` on the CLI, naming the file
such as `hidden:check.sh`) and nothing is judged. Answers are therefore always
judged against the contract that was locked, whatever was edited since.
Restore the file and the command works again; the lock never updates.

Answers that touch hidden-oracle paths or any path outside
`backend_contract.files` are **discarded** by the existing `arena_battle`
checks (`path_not_allowed…`, `rename_not_allowed…`): no copy is made, nothing
is recorded, they cannot win and are not in the salvage queue.

## The critic pass

Every oracle **passer** is reviewed on a **fresh copy** (the workdir copied,
the answer applied, the hidden oracle overlaid) by the tournament's `critic.command`, run with
`cwd` = that copy. The critic is part of the spec's quality bar; the oracle
only proves the task was done. What the critic may do is bounded:

- `guard: critic-guard` (**default**). The copy is turned into a one-commit git
  repository (`.git` is excluded from every hash below), then the critic runs
  under `bin/critic-guard.sh run --target <copy> --task arena-<id>-<label>
  --budget <critic.timeout> -- bash -c <command>`. The guard's exit codes mean:
  `0` clean, `1` the critic failed (its output is the tail), `4` the copy
  drifted after dispatch (quarantine), `5` the critic wrote during the window,
  `124` budget blown, `2`/`3` the guard itself is broken or misused. Only `0`
  is an approval. `open` refuses `critic-guard` when `bin/critic-guard.sh` is
  missing (use `hash`).
- `guard: hash` (opt-in fallback, and the minimal read-only critic hook when
  the guard script cannot be used): the critic command runs directly and the
  copy is hashed (sha256 of every regular file) before and after.
- **In both modes** the copy is hashed before and after, and a modified copy
  voids the verdict: `critic_modified=true`, `critic_pass=false`, an
  `arena_critic_violation` event on stderr. A critic that rejects
  (`exit 1`, copy untouched) gives `critic_pass=false`, `critic_modified=false`.
  Either way the answer is **not eligible** (fail-closed). `critic_guard`
  records `none` (no critic), `hash` or `critic-guard`; `critic_tail` keeps
  the last 20 lines.

Critic-guard side effects, inherited from the script: a `critic-guard-v1`
event per run in the central ledger (`ORACFIT_CENTRAL_LEDGER`, else
`$ORACFIT_ROOT/ledger/ledger.jsonl`), window state under `~/.oracfit/critic-guard`
(`ORACFIT_GUARD_DIR`), and an **automatic incident** on quarantine/write
violation (`INCIDENTS_DIR`). Polling is `ORACFIT_GUARD_POLL_S` (default 0.5 s).
The tests set all of these to temp dirs.

For a repaired gateway answer the critic reviews the text the oracle saw (the
part after the `=== REPAIR ===` marker).

## Settle, pick, salvage

`close` (and `pick`/`salvage`) call `settle` over the eligible answers =
on time, not discarded, oracle pass, critic approved (or no critic):

| eligible | status | then |
|---|---|---|
| 1 | `decided` | `winner_label`, `picked_by = oracle` |
| several | `needs_pick` | a judge picks a **label** (`pick ID LABEL --by human|opus`); the blind view shows no model name until then |
| 0 | `salvage` | `salvage_queue` = every non-discarded, on-time answer (failing or critic-refused), in label order |

Telemetry (`lib_local_telemetry.record_run`, one row per answer) carries the
**track name in `hardware_tier`**, the model in `model`, `oracle_pass`,
`lost_battle`, `salvage_pick` and a `failure_trace` (`late`, `discarded`,
`critic_pass`, `critic_modified`, `reason`). `close` writes the rows when it
settles `decided` or `salvage`; a `needs_pick` tournament writes nothing until
`pick` (the winner gets `salvage_pick=true`, the other passers
`lost_battle=true`). A winning `salvage` adds its own row. Run ids are
`<id>-<label>` and `<id>-<label>-salvage`.

- `pick` is blind by construction: the judge decides from `status` (the blind
  view) and names a **label**; `--by opus` is an **attribution** (who
  decided), not a model call.
- `salvage ID LABEL --answer-file F --by …` re-judges an **edited** answer
  from the salvage queue against the locked contract: drift → `ContractDrift`,
  nothing judged; a path-touching edit → discarded (attempt recorded on the
  entrant, status stays `salvage`); still failing → attempt recorded
  (`salvage.attempts`, last oracle tail), status stays `salvage`; passing →
  `decided`, `salvaged=true`, `picked_by` = `--by`, telemetry row
  `<id>-<label>-salvage` with `salvage_pick=true`. A tournament that is not
  in `salvage` refuses the command.
- A late answer is never salvaged: the deadline is the rule, not a preference.

## Atomic salvage (`bin/lib_atomic_salvage.py`)

When nobody wins, each answer often still holds good pieces: one function
right, one broken SEARCH block that sank everything else, a whole-file rewrite
with the right header and the wrong footer. Atomic salvage recombines those
pieces across answers and judges each combination exactly like an answer.

**Atoms.** Every donor answer (on time, not discarded) is applied
**tolerantly** onto an in-memory copy of the locked base. A block, or a single
SEARCH/REPLACE pair, that does not apply is skipped and reported, and the rest
still counts. The result is diffed against the base:

| atom | what it is |
|---|---|
| `hunk` | a change to lines `[start, end)` of a base file; changes at most `MERGE_GAP` (2) equal lines apart stay one hunk |
| `file` | a whole new file (the path did not exist in the base) |
| `rename` | `old -> new`, carrying the new file's full content |

A whole-file answer yields hunks too, so its header and its footer can be
taken separately. Paths outside `backend_contract.files` never become atoms,
and a discarded answer (path toucher) never donates.

**Slots.** Atoms that overlap (same path, touching line ranges, or any
whole-path atom) are joined into one slot; slots never overlap each other.
Each slot offers its **alternatives** (one per distinct donor version, and
donors with identical atoms share one, e.g. `A=C`) plus `base`. Choosing one
alternative per slot therefore always gives a conflict-free composition.
Slot ids are `<path>:<start>-<end>` or `<path>:file`.

**Judging.** A composition is rendered as an ordinary answer (`RENAME` blocks,
then whole `FILE` blocks) and goes through the same path: lock re-verified
(drift → `ContractDrift`), path checks, the spec oracle on a fresh copy with
the hidden overlay, then the read-only critic. Each judged composition is
stored on the tournament as `K1`, `K2`, … with its choices, donors, diff,
oracle and critic results, and `eligible`.

**Auto salvage** (`auto-salvage ID [--budget N] [--keep-going]`, budget 1–50,
default 8 oracle runs) tries compositions in a fixed, deterministic order and
stops at the first eligible one:

1. `self:<L>`: each donor's own atoms (drops only the blocks that did not apply);
2. `majority`: every slot takes its most-shared alternative;
3. `fill:<P>+<Q>`: P's atoms, with Q filling the slots P left alone;
4. `drop:<L>@<slot>`: a donor's own atoms minus one slot.

A composition whose diff already lost (an entrant's or an earlier
composition's) is skipped without an oracle run.

**Human composition** (`compose ID --choose SLOT=ALT … --by human|opus`, or
`--choices-file` with a JSON object): a slot left out keeps the base; the
untouched base is refused; the same choices twice return the stored result
without a second oracle run. `atoms ID` prints the blind slot board.

**Nothing is decided automatically.** A passing composition is a proposal.
`compose-accept ID K<n> --by human|opus` re-verifies the lock and decides the
tournament (`winner_label = K<n>`, `salvaged = true`). Every donor then gets
one telemetry row `<id>-<label>-atomic-K<n>` with `salvage_pick = true` and
`oracle_pass = false`: its own answer failed, its atoms helped, and Auto Mode
counts a salvage pick as half a win.

## HITL salvage UI (`panel/arena.html`)

Same shell and look as `hitl.html` (`gui.css`, `gui.js` nav entry **Arena**
under *Agir*), no external assets, native buttons/selects/textarea (focusable,
Enter/Space on buttons, `aria-live` status line for every result).

- **List** (`arena.html`): id, status, spec, per-track status, answer count,
  winner once decided. Click → `#<id>`.
- **Detail** (`arena.html#<id>`): tracks as tiles with deadline and time left;
  one card per answer in label order — status badge, reason, critic verdict,
  `<details>` for oracle tail, diff, raw answer and critic tail; a **Pick**
  button per eligible card when `needs_pick`; when `salvage`, a textarea
  **prefilled with the raw answer**, a judge select (`human`/`opus`) and a
  **Re-judge** button; the last attempt's oracle tail under the card.
- **Atomic salvage** (when `salvage`): the skipped blocks per donor, then one
  card per slot with its alternatives **side by side** (radio + colored diff
  preview, the most-shared one preselected, `base` last), a **Judge this
  composition** button, a **Try combinations** button (auto-salvage, at most 8
  oracle runs per click) and every composition judged so far with an
  **Accept** button on the eligible ones.
- Model names appear only once the tournament is `decided`.

## The panel's security model

Routes in `bin/oracfit-panel-server.py` (lazy import of `arena_orchestrator`;
the panel starts without it). The existing auth (bearer/cookie) applies first
exactly as for every other `/api/gui/*` route.

| route | who | what |
|---|---|---|
| `GET /api/gui/arena` | local viewer only | list (same summary as the CLI) |
| `GET /api/gui/arena/token` | local viewer only | the per-process token (`secrets.token_urlsafe(32)`, generated at server start, never persisted or logged) |
| `GET /api/gui/arena/<id>` | local viewer only | blind view; `reveal_view` only when `decided` |
| `POST /api/gui/arena/<id>/pick` `{label, by}` | local **and** same-origin **and** token | `pick` |
| `POST /api/gui/arena/<id>/salvage` `{label, by, answer}` | local **and** same-origin **and** token | `salvage` with the edited text |

- *Local* = `client_address[0]` in `127.0.0.1`/`::1` (the existing
  `viewer_is_local` rule). A non-local viewer gets `403` on every arena route,
  reads included.
- *Loopback Host* = the `Host` header must name `127.0.0.1`, `localhost` or `::1`
  on every arena route, the token route included. DNS-rebinding guard: a
  hostile domain resolved to 127.0.0.1 arrives from a local socket with a
  matching `Host`/`Origin` pair, so the socket address and same-origin alone
  would let it read the token. Added in review.
- *Same-origin* = `Origin`, else `Referer`, must be `http(s)://<Host>` exactly
  (scheme and netloc). Absent, `null`, another host or port, or a non-http
  scheme → `403`: a cross-site form post never passes.
- *Token* = header `X-Arena-Token`, compared with `secrets.compare_digest`
  against the per-process value. A remote page cannot read it (the token route
  is local-only) and a restart rotates it.
- The gate runs **before the body is read**; a refusal closes the connection
  and answers `403 {"ok": false, "error": …}`. Then `id` must match
  `[A-Za-z0-9._-]{1,64}`, `label` one letter `A`–`Z`, `by` ∈ {`human`,
  `opus`}, `answer` a string for salvage (`400` otherwise); orchestrator
  refusals (unknown id, not `needs_pick`, drift, not in the salvage queue) are
  `409` with the message.
- **Nothing from the request is executed.** The edited `answer` goes through
  `arena_orchestrator.salvage` → the same `apply_answer` path-checked blocks and
  the spec's oracle in the request thread. The `local` command is tournament
  configuration read from disk, not from the request.
- Blind views strip the label→model mapping: entrant `model`, the inbox stems
  (`ingested` becomes `ingested_count`; a stem **is** the model name for
  external/human tracks) and a local track's `model`. A gateway track keeps its
  candidate `models` list, as `arena_battle` does: the set is public, which
  label is which is not.

## Tests

`bash tests/test-arena-orchestrator.sh` — 32 + 22 deterministic tests, temp dirs,
the `tests/test_arena.py` fake gateway on `127.0.0.1` (no real provider, no
network). Covers: the YAML subset, open refusals, lock + drift (contract
file, hidden file, spec file) with recovery, discarded path-touching answers,
late-cannot-win and missing-never-blocks, local command template (success,
failure, second-run refusal), needs_pick → pick telemetry with track names,
salvage (failed attempt, win, drift, empty, path-touching edit), the hash
guard (modifying / clean / rejecting critic) and **critic-guard itself** (a
clean critic is approved; a modifying critic is quarantined, creates one
incident in the isolated `INCIDENTS_DIR`, and the real `incidents/` is
untouched), the gateway track through `arena_battle`, the CLI's JSON and exit
codes, and the panel routes on a handler built without a socket (403 for
non-local, cross-origin and missing token; 200 for a valid pick and salvage).
`tests/test_atomic_salvage.py` (22) covers tolerant extraction, whole-file
answers split into hunks, hunk merging, renames and new files, disallowed paths,
slot grouping and shared alternatives, composition rendering, refused choices,
deterministic candidates, auto-salvage finding a composition no answer wrote,
accept + donor telemetry, manual compose and dedupe, drift refusal, path
touchers never donating, and the atomic panel routes (403/400/200/409).

## What is not done

- **No scheduling.** Tracks are run by commands (`ingest`, `run-track`,
  `close`); nothing polls deadlines in the background. Call them from cron or
  the panel when you want to.
- **No timing numbers.** How long a real tournament takes, with real models
  and a real critic, is not measured yet.
- **No critic override.** A critic that modifies the copy voids its own verdict
  and the answer cannot win; the only way out is a new tournament with a fixed
  critic command. There is no "approve anyway".
- **No pagination** of answers or tournaments (the arena dir is read whole;
  a tournament holds at most 26 labels, A–Z).
- **The lock covers the spec file, `backend_contract.files` and the hidden
  dir** — not `oracle.command` itself (it lives in the spec, so editing it
  drifts the spec hash) and not the workdir's other files.
- **Panel writes run the oracle in-process**, in the request thread, under the
  tournament's `oracle_timeout`; a slow oracle holds that request.
- `--by opus` is attribution only; no model is asked to pick.
- **Atomic salvage is text-level, not semantic.** Atoms are line hunks; it
  does not know that two hunks in different slots depend on each other (a
  function and its only caller). The oracle catches a broken combination; it
  does not pick the minimal one. `majority` can carry atoms the fix did not
  need, so review the diff before accepting.
- **No auto-accept.** Even a single eligible composition waits for a human
  or `--by opus`.
- **Only the judged text donates.** For a repaired gateway answer that is the
  repair; the first attempt is not mined.
