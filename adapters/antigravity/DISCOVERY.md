# Antigravity CLI (`agy`) — discovery

What is proven, and where:

| Fact | Source |
|---|---|
| `agy -p "<prompt>" --model <id> --output-format json` runs once and exits | the owner's queue `agy-ponte`, `bin/ponte.sh` |
| JSON reply keys: `conversation_id`, `status` (`SUCCESS`), `response`, `duration_seconds`, `num_turns`, `usage` | answers in that queue |
| `--dangerously-skip-permissions` lets it run commands and edit files without asking | same queue |
| model ids such as `gemini-helium-high`, `gemini-helium-xhigh`, `gemini-4-neon-high` (`agy models`) | queue README |

Not verified yet (run on the machine that has `agy`, then update `capabilities.env`):

- `agy --help`: a streaming format (e.g. `--output-format stream-json`) — would make the
  reasoning show up live in the panel instead of at the end.
- a resume flag for `--session`.
- rate-limit and quota messages (the runner greps `429|rate limit|resource exhausted|quota`).

To use the adapter, each model needs a `model-registry.json` entry with `cli_hints.agy`, measured
first (`fluxos/verify/SKILL.md`) — the runner refuses ids that are not there.
