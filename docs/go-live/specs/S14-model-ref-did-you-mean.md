# S14 — DISPATCH_MODEL_REF com nome do CLI: "você quis dizer <id>?"

Incidente de uso 2026-10-04 (sessão surfboot): DISPATCH_MODEL_REF=cursor-grok-4.6-xhigh-fast
falhou com "modelo ausente do model-registry.json … adicione a entrada". A entrada EXISTE:
id grok-4.6-xhigh-fast com cli_hints.cursor = cursor-grok-4.6-xhigh-fast. A instrução mandava
duplicar o modelo no registro — ação errada.

## O que fazer

1. Em bin/dispatch-mode.sh, no bloco que valida DISPATCH_MODEL_REF contra o registry (mensagem "FAIL: modelo '...' ausente do"):
   se o ref não casa com nenhum id mas casa com algum valor de cli_hints (qualquer CLI), imprimir
   "FAIL: '<ref>' é o nome do modelo no CLI <cli>; o id do registry é '<id>'. Use DISPATCH_MODEL_REF=<id>." e exit 1.
   Não resolver automaticamente (o ledger tem de gravar o id canônico; mudança silenciosa é classe de incidente E5).
2. Sem match nenhum: mensagem atual + até 3 ids mais parecidos (difflib.get_close_matches) como sugestão.
3. Teste em tests/test-model-override.sh (já existe — estender, não criar suíte nova): usa MODEL_REGISTRY de fixture com um modelo que tem cli_hints.cursor; checa a mensagem do caso 1 e o exit 1.
4. Incidente em incidents/ no formato dos vizinhos (data 2026-10-04) descrevendo causa e a melhoria do lado do serviço.

## Regras

Nao invente id de modelo, CLI ou campo de registry alem dos listados em Dados verificados. Nao use declare const nem stub: código bash/python real, executado pelo teste. Mensagens em português como as vizinhas no mesmo bloco. Não edite in-place script que um dispatch vivo esteja executando: escreva temp + mv (regra 48).

## Dados verificados

- bin/dispatch-mode.sh linha ~233: echo "FAIL: modelo '${model_ref}' ausente do ${registry_file}." dentro do if que valida DISPATCH_MODEL_REF; registry via MODEL_REGISTRY ou ${ORACFIT_ROOT}/model-registry.json.
- model-registry.json tem {"models": [...]} e o modelo id grok-4.6-xhigh-fast com cli_hints {"cursor": "cursor-grok-4.6-xhigh-fast"}.
- tests/test-model-override.sh existe.

## Verificação

VERIFICACAO: bash tests/test-model-override.sh && grep -q "nome do modelo no CLI" bin/dispatch-mode.sh

## Oráculo

- comando: cd ~/Projects/github/llms.surf-wt-modelhint && grep -q "nome do modelo no CLI" bin/dispatch-mode.sh && bash tests/test-model-override.sh && grep -q "cursor-grok-4.6-xhigh-fast" tests/test-model-override.sh
- exit esperado: 0
