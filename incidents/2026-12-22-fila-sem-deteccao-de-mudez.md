---
id: 2026-12-22-fila-sem-deteccao-de-mudez
titulo: Despacho da fila ficava mudo até o limite total da tarefa
data: 2026-12-22
recorrivel: sim
regra: virou codigo - bin/silence-watch.py
status: fechado
---

# Despacho da fila ficava mudo até o limite total da tarefa

## Sintoma

Dois despachos do GLM pararam de escrever às 14:23 e continuaram "rodando" no painel. Quem notou foi o orquestrador, ao responder uma pergunta do dono, 10 minutos depois. O limite total era de 60 e 80 minutos.

## Causa

O cliente (opencode) ficou esperando uma resposta do modelo com a conexão aberta e nenhum byte chegando (`ss -tnpi`: `lastrcv` de 608 s), sem comando filho. O `bin/dispatch.sh` tem limite de silêncio; a fila externa não tinha. Por que o provedor parou de enviar: não determinado.

## Correção aplicada

- `bin/silence-watch.py`: regra fixa com três sinais (saída, bytes do modelo, comando rodando). Só a saída não serve: tarefas boas já ficaram 78 minutos caladas com um comando longo.
- A fila chama o vigia a cada minuto, encerra só o cliente do modelo e devolve a tarefa até 2 vezes, mantendo o trabalho parcial.
- `bin/incident.sh record`: cada trava soma num incidente automático por executor.
- Teste: `tests/test_silence_watch.py`.

## Pode acontecer de novo?

A trava sim; a perda de tempo fica limitada a cerca de 6 minutos por ocorrência. Só clientes opencode são encerrados; nos outros executores a mudez ainda não é detectada.
