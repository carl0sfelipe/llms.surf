---
id: 2026-12-22-queda-de-energia-corrompeu-git-da-fila-sem-aviso
titulo: Queda de energia corrompeu o git da fila e ela ficou 2 h parada sem avisar
data: 2026-12-22
recorrivel: sim
regra: pendente
status: aberto
---

# Queda de energia corrompeu o git da fila e ela ficou 2 h parada sem avisar

## Sintoma

Após a queda de energia das 11:15 de 22/12, o git da fila (`tarefas-beelink`) ficou com 7 objetos vazios e a fila não despachou nada por 2 horas. Ninguém foi avisado; o dono só descobriu ao conferir o estado às 13:20.

## Causa

A fila depende de um pull/commit no repositório para puxar tarefa e gravar resposta; a queda corrompeu objetos abertos na hora. O laço da fila não diferencia "pull falhou" de "não há tarefa", então callou. Evidência: `backlog/2026-12-22-fim-de-ano.md`, tabela "Estado conferido em 22/12, 13:20", linha 1: "O git desta fila corrompeu na queda das 11:15 (7 objetos vazios) e a fila ficou 2 h sem despachar".

## Correção aplicada

Conserto manual às 13:20, com `git fsck` limpo depois (mesma linha do backlog). Nenhum código novo.

## O que falta

A fila avisar quando o pull falha (item ganho pela frente T6 do mesmo backlog). Enquanto não houver, cada queda repete as 2 h mudas. O `bin/silence-watch.py` cobre despacho mudo de modelo, não o pulo da fila.

## Pode acontecer de novo?

Sim: queda de energia é recorrente nesta máquina e o git da fila continua sem aviso de falha.
