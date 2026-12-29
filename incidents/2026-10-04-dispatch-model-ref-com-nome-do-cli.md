---
id: 2026-10-04-dispatch-model-ref-com-nome-do-cli
titulo: DISPATCH_MODEL_REF com nome do CLI recusou modelo que já existia no registry
data: 2026-10-04
recorrivel: sim
regra: nao — mecanismo aplicado (classe C): bin/dispatch-mode.sh (casa cli_hints; recusa com id canônico; sem resolução automática) + tests/test-model-override.sh
status: resolvido
classe: C
interage_com: "2026-08-12-pick-aprova-model-ref-ausente-do-registr.md (mesma família: ref que não é id; lá o pick aprovava fantasma, aqui o gate mandava duplicar entrada existente)"
interage_com: "regra 55 (fallback valida id ou hint — aqui o hint é reconhecido, mas o ledger exige o id; não resolver em silêncio é E5)"
---

# DISPATCH_MODEL_REF com nome do CLI recusou modelo que já existia no registry

Incidente de uso 2026-10-04 (sessão surfboot). Culpa do operador ao passar o
nome do CLI; o defeito nosso era a mensagem mandar a ação errada.

## Sintoma

`DISPATCH_MODEL_REF=cursor-grok-4.6-xhigh-fast` falhou com:

```
FAIL: modelo 'cursor-grok-4.6-xhigh-fast' ausente do model-registry.json.
  Ação: adicione a entrada {id, provider, tier, cli_hints: {opencode: "provider/model"}} e rode de novo. O gauntlet nem inicia.
```

A entrada **já existia**: id `grok-4.6-xhigh-fast` com
`cli_hints.cursor = cursor-grok-4.6-xhigh-fast`. Quem seguia a instrução
ia duplicar o modelo no registro.

## Causa

`bin/dispatch-mode.sh` validava `DISPATCH_MODEL_REF` só contra `models[].id`.
O valor de `cli_hints` (qualquer CLI) não era consultado. Evidência: o
registry tem o par id/hint acima; o gate tratava o hint como ausência.

Não resolver automaticamente: o ledger tem de gravar o id canônico.
Mudança silenciosa de hint → id é classe de incidente E5.

## Melhoria do lado do serviço

- Se o ref não casa com nenhum id mas casa com algum valor de `cli_hints`:
  `FAIL: '<ref>' é o nome do modelo no CLI <cli>; o id do registry é '<id>'. Use DISPATCH_MODEL_REF=<id>.`
  e exit 1 — sem auto-resolve.
- Sem match nenhum: mensagem anterior + até 3 ids mais parecidos
  (`difflib.get_close_matches`).
- Pinado em `tests/test-model-override.sh` (fixture com `cli_hints.cursor`).

## Correção aplicada

Bloco de validação de `DISPATCH_MODEL_REF` em `bin/dispatch-mode.sh`:
Python lê o registry, casa id ou hint, imprime a mensagem certa, exit 1
no hint (não substitui o ref). Teste do caso 1 no suíte já existente.

## Pode acontecer de novo?

O operador ainda pode passar o nome do CLI. O gate agora recusa com o id
e a ação certa. Sem regra nova — a proteção é o código.
