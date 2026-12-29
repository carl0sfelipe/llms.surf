---
title: "llms.surf 0.6.0: the arena workflow, as code that runs on your machine"
description: "Two days ago I wrote about locking the backend, running blind battles and salvaging by hand. 0.6.0 turns that into local code: oracle-judged tournaments, a salvage page, a spec library you can share without GitHub, and an Auto Mode that routes by measured fit. A cheap model wrote most of it; review caught three security bugs."
date: 2026-12-01
slug: llms-surf-0-6-0-the-arena-ships
lang: en
author: Carlos
tags:
  - llms-surf
  - release
  - arena-ai
  - local-llm
  - dev-workflow
  - security
---

Two days ago I wrote about [Entropy Prototyping](/blog/entropy-prototyping-arena-ai-multi-battle-salvage/): lock the backend contract first, run 4 or 5 blind battles, give them time, and salvage the best pieces with your own eyes. At the end I listed what I wanted to build into **llms.surf** so that loop stops living in browser tabs.

[**0.6.0 is out**](https://github.com/carl0sfelipe/llms.surf/releases/tag/v0.6.0), and most of that list is now code. This post covers what shipped, how it got built, and what is still missing. I'm keeping the claims to what I actually checked.

---

## What shipped

### 1. Auto Mode routes by measured fit, not by price

`classify_auto.py` scores every candidate model for a task class from **your own local runs**:

```text
fit = (wins + 0.5 * salvage_picks + K * prior) / (runs + K)
```

With no history, the score falls back to the registry prior. Once you have history, a lean local model ranks above a frontier flagship whenever it actually wins more often on that kind of task. Frontier models only get a head start on planning and decomposition. The score has no price term at all, which is exactly the bias I complained about in the last post.

All of this is driven by the **telemetry store**, and that store never leaves the machine. There's a test that fails if it even tries to open a socket.

### 2. Blind tournaments with a locked contract

`bin/arena-orchestrate.sh` runs one spec against **4 or 5 tracks**:

- **gateway**: free models through a local FreeLLMAPI sidecar
- **external**: answers you paste in from somewhere else, like Arena.ai or another CLI
- **local**: a command template for your own runner, like llama.cpp
- **human**: your own attempt

When a tournament opens, it records a sha256 of the spec, every backend contract file and the hidden oracle. Before judging *any* answer it hashes them again. If anything changed, it refuses to judge. An answer that touches oracle paths, or anything outside the contract, is thrown out.

Each track gets a deadline. A slow track never blocks `close`. A late answer still gets judged, but it can't win.

Then it settles: one passer is **decided**, several passers go to a **blind pick**, and nobody passing sends everything to **salvage**.

### 3. A salvage page in the panel

The panel has a new **Arena** page. Each tournament shows blind cards with the diff, the tail of the oracle output and the raw answer. You can pick a winner, or open the salvage editor (prefilled with that raw answer), fix what broke, and re-judge it against the same locked contract. A salvaged win is recorded as a salvage, so Auto Mode can tell "won clean" apart from "won after a human fixed it".

### 4. A spec library you can share without GitHub

- **Community** specs ship in the repo. Your **local** library lives in `.dispatch/library/local/`.
- An **encrypted relay** seals a spec into a bundle you can send any way you like (PBKDF2, AES-256-CTR, encrypt-then-MAC). The passphrase comes from a file or a prompt. Never from argv, never from an env var.
- A received spec lands in **quarantine**. It can't be dispatched until you run `review` (diff + oracle sanity check) and then `approve` on those exact bytes.

### 5. A local context composer

Before a model gets a task, `bin/compose.sh` can build what it should know from three local sources, within a token budget, with a source attached to every line:

- **BM25 retrieval** over the contract files, the spec library and `docs/`
- **Per-model memory** built from your telemetry, as short factual notes like *"3 of your last 5 attempts on this task class: your SEARCH text was not found verbatim in the current file…"*. Infra errors are excluded, and with no history it says nothing.
- **Vaccines**: corrective instructions a human reviewed and promoted from failure traces

It's opt-in (`--compose-budget` on the arena). **Whether it raises pass rates is not measured yet.**

---

## How it got built: a cheap executor, an expensive reviewer

Milestone 1 (Auto Mode + telemetry) and the first arena engine I built with Claude Opus. For milestones 2 to 4 I tried the setup this blog keeps coming back to. An expensive model wrote the briefs and reviewed. **GLM-5.4**, run headless through `dsh` in its own git worktree, wrote the code. It never committed. Every milestone went through review and all the gates before anything landed.

GLM delivered all three milestones with their test suites, which hold 50, 34 and 32 tests after review. Review found **three real security bugs**, all fixed with regression tests before merge:

1. **KDF without a ceiling.** A malicious relay bundle could declare 10¹² PBKDF2 iterations and freeze whoever opened it. There's now a hard cap.
2. **Path escape into a remote prompt.** A spec could list `../../.ssh/id_rsa` as a "contract file". The composer and the arena would then paste it into a prompt sent to a remote model. Both now refuse any path that resolves outside the workdir. The arena bug was mine, from milestone 1. The review caught it because GLM's code reused the same pattern.
3. **DNS rebinding on the panel.** A malicious site could rebind its domain to `127.0.0.1`, read the write token and pick tournament winners. The arena routes now require a loopback `Host`, a same-origin request and a per-process token.

All three are the kind of bug tests don't catch, because the tests were written by the same model that wrote the code. A cheap executor is great. A cheap executor *without* a reviewer would have shipped a credential exfiltration path. (n=1 project. Take it as one data point, not a benchmark.)

---

## What didn't work

- **Free tiers can't run battles reliably yet.** I left a loop running overnight to battle free models on small tasks. The strong ones hit 429 after a single call. Three attempts in a row died on infrastructure (timeout, rate limit, a provider 400), and the loop stopped itself, as designed.
- **That failure made the arena better.** One model *did* answer, but its edit didn't apply, and the repair call got rate-limited. The arena hadn't kept its raw answer, so there was nothing to salvage. Now every contestant's raw answer is stored. That's the reason the salvage editor has something to prefill.
- **Visual, component-level salvage isn't there.** In the last post I described picking a header from one run and a card from another. The panel today does per-answer salvage: edit one answer and re-judge it. Mixing components across finalists is still manual.
- **No timing numbers.** How long a real 5-track tournament takes is not measured yet.

---

## Try it

```bash
git clone https://github.com/carl0sfelipe/llms.surf && cd llms.surf
bash bin/spec-library.sh list
bash bin/arena-orchestrate.sh --help
```

The docs to read are `docs/arena.md` (tournament file, tracks, panel security model), `docs/spec-library.md` (what the relay protects, and what it doesn't) and `docs/composer.md`.

Everything runs locally, with 85 test suites. Open source (AGPL-3.0 + MIT).

If you run a tournament with your own local model as one of the tracks, I'd really like to see how it places against the free gateway models. That's exactly the kind of evidence Auto Mode is built to learn from.
