# Live 1 Run of Show

Status: planned 00:00 to 90:00 rundown in mm:ss. Scope: public English walkthrough of the replayable QA guide and live plan.

## Timed rundown

| Time | Block | Screen | Talking cue |
|---|---|---|---|
| 00:00–05:00 | Opening and four-layer map | Title card listing the four layers: frontier, library, daily Sentinel proposal, and local worker | Set the scope. State that the evidence is teacher agreement only. |
| 05:00–20:00 | Layer 1: frontier | `specs/gamedev-qa/sota.md` table with exact fractions, medians, and the limitation banner | Read the key fractions and explain the Tree baseline and Tiny v2 balanced-action candidate. Do not claim gameplay win evidence or general SOTA. |
| 20:00–35:00 | Layer 2: library | `specs/gamedev-qa/playbook.md` incident and regression-test table | Cover prose before JSON, two Godot instances, macro credit overwritten inside the 120 frame window, and Tiny v1 never passing. |
| 35:00–50:00 | Layer 3: daily Sentinel proposal | Daily Sentinel proposal card with [A DEFINIR] fields and review states | Explain the daily Sentinel proposal layer. Keep all unverified inputs, owners, and approval steps marked [A DEFINIR]. |
| 50:00–65:00 | Layer 4: local worker | Local worker view showing offline oracle, strict JSON gate, single Godot via flock, and macro credit lock | Walk through the local worker safeguards and link each safeguard to its regression test. |
| 65:00–75:00 | Autonomous QA demo | Recorded replay of `./specs/gamedev-qa/eval-oracle.sh` checking the filtered balanced replay and optional candidate predictions array | Demo autonomous QA via recorded replay only. Do not imply live autonomous gameplay or new win evidence. |
| 75:00–85:00 | Mobile gameplay physics draft | Draft view of `specs/mobile-gameplay-physics/playbook.md` with input capture, step-indexed replay, and [A DEFINIR] fields | Present the mobile input and physics replay plan as draft only. Do not report invented results. |
| 85:00–90:00 | Close | Recap card with the four layers, oracle path, and open items marked [A DEFINIR] | Summarize the practical decision and limitations. Do not promise dates, outcomes, or general SOTA. |

## Planned Shorts ranges

| Short | Range (mm:ss) | Source block | Clip focus |
|---|---|---|---|
| Short 1 | 07:00–07:45 | Layer 1: frontier | Exact fractions, teacher-agreement limit, and no general SOTA claim |
| Short 2 | 57:00–57:50 | Layer 4: local worker | Strict JSON gate, single Godot via flock, and lock macro credit |
