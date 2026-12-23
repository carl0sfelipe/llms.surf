---
id: 2026-12-23-watchdog-matava-o-involucro-e-o-modelo-seguia-gastando
titulo: O watchdog matava o invólucro e o modelo seguia rodando e gastando cota
data: 2026-12-23
recorrivel: sim
regra: nao — mecanismo aplicado (tests/test-watchdog-tree.sh)
status: fechado
---

# O watchdog matava o invólucro e o modelo seguia rodando

## Sintoma

Um despacho para o GLM 5.4 foi dado como travado aos 374 s. O processo do opencode continuou vivo por mais de 15 minutos, escrevendo na cópia e gastando cota, sem dono.

## Causa

O runner põe o modelo em um grupo de processos próprio (`set -m`), para poder matá-lo sozinho. O watchdog do `dispatch.sh` matava só o grupo do invólucro. Além disso, o modelo não estava travado: passou mais de 300 s pensando antes de escrever um arquivo longo.

## Correção aplicada

- `dispatch.sh` junta todos os descendentes antes de matar e mata todos.
- `dispatch-fleet.py` usa 900 s de silêncio por padrão (`silent_limit`), porque modelo que raciocina fica minutos sem escrever.

## Achados do mesmo dia

- `ledger-finalize.sh` podia apagar o código de saída antes de quem esperava ler; conta esgotada parecia tempo esgotado. Quem espera usa `DISPATCH_KEEP_EXIT=1`.
- `check-spec.sh` recusava "nem invente" e "nunca invente".
- Um oráculo com defeito recusou uma entrega certa, e o modelo gastou quatro minutos tentando adivinhar o teste. O gate `reference` cobre isso.
- Uma caçada com provas (Kimi K3.2 Flash e GLM 5.4) achou 14 defeitos no caminho do despacho, todos confirmados e com teste em `tests/regressions/`. Entre eles: resposta de referência ignorada pelo git vazava para o modelo; entrega com commit saía com patch vazio; com frotas em paralelo, o registro anotava a sessão de outra tarefa; e a trava do repositório era apagada por quem não era dono.
- Um limite de chamadas simultâneas fechou a conta com 63% de cota sobrando. A frota agora lê o uso do plano e espera.
- Resposta cortada pelo provedor contava como tentativa do modelo. Não conta mais.
