---
id: 2026-12-22-cockpit-pedido-varias-vezes
titulo: cockpit de cotas pedido várias vezes e entregue sem a visão por executor
data: 2026-12-22
recorrivel: sim
regra: nao - o cockpit agora tem uma linha por executor e teste de celular; registro automático de falhas ligado (queue-feedback)
status: aberto
interage_com: [2026-12-21-fila-despachos-desperdicados]
---

# Cockpit de cotas: pedido várias vezes, ainda sem servir

Na noite de 21 para 22/12/2026 o dono pediu, em mensagens seguidas, para ver por executor o
consumo de cota: modelo em uso, quanto já foi, ritmo de gasto, quando esgota, quando renova e o que
está rodando, atualizando sozinho. Às 01h57 BRT disse que estava perto de desistir do painel.

## Sintoma

| Pedido | O que foi entregue | Por que não serviu |
|---|---|---|
| Ver quem faz o quê com as cotas visíveis | velocímetros de PI por janela (fases 1 e 2 do PRD) | mostrava ritmo abstrato (PI), sem o modelo, sem tarefas e sem DeepSeek, GLM e Copilot juntos |
| Cotas e saldo da DeepSeek no cockpit | saldo num cartão separado | nenhum ritmo de gasto nem previsão de quando o saldo acaba |
| Elevate do cockpit (plano forte, DeepSeek implementa) | passos 1 a 12 numa branch | reescreveu a página inicial e apagou recursos dela (5 testes falharam); passo 13 falhou no Beelink por `cargo` ausente; não foi ao ar |
| Uma linha por executor, acelerar e frear | nada até as 02h | o trabalho foi delegado em cadeia e ninguém olhava o resultado na tela do dono |
| Toda falha de despacho no módulo RSI | branch com coletor, sem timer e sem merge | ficou parada esperando revisão |

Extra: as tarefas da fila com `executor:` apareciam todas como Antigravity e com o título
`executor: deepseek`, porque o leitor só conhecia `modelo:` e `pasta:` no cabeçalho.

## Causa

1. Delegação em cadeia sem um dono olhando a tela: cada agente entregou um pedaço testado por
   testes de API, e nenhum teste olhava se a página respondia às perguntas do dono.
2. O plano do Elevate não listava o que a página inicial já fazia; o executor barato reescreveu o
   arquivo inteiro.
3. O oráculo do passo final misturou checagens do ambiente (`cargo`) com checagens do cockpit.

## Correção

- `panel/subscriptions.html` (Cockpit) abre com uma linha por executor (`data/executors.json`):
  modelo, % da janela mais apertada, ritmo por hora, quando seca nesse ritmo, quando renova (BRT),
  tarefas rodando e o que o ritmo pede (acelerar, manter, frear, esperar o reset). DeepSeek mostra
  saldo, gasto por hora medido e quando acaba. Atualiza a cada 10 s.
- A página inicial voltou a ser a de antes, com todos os recursos.
- O leitor da fila entende `executor:` e `tempo:`.
- `tests/test-cockpit-mobile.sh` confere as 8 linhas a 412 px; `tests/test_cockpit.py` confere os
  números de cada linha.
- Falhas de despacho viram registro de uso automático (`bin/queue-feedback.py`, `llms-delegate`) e
  aparecem no cockpit agrupadas por executor e causa.

## Prevenção que falta

- O roteador da fila consultar o conselho de ritmo (`/api/gui/cockpit`, campo `advice`) e nunca
  despachar para executor esgotado ou sem leitura de cota (é da ponte).
- A cota do plano Claude do dono não tem leitor.
