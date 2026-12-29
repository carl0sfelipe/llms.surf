---
id: 2026-12-22-banco-fora-apos-queda-e-a-pagina-respondia-200
titulo: Banco fora depois da queda de energia, com a página respondendo 200
data: 2026-12-22
recorrivel: sim
regra: pendente
status: aberto
---

# Banco fora depois da queda, com a página respondendo 200

## Sintoma

Depois da queda das 11:15 de 22/12, o banco do quiz ficou fora até 13:44, mas a página `/ligacao` continuava respondendo 200. Ninguém viu: nenhum erro de cliente no log, nenhuma ação de compra falhou (os pedidos registrados eram de teste, R$ 0).

## Causa

O serviço de banco sobe via Docker, e o `docker.service` está desabilitado no boot: após a queda o container não voltou sozinho. A página de entrada não depende do banco, então o 200 mascarou o estado real. Evidência: `backlog/2026-12-22-fim-de-ano.md`, tabela "Estado conferido em 22/12, 13:20": "O Docker não sobe sozinho no boot (`docker.service` desabilitado). Depois da queda das 11:15, o banco do quiz.christmas ficou fora até 13:44; `/ligacao` respondia 200, então ninguém viu".

## Correção aplicada

Banco religado manualmente às 13:44 (mesma linha do backlog). Nada de código.

## O que falta

Docker habilitado no boot e alerta quando `/api/health` não responde 200 (item ganho pela frente T6 do mesmo backlog). O 200 de uma página estática não é checagem de saúde.

## Pode acontecer de novo?

Sim: sem alerta de `/api/health`, a próxima queda deixa o banco fora até alguém esbarrar no erro — agora com pedidos reais perdidos.
