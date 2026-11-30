---
title: "Entropy Prototyping: How Multi-Battle Blind Runs on Arena.ai Changed the Way I Build Frontends"
description: "Lock the backend contract first, run 4 to 5 open-ended blind battles on Arena.ai, give them the time they need, and salvage the best components by hand—and how that workflow is reshaping Auto Mode in llms.surf."
date: 2026-11-30
slug: entropy-prototyping-arena-ai-multi-battle-salvage
lang: en
author: Carlos
tags:
  - ai
  - local-llm
  - arena-ai
  - llms-surf
  - frontend
  - dev-workflow
image: /blog/entropy-prototyping-arena-ai-multi-battle-salvage/img/hero.jpg
canonical: https://llms.surf/blog/entropy-prototyping-arena-ai-multi-battle-salvage
---

![Entropy Prototyping: locked deterministic backend feeding five blind UI prototypes into human-in-the-loop salvage](/blog/entropy-prototyping-arena-ai-multi-battle-salvage/img/hero.jpg)

Last weekend, I joined a hackathon. We didn't win, but at the end of the day my teammate sent me a message that meant a lot more to me than a prize. He said that just picking up the workflow we used to build the interface made the whole weekend worth it, and that it was going to solve a bunch of headaches in his daily work.

That caught me off guard, because I didn't really think of it as a "technique." I didn't learn it from a blog post or a course, and I haven't personally seen it written down this way. It just emerged naturally in my workflow over time while trying to build faster without settling for generic UIs. Seeing how excited he was about it made me realize it might actually be worth sharing.

It doesn't require a secret framework or a giant system prompt. It mostly comes down to using **Arena.ai** as a day-to-day design exploration loop rather than just a leaderboard.

---

## Where I Used to Get Stuck

When I'm building under time pressure with AI, my old reflex was always the same two habits:

1. Pick my favorite frontier model and stay inside one long chat thread.
2. Write a very rigid prompt describing every button, sidebar, and card upfront.

In practice, that usually led to the same place. Over-specifying the layout too early tends to pull the model toward the statistical average of the web, giving you that familiar generic SaaS look. And whenever I started with the UI before locking down the backend logic, I ended up spending hours tweaking screens on top of an unstable foundation.

What started working much better for me was splitting the two concerns: **keep the backend strict and deterministic, and leave room for controlled entropy in the frontend.**

---

## The Workflow in 5 Steps

### 1. Lock the Backend and Data Contract First
Before opening any chat to think about screens, I try to nail down what shouldn't change: the data schema, API endpoints, state transitions, and the core actions a user actually needs to finish.

Once the backend is real and testable, the frontend stops being the place where you're guessing what the product does. It becomes a clean projection layer on top of a working contract.

### 2. Run 4 to 5 Open-Ended Blind Battles on Arena.ai
With the contract ready, I take the problem context into **Arena.ai** in blind battle mode and intentionally leave the layout open.

Instead of micromanaging pixels, I describe the user's goal, the real constraints (like one-handed mobile use, dense information scanning, or fast operator actions), and the exact data shapes available. Then I let the models propose their own spatial and interaction structure.

Here is the exact prompt we used in our hackathon battles for **Partiu**, a Rio de Janeiro bus app built on top of real replayed GPS data:

```text
Design the app a Rio de Janeiro bus rider would screenshot and send to a friend.
The app is "Partiu". It knows where every city bus is (real GPS, replayed — label the time
as "horário simulado"). It tells you when your bus arrives as an honest range, lets you
tell the driver "I'm waiting here" from your phone, and once in a while an AI asks you one
quick question only you can answer ("did the bus stop for you?"). The driver sees how many
people wait at the next stops. A city operator reviews what the AI flags and decides what
the public is told.
VISUAL DNA — Jaé, the city's transit card app.
Partiu should feel like a sibling of Jaé, the Prefeitura do Rio's
transport card that now unifies bus, BRT, VLT and metro: same family, not a copy. Take its spirit,
not its logo or name. If you don't know its look, invent what the official, proud, popular
transit identity of Rio should be.
[JAÉ REFERENCE: cole aqui as cores, a fonte e/ou prints do app]
Use any made-up sample data you need (line "397", fictional stop names, no real people).
Build ONE self-contained HTML file (no libraries, no network, works at 360 px, Portuguese UI).
Everything else is yours: what the first screen is, how the three people's views relate,
what the bus looks like, how waiting feels, how uncertainty looks, what the app sounds like
in words. Surprise me. If another model would build it, don't.
After the code, in under 120 words: the one idea behind it, and the single component you'd
fight to keep.
SEED: <sortear uma por rodada>
```

