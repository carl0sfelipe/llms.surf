# Mobile Gameplay Physics Replay Playbook

Status: draft only. This plan describes proposed capture and replay work. It reports no measured results.

## Scope

Propose a replayable mobile gameplay QA loop for touch input and physics outcomes. Tick rate, physics tolerances, device matrix, sample sizes, owners, and dates are [A DEFINIR].

## Input capture

- Record touch samples with pointer identifier, phase (down, move, up, cancel), screen coordinates, normalized coordinates, and device timestamp.
- Record the runtime user action mapped to each touch sample and the relevant UI state [A DEFINIR].
- Record the session seed, build identifier, and initial state.
- Keep capture offline and free of secrets, personal data, and private paths.

## Physics replay

- Replay the session in a single Godot instance protected by `flock`.
- Use fixed-step deterministic physics with the recorded seed, initial state, and step-indexed inputs.
- Preserve device timestamps for analysis while the simulation consumes inputs by step index.
- Capture state checkpoints and key gameplay events [A DEFINIR] during replay.
- Produce a strict JSON replay report with no prose before JSON.
- Compare replay checkpoints against the original session using tolerances marked [A DEFINIR].
- On divergence, fail the replay and keep the recorded input log for inspection.

## Validation plan

| Check | Draft method |
|---|---|
| Input fidelity | Map recorded touch samples to actions and compare with captured actions. |
| Physics determinism | Replay the same seed and step-indexed inputs and compare checkpoints within tolerance [A DEFINIR]. |
| Single-instance safety | Run concurrent replay launches and assert `flock` allows one Godot instance. |
| JSON output | Parse the replay report as strict JSON with no leading prose. |
| Autonomous QA demo | Use recorded replay only. |

Metrics, pass thresholds, and rollout schedule are [A DEFINIR]. No experiment results or timing targets are asserted in this draft.
