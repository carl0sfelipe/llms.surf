# Dispatch — opencode

Este repositório é um framework de orquestração de trabalho entre vários modelos
de IA, usável a partir de vários CLIs.

**Leia `SKILL.md` primeiro** — regras, mapa geral e protocolo anti-travamento.

## Quero X, leia Y

| Quero | Leia |
|---|---|
| despachar trabalho para um modelo | `fluxos/dispatch/SKILL.md` |
| entender um dispatch que travou | `fluxos/diagnose/SKILL.md` |
| medir um modelo antes de gravar no registry | `fluxos/verify/SKILL.md` |
| transformar uma falha em proteção real | `fluxos/incident/SKILL.md` |
| write something new (first look for mature open source) | `bin/reuse-first.py "what it does"` |
| saber onde foi parar a regra N | `fluxos/_comum/mapa-regras.md` |

## Ativação

```
source adapters/opencode/env.sh
```

Exporta `DISPATCH_RUNNER` → `adapters/opencode/runner.sh`.

## Documentação

`adapters/opencode/AGENTS.md` — setup, fork, attach TUI, contrato do runner.

## Capacidades (TOOLS)

Trabalho que exige ler arquivo ou rodar comando só vai para runner com
`TOOLS=1`. opencode tem `TOOLS=1` — laço agêntico com read/write/bash.

## Language

All code is written in English: file names, identifiers (variables, functions, flags, JSON keys,
env vars), comments, log lines and CLI messages. A name in any other language is not allowed, even
for one variable — contributors come from everywhere and must be able to read and fork any file.

- Enforced by `bin/check-english.py` (part of `bin/check-saude.sh` and CI). It checks only the lines
  your branch adds, so old Portuguese code does not block you. Run it before committing:
  `python3 bin/check-english.py`.
- A line that must read Portuguese input (spec headings the gate still parses) carries `english-ok`
  and the reason; a block uses `english-ok-begin` / `english-ok-end`.
- Kept in Portuguese on purpose: `incidents/` and old logs (historical record), `tests/fixtures/`
  (real specs used as test data), `docs/stories/` (specs as they were sent), `site/blog/`.
- Old Portuguese code is being renamed in one pass: `docs/english-refactor-plan.md`.

## Screens

Whoever changes a screen opens it in light and in dark, at phone size (390x844), and hands over one
picture of each. Text, borders, icons and buttons must be readable in both. A page with a single theme
says so and is checked with the phone in dark mode. `bin/check-spec.sh` refuses a spec that names a
screen file and does not ask for this.