A few small details in that prompt made a big difference:

* **Hard technical and domain constraints, open layout:** `360 px`, single self-contained HTML file, honest arrival range, three distinct roles (rider, driver, city operator)—but zero instructions on tabs, cards, or visual hierarchy.
* **Anti-average nudge:** *"Surprise me. If another model would build it, don't."* pushes models away from default SaaS templates.
* **Built-in salvage cue:** Asking for *"the single component you'd fight to keep"* forces each model to make one opinionated bet, which makes component-level salvage much easier later.
* **An accidental stress test:** Notice the two bracketed placeholders (`[JAÉ REFERENCE: ...]` and `SEED: <sortear uma por rodada>`) went in unfilled in those runs. Watching how different models reacted was revealing in itself: `step-5-preview` and `qwen3.8-27b` ran a web search to look up Jaé's real colors and identity, while `claude-fable-5.2-high` noted the empty placeholders and invented its own theme ("mormaço").

One important lesson I learned by trial and error: **don't stop at a single battle.** One run is basically a coin flip. The sweet spot for me has been running **4 to 5 blind battles** and keeping the strong results parked side by side.

Doing that gives you two practical benefits:

* **Less brand bias:** You judge the interface itself without knowing which lab or price tier generated it.
* **Real divergence:** Across 4 to 5 battles, you see 8 to 10 independent takes on the same problem from different model families. You constantly run into layout ideas and interaction shortcuts you wouldn't have thought to ask for.

### 3. Don't Expect Instant Results (Some Battles Take an Hour or Two)
It's easy to imagine this as a 30-second slot machine, so it's worth being honest about the pacing: it isn't.

In blind mode, you never know which models you drew or how much reasoning effort they're putting into each turn. Sometimes a pair comes back fast in a couple of minutes. Other times you land on heavy reasoning models or get into a deep multi-turn refinement where a single battle takes an hour, or even two hours, to reach a genuinely good result.

That's completely fine. I treat those 4 to 5 battles as parallel exploration tracks, park the good finalists as they mature, and only move to assembly once there's a solid pool to compare.

### 4. Clarity Usually Beats Spectacle
Lining up blind outputs next to each other recalibrates your eye pretty quickly. Flashy complexity rarely holds up against simple, usable clarity—and the model reveal afterward is often humbling.

In the battle that produced our overall favorite design, **`deepseek-v4.1-flash-max`** won with a calm, minimalist layout you could operate immediately, going head-to-head against **`qwen3.8-27b`**, which also turned in a genuinely useful take (including clean role tabs and a live route map worth salvaging ideas from).

![Blind battle: deepseek-v4.1-flash-max (winner) vs. qwen3.8-27b](/blog/entropy-prototyping-arena-ai-multi-battle-salvage/img/battle-deepseek-vs-qwen.png)

Try both live, self-contained HTML prototypes below (click through the tabs, simulated GPS, and rider actions—or inspect the raw HTML source) and see if you agree with our call:

:::battle-demo
left_label: WINNER · deepseek-v4.1-flash-max
left_src: /blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/deepseek-v4.1-flash-max.html
left_source: https://github.com/carl0sfelipe/llms.surf/blob/main/site/blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/deepseek-v4.1-flash-max.html
left_winner: true
right_label: RUNNER-UP · qwen3.8-27b
right_src: /blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/qwen3.8-27b.html
right_source: https://github.com/carl0sfelipe/llms.surf/blob/main/site/blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/qwen3.8-27b.html
:::

In another battle from the same session, **`claude-fable-5.2-high`** went for a loud, heavily illustrated highway scene, while **`step-5-preview`** researched the local transit visual identity and shipped a much cleaner, mobile-first passenger flow—winning the blind vote easily.

![Blind battle: step-5-preview (winner) vs. claude-fable-5.2-high](/blog/entropy-prototyping-arena-ai-multi-battle-salvage/img/battle-step-vs-fable.png)

Compare the two live builds from that battle yourself:

:::battle-demo
left_label: WINNER · step-5-preview
left_src: /blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/step-5-preview.html
left_source: https://github.com/carl0sfelipe/llms.surf/blob/main/site/blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/step-5-preview.html
left_winner: true
right_label: RUNNER-UP · claude-fable-5.2-high
right_src: /blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/claude-fable-5.2-high.html
right_source: https://github.com/carl0sfelipe/llms.surf/blob/main/site/blog/entropy-prototyping-arena-ai-multi-battle-salvage/demos/claude-fable-5.2-high.html
:::

