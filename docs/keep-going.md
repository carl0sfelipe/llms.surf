# Keep going: work that stopped comes back by itself

A dispatch that ran out of quota at night is not a failure and not a question. It
is work waiting for a clock. `bin/keep-going.py` remembers every long job, says why
each one stopped, and starts again only what may start again.

## The job file

One JSON file per job in `~/.local/state/llms-surf/jobs/` (`ORACFIT_JOBS_DIR`),
written atomically, mode 600: `id`, `title`, `provider` (a `lib_quota` provider),
`cwd`, `command` (argv), `resume_command` (argv, defaults to `command`), `log`,
`done_check` (argv, optional), `approved`, `state`, `reason`, `detail`, `question`,
`pid`, `pid_start` (the runner), `child`, `child_start` (the command), `started_at`, `ended_at`, `exit_code`, `error_signature`,
`retry_at`, `resumes` (list of timestamps), `short_runs`, `errors_in_a_row`.

| `state` | Meaning | Does `sweep` resume it? |
|---|---|---|
| `running` | its process is alive | no |
| `done` | it exited 0 and `done_check`, if any, passed | no |
| `stopped`, `reason: quota` | the plan ran out | when the quota is back |
| `stopped`, `reason: interrupted` | the process vanished (reboot, kill) | yes, if the quota allows |
| `stopped`, `reason: error` | it failed | once, 10 minutes later |
| `attention` | the same error twice in a row, two short runs in a row, or the day's limit | no, reported |
| `waiting_owner` | it needs an answer (`question`) | no, reported |
| `held` | the owner paused it | no, listed apart, never nagged about |

## Commands

```bash
bin/keep-going.py run --id ID --title T --provider zai --approved [--cwd D] [--log F] \
    [--resume-command JSON_ARGV] [--done-check JSON_ARGV] -- CMD ARGS...
bin/keep-going.py adopt ... --reason quota|interrupted|error -- CMD ARGS...   # it stopped before we knew it
bin/keep-going.py list [--json]
bin/keep-going.py sweep [--dry-run] [--json]
bin/keep-going.py hold ID [--why TEXT]      # and: release ID
bin/keep-going.py ask ID "QUESTION"         # and: answer ID (back to stopped/interrupted, resumable)
bin/keep-going.py forget ID
```

`run` exits with the command's own exit code. `keep-going-install.sh install|status|remove`
runs `sweep` every 15 minutes and at boot with a systemd user timer.

## Why it stopped

- Exit 0 and no failing `done_check`: `done`. Words about limits in the log do not matter.
- Exit 75, or a quota message in the last 40 lines of the log: `quota`.
- Anything else: `error`. Its signature is the exit code and the last non-empty log line
  with digits removed, so the same failure with another timestamp is the same failure.
- State `running` with a dead process (pid gone, or another start time): `interrupted`.

## The rules of a sweep

1. Only `approved` jobs are resumed. The others are reported as `not_approved`.
2. The provider's real quota decides (`lib_quota`): `use` resumes; `wait` and `exhausted`
   do not. With no reading, a `quota` stop waits for `retry_at`, or five hours; other stops may go.
3. One start per provider per sweep, so a renewed window is not emptied by a stampede.
   Nothing starts for a provider that already has a job running. Oldest stop first.
4. A job starts at most 4 times in 24 hours. A run under 90 seconds that did not finish is
   a short run; two in a row is `attention`. A longer run resets both counters.
5. Two sweeps, or a sweep and a person, never start the same job twice: the job's lock is
   held by the running process, and the state is read again under the lock. A command that
   outlived its runner still counts as running; stopping the runner stops all it started.
6. The file `PAUSE` in the jobs directory stops every resume. Reports go on.

`sweep --json` prints `{"resumed": [], "waiting_quota": [], "running": [], "needs_owner": [],
"attention": [], "held": [], "not_approved": [], "paused": false}`; each item has `id`, `title`,
`why`. `latest.json` in the jobs directory keeps the last sweep, and `needs_owner_changed` is
true only when that list differs from the sweep before, so a caller can speak once.

A resumed job is started detached (`systemd-run --user --collect` when it works, else a new session),
because a timer's service would take its children down with it.
