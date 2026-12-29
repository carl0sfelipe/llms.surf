# One panel: what each page reads, and how a change on one shows on the others

The panel grew page by page, and each page read its own file. A dispatch made through the queue never
reached the page called Despachos, which only knew the old runner's ledger; a decision taken in one
place kept waiting in another. This is the map after the pages were joined, and what is still apart.

## The rules

1. **One list of dispatches.** `bin/lib_dispatches.py` joins every place where an agent runs. Pages ask
   it, never a source. A new kind of agent becomes visible everywhere by being added there.
2. **One place that says what waits for the owner.** `lib_archive.open_things`, served at
   `/api/gui/open`, page `pending.html`. The counts on the other pages follow the same rules.
3. **One way to let something go.** `<logs>/archive.jsonl` (`bin/lib_archive.py`). Every list and every
   count reads it. Nothing is deleted, everything can be undone, and work that moves again after being
   let go comes back by itself. A running dispatch is never hidden.
4. **Every write announces itself.** Pages write with `postPanel` or `postJSON` (`panel/gui.js`), which
   fire `panel:changed` on this tab and on the others; each page reads again when it hears it. A page
   that writes in another way must call `panelChanged()`.
5. **Nothing passes for work that is not running.** A card is in `doing` only while one of its
   dispatches is alive, and a queue that went silent is said out loud.

`tests/test-one-panel.sh` holds these rules: it does one thing on one page and reads the others.

## Divided by project

The panel is one place for all the work, and a game, a shop or the panel itself is one project in it.
`bin/lib_projects.py` keeps the registry (`<logs>/projects.jsonl`, append-only): which boards, folder
names and memory names belong to each. A board nobody claimed is a project by itself. A dispatch goes
with its card, or else with its folder; what matches nothing is listed apart on
`projects.html`, where one tap says whose it is, for what exists and for what comes later.

`board.html?id=all` is every board in one. Nothing is stored for it: each card is read from its own
board and written back there, so the two views cannot disagree. A board with columns of its own fits in
the common ones (its last column is done, the others wait), and the order inside a project is only
changed on the project's board. The project chosen on one page holds on the others
(`ProjectPick`, `panel/gui.js`).

## The pages

| Page | Reads | Writes | Before |
|---|---|---|---|
| Agora `home.html` | dispatches, waiting counts, health | let go | counted old failures for ever |
| Projetos `projects.html` | registry + everything below, per project | the registry | did not exist |
| Kanban `board.html` | `<logs>/boards/*.jsonl` + dispatches + plan pace | cards, decisions, hand to an agent, link | lived outside the panel |
| Despachos `dispatches.html` | the one list | start, retry, let go | only the old runner's ledger: nothing newer than the last run made with it |
| One dispatch `task.html` | session, live log or steps, whichever knows more | retry, message, let go | request and answer only |
| Espera por você `pending.html` | everything open, from every source | let go one by one, by group or by season | did not exist |
| Votar `vote.html` | rounds | votes, let go | a round could not be refused |
| Galeria `media.html` | media + reviews | reviews, let go | same |
| Frentes `fronts.html`, Objetivos `objectives.html` | `objetivos.yml` + dispatches | close a plan | a finished campaign stayed open |
| Passo a passo `passos.html` | owner's to-dos, old runner's failures, specs | choices | said "all done" while other pages had things waiting; now it counts them |
| Cockpit `subscriptions.html` | quotas, balances, activity, waste | – | measured the pace but did not warn |
| Delegações `delegations.html` | – | – | the same thing as Despachos under another name; now it leads there |

Still reading only their own file: the failures of Passo a passo (old ledger), Execução ao vivo
(`events.jsonl`), Modelos e uso, Incidentes, Anéis, Arena and Lista do projeto.

## Where an agent runs, and what the panel sees of it

