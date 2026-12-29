# Waste alerts

Paid quota that nobody spends is lost at its reset, and a banked reset that nobody uses is lost at its
expiry. This tells the owner in time, with one approved task that fits. It is the other side of the pace
alerts (`bin/lib_pace_alerts.py`, "too fast"): this one says "too slow, this will be lost".

It never starts a task, uses a reset or changes a plan. It reads and tells.

## When to speak

| What is about to be lost | Only if | First notice | Last notice |
|---|---|---|---|
| 5-hour window | 20% or more free, and the week has room | 90 min before | 30 min before |
| Week | 10% or more free | 24 h before | 6 h before |
| Month | 10% or more free | 72 h before | 24 h before |
| Banked 5-hour reset | always | 3 h before | 30 min before |
| Banked weekly reset | always | 24 h before | 2 h before |

**The week has room** when 10% or more of it is free and it would not run dry before its own reset. Its pace is
the average since it opened, and counts only after its first 24 hours. If the week is what runs out, an
unspent 5-hour window is a saving and not a loss: say nothing. A plan without a week reading has room.

## What to say

One alert per plan, the nearest deadline; last notices come first, then the nearest deadline. A banked reset wins over a window, and the window's free share goes inside it. Fields:

`plan`, `kind` (`window` or `reset`), `window` (`5h`, `weekly`, `monthly`), `level` (`first` or `last`),
`deadline` (ISO, UTC), `minutes_left`, `left_pct` (what is lost, or null when unknown), `refill_pct` (for a reset: what it gives
back, the used share of its window, or null), `action`, `task`, `source` (`meter` or `owner`), `stale`, `key`.

`action`: `spend` for a window. For a reset: `use_now` when the window is 95% used or more, when the notice is the last one or when the
window cannot be read; otherwise `spend_then_use`.

A reset is worth using at the last notice even with a share left: what is lost is `left_pct`, what comes back is `refill_pct`.

`text(alert)` gives it in simple Portuguese, the loss first, at most 160 characters, with the hour in the
time zone given. Example (the page's language): <!-- english-ok --> `GLM: 33% da janela de 5 horas se perde às 20h48. Cabe agora: Traduzir a ajuda (40 min).` When nothing fits: <!-- english-ok --> `Nenhuma tarefa aprovada cabe nesse tempo.`

## Where the numbers come from

- `report`: `ai-usagebar usage --json`. Windows are told apart by `window_secs` (18000, 604800, 2400000 or more), never by label. A
  metric without a reset time or named in `SIDE` (side gauges that stop no model) is ignored.
- `resets`: rows of `quota-reset.py list --json` (`provider`, `kind` `weekly` or `5h`, `expires_at`). The
  GLM plan and Codex can be read this way, so no screen has to be opened.
- What the owner says, for a plan or a moment the meter does not show: rows in the same format with `"source": "owner"`,
  kept in `~/.config/llms-surf/owner-resets.json`. It counts until it expires. When the
  meter shows the same plan and kind within 10 minutes of the same expiry, the meter's row is kept and the owner's dropped.
- A plan whose entry is not `ready`, is `stale` or was read more than 30 minutes ago gets no window alert: an old number
  is not a fact. A banked reset still speaks, with `left_pct` and `refill_pct` null and `stale` true.

## The task that fits

`tasks` is the owner's list in the owner's order: `{"id","title","plans":["zai"],"minutes":40,"machine":"","approved":true,"state":"ready","pct":12}`. The first one that has
`approved` exactly true, `state` `ready`, the plan, `minutes` + 5 no longer than the time left, `pct` (share of the 5-hour window, optional) no larger than
`left_pct` when both are known and `kind` is `window`, and a machine that is on. An empty `machine` runs anywhere; `online=None` means nobody knows, so only tasks without a
machine fit. Nothing fits: `task` is null and the alert is still given.

## Not repeating

`fresh(alerts, state, now, quiet, tz)` returns `(to_tell, new_state)`. One notice per plan, kind, window and level in each cycle, so two at most. The cycle is
the deadline: a change of up to 15 minutes is the same cycle, because meters round. The state is
plain JSON, `"plan|kind|window|level": deadline`, without entries whose deadline passed more than a day ago. `key` is 12 hex digits made of the same
four parts and the deadline rounded to 30 minutes, for the page's "ok" button. In the quiet hours (local time, `("23:00", "07:00")` by default)
nothing is told and nothing is marked as told, so what is still true is told after them. The page always shows the alert.

## Pieces

1. `bin/lib_waste.py`, standard library only, no network, no clock of its own: `build(report, resets, now, tasks=(), online=None)`, `text(alert, tz)`, `fresh(...)`.
2. `bin/waste-alert.py --out FILE [--notify]`: reads, builds, writes `{"v":1,"at","machine","alerts"}` atomically. `--notify` uses `notify-send` when there is one.
   Only plan names, shares and hours go in the file: never a key, an account or an e-mail. A reader that fails leaves the last file as it was and exits 1.
3. Page: `/api/gui/pace` gains `waste`, from the newest `*/midia/waste.json` of the queue clone, without alerts whose deadline passed and with `old: true` when the
   file is older than 45 minutes. `gui.js` shows at most two, above the pace alerts, last notices first, in light and dark and at phone width. When a plan has a waste alert its `accelerate` is not shown.
4. The reader runs on one machine that stays on and already has the logins. No key travels. Installing it is a separate step that waits for the owner.
