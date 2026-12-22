---
id: 2026-12-21-fila-despachos-desperdicados
titulo: fila do Beelink: 11 despachos perdidos por permissão, timeout, cota e parada silenciosa
data: 2026-12-21
recorrivel: sim
regra: nao - correções já no despacho da ponte (agy-ponte bin/ponte.sh); registro automático em llms-delegate e no coletor da fila
status: aberto
interage_com: []
---

# Fila do Beelink: despachos perdidos em 21/12/2026

Primeiro dia com a fila mandando trabalho para GLM 5.4, DeepSeek e OpenCode Go (opencode por
baixo) além do Antigravity. Levantamento da thread da ponte, conferido nas respostas da fila.

## Sintoma

| Tarefa | Executor | Erro | Desperdício | Causa (despacho) | Correção já no despacho |
|---|---|---|---|---|---|
| 064 monitor | glm | opencode recusou ler fora da pasta (`external_directory` auto-rejecting) ao ler o relatório de outra tarefa | tarefa inteira | a ponte não liberava as pastas que a tarefa lia | `~/Projects` sempre liberado + linha `libera:` por tarefa |
| 066 monitor | glm | timeout de 30 min editando o quiz com regex num arquivo que outras tarefas mudavam ao mesmo tempo | 30 min de cota | limite curto e dois despachos paralelos no mesmo arquivo | até 90 min por tarefa; não despachar em paralelo no mesmo arquivo |
| 074 deploy | glm | timeout de 30 min em builds de teste | 30 min de cota | deploy grande num passo só | até 90 min; deploy dividido em passos |
| 075, 085 | deepseek | leitura de `~/.local/bin` recusada | tarefa refeita | permissão da ponte | pastas liberadas por tarefa (`libera:`) |
| 078, 079 | glm | caminho `../.tmp-ponte` recusado (cd relativo) | tarefa refeita | permissão + modelo usou caminho relativo | temporários dentro da pasta; caminhos absolutos no prefixo fixo |
| 087 cartão | glm | cota de 5 h da Z.ai esgotada no fim (reset 22:37 BRT) | resto da janela de 5 h | a ponte não vigiava a cota e rodava 3 GLM ao mesmo tempo | leitura de cota por minuto, aviso em 80%, corte em 95% |
| 089, 091 | glm | marcadas ok, mas pararam depois de só ler | tarefa inteira | parada silenciosa do modelo; a ponte aceitava qualquer saída | linha final obrigatória `TAREFA CONCLUÍDA` ou `TAREFA PARADA: motivo` |
| 102, 103 | — | marcadas erro por engano entre 21:36 e 21:52 | reenvio | bug na mudança de cota da ponte | corrigido na ponte |
| jornada (motor) | deepseek via llms-delegate | marcada `failed` com 16/16 testes passando | nada (trabalho bom) | o oracle `node --test engine/` não roda no Node 26 | oracle `node --test engine/*.test.js` |

Nenhum erro de API da Z.ai, da DeepSeek ou do OpenCode Go.

## Causa

Os executores novos rodam o opencode sem terminal: todo pedido de permissão vira recusa automática,
e a ponte só tinha sido pensada para o Antigravity (pasta livre, sem cota por minuto, sem linha final).
O despacho não declarava o que a tarefa precisava ler, quanto tempo podia levar nem como provar que terminou.

## Proteção

1. No despacho (já feito na ponte): pastas liberadas por tarefa, temporários e caminhos absolutos,
   90 min, cota lida por minuto com corte em 95%, linha final obrigatória.
2. Registro automático (este incidente é o primeiro caso): toda falha de despacho, do `llms-delegate`
   e da fila, vira um registro em `incidents/uso/` com executor, tarefa, erro, tempo e a correção
   sugerida, e aparece no cockpit. Um erro que se repete com a mesma causa abre incidente para virar regra.
3. Oracle conferido antes de despachar (`fluxos/dispatch`): o comando tem que rodar na máquina do executor.
