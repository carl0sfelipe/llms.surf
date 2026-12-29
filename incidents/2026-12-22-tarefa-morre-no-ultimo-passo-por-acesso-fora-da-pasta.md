---
id: 2026-12-22-tarefa-morre-no-ultimo-passo-por-acesso-fora-da-pasta
titulo: 18 tarefas morreram no último passo por acesso fora da pasta da tarefa
data: 2026-12-22
recorrivel: sim
regra: pendente
status: aberto
---

# 18 tarefas morreram no último passo por acesso fora da pasta

## Sintoma

De 21/12 a 22/12, 18 arquivos `respostas-beelink/*.erro.txt` têm como motivo final "o opencode recusou acesso fora da pasta da tarefa": 067, 069, 071, 073, 075, 078, 079, 085, 109, 130b, 130c, 130d, 131b, 135, 148, 155b, 162, 167. Em vários o trabalho quase todo estava feito — a 148 morreu gravando `rodadas.json` em pasta de pedidos; a 167 morreu no screenshot final, ao tentar criar TMPDIR curto em `~/.cache` porque o socket do Chromium não cabe no caminho profundo da pasta da tarefa.

## Causa

O opencode sem terminal converte todo pedido de permissão em recusa automática (`external_directory` auto-rejecting), e a tarefa não declara as pastas de saída que vai precisar. A correção de 21/12 (`~/Projects` liberado + linha `libera:`, registrada em `2026-12-21-fila-despachos-desperdicados`) cobre leitura dentro de `~/Projects`; escrever fora dele (pedidos, cache) continua recusado. Evidência: primeira linha dos 18 `.erro.txt` citados; caso do Chromium no corpo de `167-natal-ex-funil.erro.txt`.

## Correção aplicada

Da ponte, em 21/12: `~/Projects` sempre liberado e `libera:` por tarefa (incidente 2026-12-21). Mesmo assim, 10 dos 18 casos são de 22/12 — a correção não alcança gravação fora de `~/Projects`.

## O que falta

Permitir e documentar pasta de temporários/entrega fora da tarefa com caminho curto (o caso do socket do Chromium), e exigir no despacho a declaração de escrita, não só de leitura.

## Pode acontecer de novo?

Sim: toda tarefa que precise gravar fora de `~/Projects` ou usar TMPDIR curto morre no fim, depois de gastar a cota quase inteira.