If I had just gone straight to a single heavy flagship model in my editor, I probably would have spent two hours polishing an over-engineered layout instead of questioning it. Seeing them side by side without names makes the better product call obvious.

### 5. Human-in-the-Loop Salvage Across the Finalists
It's tempting to treat battles as winner-take-all: pick Model A, throw Model B away. Over time I realized that leaves a lot of good work on the table.

Instead, I like doing a **human-in-the-loop salvage** pass across all 4 to 5 battles once the finalists are lined up.

I don't think an LLM-as-a-judge is the right fit here. Taste, visual hierarchy, and whether a flow actually feels natural for your users are still very human calls. Sitting down with your pair or your team to review the finalists together is where the real value shows up:

* Maybe Battle 1's Model B nailed the main navigation and overall pacing, so it becomes the structural shell.
* Maybe Battle 3's "losing" run had a surprisingly clean filter bar or empty state, so you pull just that component.
* Maybe Battle 5 got the density of a single status card or modal flow just right, so you grab that piece too.

Instead of accepting one monolithic output, you pick multiple components across different battles, combine them into the base layout, and wire everything into the backend from Step 1.

---

## Seeing Arena.ai Beyond the Leaderboard

I used to think of Arena.ai mainly as a place to check how frontier labs rank against each other. Using it directly inside a build changed how I see it: **model diversity itself is a genuinely useful design tool.**

Different models clearly carry different instincts around density, restraint, and user flow. Putting those differences side by side—while keeping humans in the loop to curate what actually works—has made a noticeable difference in what a small team can ship.

---

## A Side Effect That Changed How I Think About Auto Mode

Doing these blind runs didn't just help with frontends. It also challenged an assumption I had been carrying into my own tooling.

It's really easy to assume model quality is a simple vertical ladder: pay more, get a better output. Because of that, "Auto Mode" in a lot of dev tools ends up meaning either "route everything to the most expensive model" or "use a cheap model when you're willing to sacrifice quality to save money."

Running blind battles kept poking holes in that idea.

Quite often, a cheaper or leaner model isn't just "good enough for the price." **For a specific task, it can genuinely outperform the expensive flagship model.** Where a heavy model sometimes overthinks a straightforward UI or over-architects a small feature, a leaner model often hits the mark with cleaner restraint on the first try.

That observation is making me rethink the **`classify`** layer in a project I've been building called **`llms.surf`**.

When someone doesn't manually pick a model, Auto Mode shouldn't feel like a fallback. It might actually be one of the most important pieces of the pipeline. Rather than routing purely by cost tier, `classify` needs to focus on task-to-model fit: figuring out what kind of spec is coming in and matching it to the model family most likely to produce the best result for that specific job, even when that happens to be a cheaper or local model.

---

## What I'm Exploring Next

Doing this multi-battle workflow manually across browser tabs already works well enough for hackathons and weekend sprints, though the friction adds up fast: copying specs and code back and forth, keeping track of finalists across 4 or 5 tabs, manually extracting components, and staying disconnected from local tests and hardware.

That's the itch I'm trying to scratch in the next version of **`llms.surf`**. The direction I'm working toward is turning this into a more structured, spec-driven, **local-first** flow:

* Rebuilding the **`classify` layer and Auto Mode** around empirical task fit instead of price-tag bias.
* Driving runs from structured **spec libraries** (both reusable community specs and a local live library) with support for private, spec-level collaboration rather than raw code handoffs.
* Running structured multi-battle exploration directly from project specs.
* Adding a **human-in-the-loop salvage UI** so you (or your team) can review finalists across 4–5 battles side by side and visually select individual components from each run to assemble the final result.
* Keeping verification deterministic with local shell and test oracles, built to run locally where possible (targeting ~30B execution models on 24GB RAM/VRAM machines, while using frontier models mainly for higher-level planning).
* Keeping **telemetry and learning strictly local and private by default**—turning execution logs, salvage picks, and losing runs into local intelligence on your own machine, with zero mandatory public telemetry.

It's still a work in progress, and I'll share more as the pieces come together. In the meantime, if you give the manual workflow a shot on your next build—locking the backend, running 4 or 5 open-ended blind battles on Arena.ai, giving them the time they need, and salvaging pieces with your own eyes—I'd be curious to see how it goes. And if you're already doing something similar (or have a totally different way of using blind battles while building), I'd genuinely love to hear how you run it.