| Source | Id | Thoughts and calls |
|---|---|---|
| queue task | `agy:<machine>:<name>` | from its live log, or from its OpenCode session when it has one |
| parked queue task (`prontas*/`) | `ready:<machine>:<name>` | none: not started |
| OpenCode session on this machine | `oc:<machine>:<session>` | all (`bin/lib_sessions.py`, reads `opencode.db` read-only) |
| transcript in the Claude Code format, any model (`ORACFIT_TRANSCRIPTS`) | same | all (`bin/lib_transcripts.py`): the way a loose queue of another plan becomes visible |
| OpenCode session on another machine | same | all, sent by `bin/session-report.py` |
| any agent, any machine, recorded by an AI Memory server | `mem:<session>` | requests, answers and calls; it does not record thoughts (`bin/lib_memory.py`) |
| connector (`track`, `delegate`) | `d-…` | what the agent reports |
| old runner | `run:<id>`, `led:<hash>` | its events |

A session opened by a queue task is folded into that task. Secrets are masked before anything is stored
or shown.

`bin/session-report.py` runs on the other machine, with the panel's address and token, and posts what
changed to `POST /api/agent/session` (Bearer token only, so a page in the owner's browser cannot).

## A panel far from the agents

The panel may run on a server where no agent runs. Three things feed it then:

- the queue, as a clone kept up to date by `bin/queue-pull.py`, which also gives each file the hour of its
  commit (a fresh clone would show old tasks as ended now);
- an AI Memory server: `ORACFIT_MEMORY_URL`, `ORACFIT_MEMORY_TOKEN_FILE` and `ORACFIT_HOME_MACHINES`
  (`"user:machine …"`, because the memory knows the folder of a session and not its computer). It is
  swept in the background, only with reads, and the pages never wait for it. The token stays on the
  server; tool output is masked and cut before it reaches a page;
- `bin/session-report.py --quotas` on each computer: OpenCode sessions with their thoughts, and what the
  plans measured there have left (`bin/lib_quota_relay.py`). The freshest reading of a plan wins; a
  computer that stops reporting leaves its last numbers marked as old. Keys never travel.

## Cards and dispatches

They point at each other. The link comes from any of: a line `Card: <board>/<card>` (or the Portuguese
word) in the task or prompt, the `card` argument of the connector's `track`/`delegate`,
`llms-delegate.py --card`, or the link made on the page. Column of a card: `doing` while a dispatch
lives, `review` when a newer one ended well, back to `queue` with the reason when it failed, otherwise
what the owner chose.

A card with `play` (an https link) is something the owner tests: the page opens it and asks how it went.
"Went well" closes the card, "had a problem" asks what happened and sends it to review.

Boards live only on the machine: `python3 bin/board-import.py --logs-dir <logs> --board <id> file.json`
brings one in, and running it again only brings what is newer; `--export` writes one out.

## A board that also lives somewhere else

A panel on a private network cannot be written by everybody who works on a board. Then the board has an
original elsewhere, and the two sides are kept equal by files:

- **in**: `<queue>/boards/<board>.json`, in the import format, is taken when it changes;
- **out**: `GET /api/gui/board/marks`, written as one file per board by `bin/session-report.py --marks-to`,
  has only the fields changed on this panel, each with its hour.

Whoever keeps the original applies the marks and writes their `until` in the file's `meta.seen`. A file
never undoes a change made here after its `seen`, however new it is, and once both sides agree nothing is
sent again.

`bin/session-report-install.sh install|status|remove` keeps the report running on a computer.

## Pace alerts

`bin/lib_pace_alerts.py`, `/api/gui/pace`, shown on top of the pages: hold (the short window runs dry
before its reset), paused (spent, with the hour it is back), save (the week would run dry first, so the
advice stays after the short window is back) and a good moment to spend. The same answer goes to
`bin/pace-advice.py`, which scripts ask before starting more work. Extra resets the owner can trigger
are written per window in `~/.config/llms-surf/quota-extras.json`:
`{"glm": {"extra_resets": {"weekly": 1}}}`. They never hide a brake on the short window.

## Putting it on the air

`bin/panel-release.sh check|go <branch>` and `back`: switches this checkout, restarts the service, opens
the pages and the data they read, and returns by itself to what was running when something does not
answer. It needs no agent.
