# Mundo Surf v1 — Fase 1 do PRD v2.0

O mundo é uma projeção do que os dispatches já gravam em
`.dispatch/logs/events.jsonl`. Nada no mundo é inventado: cada animação vem de
um evento real, e cada evento abre o Raio-X com a linha bruta por trás dele.

```
bin/llms-surf-world --root ~/Work --root ~/Projects --depth 4
# abre http://127.0.0.1:9940/
```

Flags úteis: `--streamer` (mascara caminhos de home e strings com cara de
credencial em tudo que o browser recebe), `--since-hours N` (quanto histórico
entra no replay), `--energy FILE` (snapshot de cotas, padrão
`/data/inference/usage/latest.json`), `--qa-dir DIR` (fila das QA Tags, padrão
`~/.local/state/llms-surf/qa`). Escuta só em loopback por padrão.

## Peças

| Peça | Onde | O que faz |
|---|---|---|
| Event Bus | `kernel/surf-bus/src/bus.rs` | acha todo `events.jsonl` sob as raízes (a cada 2 s), lê o que foi anexado (a cada 5 ms), guarda 5000 eventos para replay, entrega por SSE (`/events`) |
| Tradução | `kernel/surf-bus/src/semantic.rs` | evento bruto → Onda, Swell, Vento, Manobra, Tubo, Caldo, Resgate, Chegada, Deep Surf |
| Raio-X | `kernel/surf-bus/src/xray.rs` | `/xray/<run_id>`: resumo, modelo, custo, última tool call, oráculo, diff, eventos brutos |
| Energia | `kernel/surf-bus/src/energy.rs` | `/energy`: verde / amarelo / vermelho / desconhecido, só conselho (`blocking: false`) |
| QA Tag | `kernel/surf-bus/src/qa.rs` | `POST /qa`: B = bug, I = ideia, com estado do jogo e print; 0 token |
| Intervenção | `kernel/surf-bus/src/http.rs` | `POST /intervene`: ORIENTAR / PAUSAR pelo inbox HITL que os runners já leem; ASSUMIR só mostra o comando |
| Mundo | `kernel/surf-bus/web/` | Three.js r187 vendorizado (MIT), sem build e sem CDN |

Sem crate novo: o servidor HTTP é `std` + `serde_json`, que já estavam no
lockfile. O build é `--offline`.

## Dicionário aplicado

| Evento bruto | Mundo |
|---|---|
| `run_started` | Onda formando + Swell (modelo) |
| `stage_changed`, `attempt_started` | Tubo (entrada) |
| `attempt_started` com attempt > 1, `session_resumed`, `gauntlet_loop_back` | Resgate (jet-ski) |
| `tool_call` | Manobra: leitura = bottom turn, edição = cutback, shell = aerial |
| taxa de `tool_call` por minuto | Vento (calm / breeze / offshore / gale) |
| `oracle_result` exit ≠ 0, `preflight_result` pass=false, `attempt_interrupted` | Caldo |
| `run_finished` status=pass | Chegada (som + marco na tela) |
| `run_finished` outro status | Caldo final |
| 3 `tool_call` idênticas seguidas, `owner_question`, `protected_paths_alert`, `behavior_scan` com flag | Deep Surf: ORIENTAR / PAUSAR / ASSUMIR + câmera lenta |

## Critérios de aceite da Fase 1 (seção 11 do PRD)

| Critério | Estado | Prova |
|---|---|---|
| kernel → browser < 25 ms local | ok: p95 ≈ 1,1 ms do append no arquivo ao frame SSE no socket | `append_to_sse_latency_p95_under_25ms` |
| tarefa real aparece no mundo | ok: dispatch real (GLM 5.3 Flash via Z.AI, `slugify`) virou Caldo na remada (spec recusada no preflight), depois Onda → Tubo → Manobra → Chegada em 23 s | rodado em 20/12 num repo descartável |
| Caldo abre Raio-X com log, diff e custo reais | ok | `xray_returns_the_raw_truth_of_a_wipeout`, `xray_diff_includes_new_files_without_touching_the_index` |
| jogar o Free Surf e salvar QA Tag sem token | ok | `qa_tag_is_saved_with_zero_tokens` + Playwright (tag salva pelo teclado) |
| Energia verde / amarelo / vermelho, não bloqueante | ok | `energy_is_advice_never_a_block` |
| 0 viewers: Host vs IA com overlay | ok: bot da IA disputa as séries com o host; `H` = HUD limpo, `L` = 9:16 | manual |

Suíte do repo: `tests/test-surf-bus.sh` (14 testes Rust + checagem de sintaxe do mundo).

## O que é medido de verdade e o que não é

- **Vento:** durante o run, é tool calls por minuto (proxy, o evento diz
  `proxy`). Quando o run termina e o runner é o opencode, o bus emite um Vento
  medido em tok/s (tokens de saída + raciocínio / tempo de parede, lidos do
  `session_v2` do próprio opencode, só leitura). No run de 20/12: 45,3 tok/s.
- **Tokens:** o Raio-X mostra os tokens reais (entrada, saída, raciocínio,
  cache) do opencode pelo mesmo caminho. Outros runners: "not emitted by this
  runner" até emitirem campo com `token` no `metric`.
- **O diff é do agora**, não do instante do evento: árvore de trabalho contra
  HEAD, arquivos novos incluídos, via índice de rascunho fora do workdir (o
  índice real não é tocado). `.dispatch/` fica fora.
- **Latência ponta a ponta** (agente → browser) no HUD: para workdir já
  conhecido é a do bus (ms); um workdir novo só é achado na próxima varredura
  (até 2 s).
- **Energia** lê o snapshot do usage hub; sem leitura o sinal é
  "desconhecido", nunca um verde falso. A GPU local não entra no cálculo.

## Fora desta fase

Fase 2 (lobby 1v1 por link, torneio do chat, overlay com contador de marcos do
Oráculo para a live), Fase 3 (Pixel-Art Soccer no mesmo bus, World Spec,
Parquet/zstd e higienização para as Public Specs) e Fase 4 (Bend 2 e a
linguagem experimental) não foram tocadas.
