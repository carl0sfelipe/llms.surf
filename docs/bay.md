# The bay: build your world, play your work

`/bay.html` is a playable city by the sea. Nobody places the buildings: each one is a dispatched run found in the logs. The live surf session stays at `/`; the bay is the whole history.

```
bin/llms-surf-world --root ~/work --streamer
# bay: http://127.0.0.1:9940/bay.html
```

## What each thing means

| In the world | In the logs |
|---|---|
| District | a project (worktrees join their repository) |
| Building | a run that ended well; taller means it worked longer than most |
| Gold light on the roof | an oracle exited 0 for that run |
| Coral scaffold | the run failed |
| Grey scaffold | the run started and never ended |
| Surfer with a name | one of the nine most recent runs |
| Blue crystal | a lesson from `incidents/` or from an oracle that refused an attempt |
| Containers in the port | the amount of runs so far |

A run is `verified` only when an oracle ran. An external queue (`--ledger`) knows that an executor ended well, not that the work is right, so its runs are `delivered`, never `verified`.

## Places

- **Board factory**: one board per model family with rate, typical time, proof and rescues, all measured from these runs. Fewer than five runs is marked as too few to trust.
- **University**: the Living Specs Library. `library/domains.json` says which words open which box. The seven founding boxes always show; the others appear once they hold `spawn_at` runs or lessons.
- **Operations**: every project; pick one to fly there.
- **Quest market**: falls with no later run of the same name that ended well. A button copies an order for any agent.
- **The Oracle**, **data port** (with the replay that grows the city again) and **creators' island**.

## Not there yet

Race, skate and space worlds are shown as a vision. The step "update the local model" of the flywheel is shown as not started, because no run did it. The bay shows live events as notices; a new building appears on the next start.

## Pieces

`bin/world-atlas.py` reads the logs and writes the map. It removes home paths, addresses, e-mails and key-shaped text, plus any `--redact WORD`. `bin/bay-snapshot.sh` writes a static copy. The page is plain modules, no build step. Models are CC0 by Kenney (`kernel/surf-bus/web/bay/models/CREDITS.md`). Test: `tests/test-world-atlas.sh`.
