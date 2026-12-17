# Community Library Specs

Use [roadmap.json](roadmap.json) as a graph. Each domain has a stable id, a relative path, a display title, a status and a list of prerequisite ids. Load one directory per task. [Live 1](live-1.md) demonstrates the workflow.

A ready domain contains `sota.md` with dated sources and limitations, `playbook.md` with failure cases and regression checks, `cve-alerts.json` with scan status, UTC timestamp, sources and alerts, filtered evidence in `traces/`, and an executable offline `eval-oracle.sh`. An unscanned list gives no assurance of safety. A draft can start with a playbook. Require human review of sources, privacy, oracle and dependency edges before promotion.

Run `./specs/gamedev-qa/eval-oracle.sh` with Python 3 to check a frozen teacher-agreement benchmark. The extract keeps only aggregate statistics, action labels and decisions in replay order. Its source digest identifies the private comparison. No game inputs, weights or episode identifiers are included.

For agent evaluation pass a file containing just a JSON array of predicted action names in the same order, generated on the private balanced cases. The gate requires at least Tiny v2's score and a correct prediction for every class. Use unseen cases for generalization checks. The public replay alone cannot establish live performance.
