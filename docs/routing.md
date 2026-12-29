# Routing: which model, at which effort

The classify phase answers one question before anything runs: what is the
cheapest **arm** (a model at one effort) that should pass this spec? The code is
`bin/lib_routing.py` and `bin/classify_auto.py`; every number it starts from is
in `core/routing-policy.json`, with its source.

```bash
python3 bin/classify_auto.py --spec specs/example.md            # what it would pick, and why
python3 bin/classify_auto.py --spec specs/example.md --cli opencode
oracfit run --mode auto --spec specs/example.md                 # pick, run, climb on a red oracle
```

## How an arm is chosen

1. **Class.** The spec's own `task_class` wins. Without one, the title decides
   (`rename` → `MECANICO_TRANSFORM`, `fix` → `BUGFIX`, `security` → `ARCH`), and
   a title that says nothing is ordinary `CODE`. The body is not read: a spec
   that mentions security once is not a security review.
2. **Difficulty.** Each class maps to `easy`, `normal`, `hard` or `frontier`,
   and each has a pass floor. A spec without an oracle moves one step harder,
   because nobody will catch the miss. A spec may set `difficulty` itself.
3. **Expected pass rate.** Start from the public benchmark of that model at that
   effort, shifted in log-odds to the difficulty. Then local results take over:
   `(wins + 0.5 × salvage + 2 × prior) / (runs + 2)`, counted per class, model
   and effort. A model with no benchmark starts below the floor and earns its
   place with local wins.
4. **Filters.** Out go models the active CLI cannot run, the policy's `deny`
   list, and any account `bin/usage-hub.py` says has no quota left (`docs/quotas.md`)
   (`ORACFIT_QUOTA_GATE=0` turns that off).
5. **Choice.** The cheapest arm above the floor, by mean cost per attempt plus a
   small price for waiting. If none clears the floor, the strongest arm, and the
   decision says `clears_floor: false`.

## When the first arm fails

- **Red oracle:** climb to the next arm that is clearly stronger (0.4 logits or
  more), cheapest first, with the failure in the next prompt.
- **Quota or rate limit:** move sideways to the next spare model. That is not
  counted as the model's loss.

Every judged attempt is written to the local store with its effort, in every
mode, so the choice improves with use (`docs/TELEMETRY.md`).

## What a fresh install picks

| Task | Claude Code | opencode |
|---|---|---|
| Rename, move, format | Haiku 5.5, low | DeepSeek V4.1 Flash, low |
| Ordinary code with an oracle | Sonnet 5.6, low | DeepSeek V4.1 Flash, max |
| Bug fix | Sonnet 5.6, medium | DeepSeek V4.1 Flash, max (below the floor) |
| Architecture, planning, security | Opus 5.6, low | DeepSeek V4.1 Flash, max (below the floor) |

`tests/test_smart_classify.py` holds these picks. Opus at low effort is not a
typo: on the benchmark used here its low and high efforts tie.

## Limits

- The prior comes from one benchmark, shifted by offsets that were fitted on a
  handful of published pairs. It ranks well enough to start; it does not
  measure your repository. Local results do.
- The waiting price is a judgment, not a measurement.
- Costs are list API prices. On a flat plan they stand for how fast the quota
  burns.
- `auto` works in single-stage modes only. A multi-stage mode names its models.

## Changing it

Edit `core/routing-policy.json` (or pass `--policy FILE`): a profile row is
`[pass rate, USD per attempt, thousands of output tokens]`, one per effort. Keep
the source next to the number.
