---
id: 2026-12-22-tres-sessoes-no-mesmo-segundo-e-o-banco-do-opencode-travou
titulo: Três tarefas abriram no mesmo segundo e o banco do opencode travou
data: 2026-12-22
recorrivel: sim
regra: virou codigo - bin/dispatch-fleet.py
status: fechado
---

# Três sessões no mesmo segundo e o banco do opencode travou

## Sintoma

Às 14:12 (22/12), a fila despachou 170, 171 e 172 junto: 170 abriu às 17:11:58Z, 171 e 172 às 17:11:59Z. A 171 morreu em 5 segundos, na abertura. Reenviada 2 minutos depois, rodou 23 minutos e falhou de novo; a 173, despachada às 17:12:59Z, também falhou. Só a 171 entrou nesse estado três vezes no mesmo bloco.

## Causa

Concorrência na abertura: o opencode guarda sessão em banco local e três clientes abrindo no mesmo segundo disputam o mesmo arquivo. O padrão (horários e mortes na abertura) está em `respostas-beelink/_despachos.jsonl` — registros de 171 (17:11:59Z, 5 s, erro; 17:13:59Z, 1384 s, erro), 170 (17:11:58Z, ok) e 172 (17:11:59Z, ok). O mecanismo interno do banco (lock exato, mensagem de erro) não aparece nos logs coletados: não determinada.

## Correção aplicada

Depois do incidente, `bin/dispatch-fleet.py` passou a espaçar a abertura das sessões. Na hora, nenhuma: a fila reenviou a tarefa e ela passou na terceira tentativa; a coexistência das três sessões não mudou.

## O que falta

Espaçar a abertura das sessões do opencode na fila (pelo menos 1 s entre despachos do mesmo executor) e registrar a mensagem de erro do banco na falha de abertura. Sem isso, o próximo lote de despachos simultâneos repete o travamento.

## Pode acontecer de novo?

Sim: o bloco "puxada automatica" do git do agy-ponte (commit 37bfffd, "8 tarefas do backlog") mostra que despachar em rajada é o comportamento normal da fila.
