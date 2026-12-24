---
id: 2026-12-22-prazo-da-3090-gravado-em-dois-lugares-e-um-venceu
titulo: Mesmo prazo da 3090 gravado em dois lugares, e um deles venceu calado
data: 2026-12-22
recorrivel: sim
regra: pendente
status: aberto
---

# Mesmo prazo da 3090 gravado em dois lugares, e um deles venceu

## Sintoma

O prazo da GPU alugada (3090) estava gravado em dois lugares com valores diferentes: o worker de nomes (`--expires-at`) dizia 23/12 02:58 e o `app.env` do funil (`LIPSYNC_GPU_EXPIRES_AT`) dizia 22/12 01:35 — já vencido. Com o valor vencido, pedido de cliente saía no modo "livro", sem lip sync, sem erro aparente.

## Causa

Dois componentes leem o mesmo fato (validade da GPU) de fontes diferentes e nenhuma sincroniza. A fonte do funil venceu primeiro e ninguém atualizou. Evidência: `backlog/2026-12-22-fim-de-ano.md`, tabela "Estado conferido em 22/12, 13:20", linha do prazo: "Prazo da 3090 gravado em dois lugares: worker de nomes (`--expires-at`, 23/12 02:58) e `~/.config/funil-natal/app.env` (`LIPSYNC_GPU_EXPIRES_AT`, vencido em 22/12 01:35)".

## Correção aplicada

Nenhuma estrutural. A renovação da GPU é decisão do dono; ao renovar, os dois lugares têm de ser atualizados juntos (mesma linha do backlog).

## O que falta

Uma fonte única de validade da GPU, lida pelos dois componentes (frente T6). E o modo "livro" sem lip sync deveria sinalizar que rodou degradado, em vez de passar calado.

## Pode acontecer de novo?

Sim: cada renovação volta a exigir editar dois arquivos; esquecer um deles reproduz o modo "livro" silencioso.
