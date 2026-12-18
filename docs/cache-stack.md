# The cache stack: pay for the context once

llms.surf does not only dispatch. It decides the ORDER of the context, and with
a provider that has a prefix cache the order decides the bill. On
`deepseek-flash` a cached token costs $0.003 per million and a new one $0.15:
**50 times more** ([prices](https://api-docs.deepseek.com/quick_start/pricing)).

## The stack

From what never changes to what always changes:

1. rules and skill
2. reviewed lessons and specs of the domain
3. files of the project, in a fixed order
4. the spec of this dispatch
5. the talk: answer, feedback of the oracle, answer…

## The rules

| Rule | Why |
|---|---|
| A layer never holds something that changes more often than it does: no date, counter, id, path or port in layers 1 to 3 | one changed byte is paid again from there to the end |
| The talk only grows. Feedback is a new last message, never a new version of the first | the provider saves a prefix at the end of each request and answer |
| The answer of the model goes back byte by byte, never parsed and written again | another space is another prefix |
| A new instruction (review, summarize) goes last, with the same system and the same tools | changing the first token loses everything |
| Tools are fixed for the whole run | they come before the messages |
| Files and lists are sorted | the same set in another order is another prefix |

## Where this comes from

- [The rules of the cache](https://api-docs.deepseek.com/guides/kv_cache): saved at the end of each
  input and of each answer; a start that two requests share is hit only by the **third**; best effort.
- DeepSeek's own harness does the same:
  [summarize at the end](https://github.com/deepseek-ai/deepseek-harness/blob/master/.agents/notes/archived/bug-fix/2026-07-21-compaction-summary-prefix-cache-reuse.md),
  [paths and ports out of the system prompt](https://github.com/deepseek-ai/deepseek-harness/blob/master/.agents/notes/archived/bug-fix/2026-10-11-process-specific-prompt-values-in-runtime-context.md),
  [unchanged instructions stay where they are](https://github.com/deepseek-ai/deepseek-harness/blob/master/.agents/notes/archived/bug-fix/2026-10-22-series-start-unchanged-prompt-prefix.md).
- Reports of users, with numbers we did not check and that others dispute:
  [a counter in the system prompt](https://github.com/deepseek-ai/DeepSeek-V3/issues/1799) and
  [a drop of the hit rate on the side of the provider](https://github.com/deepseek-ai/DeepSeek-V3/issues/1261).
  The second is why the hit rate has to be watched, and not only designed.

## What we found in our own dispatcher

`bin/dispatch-mode.sh` composes the attempt with the spec first, and the prompt
template, the schema and the feedback after it. Two specs that use the same
template share nothing, and each new attempt is a new first message. Not
changed yet: the order can change the quality of the answer, so it needs a
measured run on both sides (cost AND oracle) before the default moves.

## The lab

`bin/cache_lab.py` sends the same skill, files and specs in four orders. First
prediction, with `SKILL.md`, two files of `bin/` and four real stories, three
attempts each:

```
PREDICTION (nothing was sent)
order               input   cached        usd    against spec-first
spec-first         233471      67%    0.01298                   +0%
volatile-head      233524      23%    0.02788                 +115%
stable-first       233488      74%    0.01032                  -20%
append-only        234907      75%    0.01033                  -20%
```

This is a prediction from the documented rules. **It is not a measure**: no
number above was billed by anyone. The measure is the same command with
`--live --max-usd 0.10`.
