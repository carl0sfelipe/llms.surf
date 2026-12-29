---
title: "Executores baratos sozinhos: o que o harness mostrou"
description: "Runs de DeepSeek e Qwen trabalhando sozinhos no app Rails v5 e em quatro tarefas de manutenção (n=1), e o que aprendi sobre o harness. Os resultados com planner e revisor foram retirados."
date: 2026-11-24
slug: planner-caro-executor-barato
lang: pt-BR
author: Carlos
tags:
  - harness
  - qwen
  - deepseek
  - benchmark
  - dsh
canonical: https://llms.surf/blog/planner-caro-executor-barato
---

**Atualização em 29/11/2026.** A primeira versão deste post, de 24/11, atribuía o planejamento e a revisão dos runs ao Claude Opus 5.5 e ao Claude Fable 5.2. Não consegui confirmar que foram esses modelos que responderam: o provedor que usei no `dsh` não devolveu o que eu esperaria da API oficial (formato do id, assinatura do thinking e contagem de tokens). Por isso **tirei deste post todo número e toda observação que dependiam do planner ou do revisor**: as condições S, MAX, MEDIUM e FREE, as tabelas de autoria do executor e a seção sobre o advisor. O título antigo também saiu, porque a "ajuda" nele não é algo que eu possa afirmar.

O que ficou abaixo não depende disso: os runs em que o executor trabalhou sozinho e o que aprendi sobre o harness.

---

## O que rodou e continua valendo

- **Executores sozinhos (condição I):** DeepSeek V4.1 Flash e Qwen 3.8 27B. O Qwen rodou via API, como substituto de um modelo local.
- **Harness:** `dsh` (DeepSeek Harness), em modo headless. **Não foi o dispatcher do llms.surf.** Nada aqui valida o llms.surf.
- **Custos:** equivalentes de API.
- **Tarefas:** o benchmark Rails v5 do repo `akitaonrails/llm-coding-benchmark`, mais quatro tarefas de manutenção nossas: b1 (migração), b2 (corrigir CI), b3 (remover `eval`) e b4 (bug de boot). Nossa trilha não foi commitada lá nem virou PR. Nada disso foi aceito ou endossado por Akita.

## App do zero (harness v1, n=1 por célula)

| Executor | Condição | Gate | Nudges | Custo |
| --- | --- | --- | --- | --- |
| DeepSeek | I | PASS | 0 | US$ 0,59 |
| Qwen | I | PASS | 0 | US$ 0,81 (89 min) |

## Manutenção (harness v1, n=1)

b1 a b4, com o teste escondido rodado antes de qualquer nudge:

| Condição | Aprovados | Custo |
| --- | --- | --- |
| Qwen sozinho | 3/4 | US$ 0,43 |

Como ler, e como não ler:

- **PASS é só o gate** (testes, RuboCop, Brakeman). Não é nota de qualidade.
- **n=1.** A mesma célula já variou entre PASS e FAIL, então uma repetição não sustenta ranking.
- **Não há comparação com modelo caro.** As condições com planner foram retiradas, então este post não diz nada sobre misturar modelos.

---

## O que observei sobre o harness

**Teste visível verde não é prova.** No b2, trocar `lpush` por `rpush` passa no gate e inverte as conversas já gravadas. O Qwen sozinho fez isso.

**Teste escondido também tem bug.** No b3, o teste cobra `7/2 = 3.5`, mas o próprio app original devolve 3 e falha nele.

**Isolamento precisa ser mecânico.** Agentes sem chave saíram procurando credenciais fora do projeto. O sandbox seguinte ainda deixava acessível o socket do Docker. O acesso foi fechado no h3.2.

**Confira o modelo que o provedor entrega.** Esta é a lição nova. Um nome de modelo no request não prova nada. Antes de medir, peça ao provedor uma resposta curta e confira o formato do id, a assinatura do thinking e a contagem de tokens. Se o provedor for de terceiros, confirme também de outra forma qual modelo está respondendo.

---

## O que isto não mostra

- Se misturar planner caro e executor barato economiza, ou se não economiza. Esse experimento eu não consigo afirmar que aconteceu, porque não confirmei qual modelo fez o papel de planner.
- Que o Qwen supera o Opus, ou qualquer ranking.
- Que o llms.surf funciona melhor ou pior. Ele não rodou aqui.
- Como seria numa GPU local. Foi API.

A pergunta que deixei aberta [em setembro, respondendo a Akita](/blog/resposta-ao-akita-harness-qwen/) continua aberta: ainda não rodei o Opus de verdade planejando e o Qwen executando. Quando rodar, vai ser direto na API da Anthropic e com a conferência acima antes do primeiro run.

— Carlos
