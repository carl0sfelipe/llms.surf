# Queue feedback collector

`bin/queue-feedback.py` turns every queue dispatch failure into an automatic usage record
(`.dispatch/usage/usage.jsonl` + `incidents/uso/<id>.md`) and feeds the cockpit waste block
(`GET /api/gui/waste`). Run it on a 5-minute timer so a failure is recorded within minutes, not
after a human notices.

## systemd user timer (do not install it yourself — this is the line to copy)

```ini
# ~/.config/systemd/user/queue-feedback.service
[Unit]
Description=Record queue dispatch failures into usage.jsonl

[Service]
Type=oneshot
ExecStart=%h/llms.surf-rsi/bin/queue-feedback.py

# ~/.config/systemd/user/queue-feedback.timer
[Unit]
Description=Run queue-feedback every 5 minutes

[Timer]
OnCalendar=*:0/5
Persistent=true

[Install]
WantedBy=timers.target
```

Enable with `systemctl --user daemon-reload` and `systemctl --user enable --now queue-feedback.timer`.
The collector reads the queue from `ORACFIT_AGY_QUEUE` (default `~/agy-ponte`) and is idempotent:
seen dispatch ids are kept in `.dispatch/usage/queue-seen.jsonl`, so every run only records what is
new.
