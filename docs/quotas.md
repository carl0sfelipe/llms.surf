# Quotas and resets

A plan's quota is already paid for, so an unused percent is waste. The harness
reads the real numbers, routes around what is empty, and can spend a banked
reset without anyone opening the vendor's app.

## Reading

[ai-usagebar](https://github.com/akitaonrails/ai-usagebar) reads each plan.
`bin/lib_quota.py` turns its report into the answer `bin/usage-hub.py recommend`
gives the classify phase (`docs/routing.md`): `use`, `wait` or `exhausted`.

- `ORACFIT_QUOTA_REPORT`: a saved `usage --json` report, such as a timer's.
- `ORACFIT_QUOTA_CMD`: the command to run instead (default
  `ai-usagebar usage --json`). Point it at a wrapper if the API keys live in a
  file that only your shell loads.

A failed, stale or older than 30 minutes reading is no answer, and the hub falls
back to what it knew before. A plan is left alone at 97%, not at the 85% used
for estimates: a real reading needs no margin for error. Gauges that do not stop
model calls (MCP tools, chat, extra usage) are ignored.

## Resets

```bash
bin/quota-reset.py list              # what each account holds, and until when
bin/quota-reset.py plan              # what the rule would do now; spends nothing
bin/quota-reset.py use zai --yes     # spend the weekly reset that expires first
```

| Provider | Credential | Kinds |
|---|---|---|
| `zai` (GLM Coding Plan) | `ZAI_API_KEY` | weekly, 5-hour |
| `codex` | the Codex CLI's login | full reset |

A reset is spent once. So `use` needs `--yes`, and the request id is saved
before the call: if the answer is lost, the next try repeats the same request
instead of spending a second one. The log is
`~/.local/state/llms-surf/quota-resets.jsonl`, with no key and no card id.

### The rule

`auto` is for a timer and does nothing until `ORACFIT_RESET_AUTO=1`.

- **Weekly:** when the week is 95% used and the normal reset is more than 24
  hours away; or when the reset expires within 12 hours and the week is at least
  half used.
- **5-hour:** when that window is 95% used, or when the reset expires within 10 minutes and the window was
  used at all. In both cases the week must still have 10% or more.
- **No fresh reading:** never.

## Limits

- Both reset endpoints are undocumented. They are the ones the vendors' own apps
  call, and they can change without notice.
- The spend call is tested against a local server built from other open source
  clients, not yet against a real account.
