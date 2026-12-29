# Replayable Game QA Playbook

Status: public English decision guide. Basis: supplied facts and the offline oracle.

## Decision flow

1. Keep the scope to the filtered public benchmark and replay evidence.
2. Require strict JSON when running the optional candidate predictions array.
3. Run one Godot instance protected by `flock`.
4. Keep macro credit locked until delayed outcomes finish inside the 120 frame window.
5. Use balanced action recall to choose between Tiny v1 and Tiny v2.
6. Record any autonomous QA demo as recorded replay only.

## Incident fixes and regression tests

| Symptom | Fix | Regression test |
|---|---|---|
| Qwen prose before JSON | Require strict JSON and reject any prose before JSON | Feed a non-JSON response and assert the strict JSON gate rejects it. Feed the candidate predictions array and assert it parses as strict JSON. |
| Two Godot instances | Enforce a single Godot via flock | Launch two Godot attempts concurrently and assert only one acquires the flock lock. |
| Macro attribution overwritten before delayed outcome (120 frame window) | Lock macro credit to the originating macro until the delayed outcome window closes | Schedule a delayed outcome inside the 120 frame window and assert the original macro credit remains attached. |
| Tiny v1 never passing | Use Tiny v2 for candidate evaluation and gate on balanced action recall | Run the balanced action recall check and assert Tiny v1 reports 0/6 while Tiny v2 reports 4/6. Block promotion of Tiny v1. |

## Acceptance checks

- Name: acceptance checks.
- Evidence source: supplied facts only.
- Comparison: the reviewer executes `./specs/gamedev-qa/eval-oracle.sh`.
- Oracle covers the filtered balanced replay and an optional candidate predictions array.
- Expected exit: 0.
- Execution is offline.
- A pass is not gameplay win evidence and is not general SOTA.

## Demo rule

Autonomous QA demos use recorded replay only. Do not present the demo as live autonomous gameplay or as new gameplay win evidence.
