# Cockpit — plano de implementação

## Decisões

Transformar **Agora** (`home.html`) no cockpit único, priorizado para celular: alertas; o que está acontecendo e há quanto tempo; cotas e saldo; planos, objetivos e tarefas; desperdícios recentes. Uma API somente de leitura agrega fontes existentes e novas; atualiza a cada 15 s, mostra quando cada dado foi lido e conserva erros como “não consegui ler”, nunca como zero.

Mostrar apenas medições reais: Antigravity, GLM Coding Plan, GitHub Copilot e Codex com usado, restante, reset em horário de Brasília e alertas a partir de 80% e 100%. DeepSeek API mostra saldo; OpenCode Go e Cursor aparecem como “sem medidor”. A RTX 3090 mostra uso ou tempo parada desde a primeira observação contínua do painel; se a observação reiniciar, isso fica explícito. Remover contas de exemplo da resposta e da tela, velocímetro/PI, previsão de ritmo baseada em poucas amostras, “seca agora” após reset, jargão, rodapé desatualizado e ordem atual. Sem chave em log, payload, HTML ou captura; rede e SSH só no servidor, com timeout, sem shell.

## Passo 1 — retirar números de exemplo e estabilizar a leitura das cotas

Eliminar o fallback que transforma `subscriptions.example.json` em contas que parecem reais. Sem medição disponível, mostrar “sem leitura”; cota esgotada e janela cujo reset passou são estados próprios, não medidor vazio nem “seca agora”. Não usar PI/ETA ou ritmo para calcular o consumo exibido; incluir percentuais usados/restantes, reset e instante de leitura, com alertas em `>=80%` e `>=100%`.

Arquivos que mudam: `bin/lib_pacing.py`, `bin/lib_pacing_sources.py`, `tests/test_pacing.py`, `tests/test-pacing.sh`.

Oracle: `python3 tests/test_pacing.py`

## Passo 2 — ler a cota real do GitHub Copilot

Adicionar leitor isolado para `gh api copilot_internal/user`: normalizar premium usado/restante e `quota_reset_date` para o contrato comum. Executar `gh` por argv, sem shell, timeout curto; ausência de login, erro ou campo ausente deve resultar em leitura indisponível/stale, nunca em número inventado. Não registrar stdout bruto, token ou cabeçalhos.

Arquivos que mudam: `bin/lib_pacing_sources.py`, `tests/test_pacing.py`.

Oracle: `python3 tests/test_pacing.py`

## Passo 3 — normalizar as quatro cotas e os planos sem medidor

Integrar Antigravity (`_cota.json`), GLM (Z.ai), Copilot e Codex (`~/.codex/sessions`) sem criar amostras fictícias. Converter corretamente “percentual restante” de Antigravity para usado, usar percentuais reportados pelas outras fontes e calcular restante como complemento. Reaproveitar saldo DeepSeek existente; garantir OpenCode Go e Cursor como “sem medidor”, não como cota zero. Testar ausência, erro e leitura antiga por fonte.

Arquivos que mudam: `bin/lib_pacing_sources.py`, `data/providers.json`, `tests/test_pacing.py`.

Oracle: `python3 tests/test_pacing.py`

## Passo 4 — adicionar leitura protegida da RTX 3090

Consultar `ssh -F ~/.ssh/config.d/noel-gpu noel-gpu nvidia-smi` por subprocesso com argv e timeout. Extrair apenas estado necessário (disponibilidade, GPU, uso/utilização e processos, se reportados); nunca guardar ou exibir saída bruta. Distinguir GPU parada de falha/timeout SSH e marcar horário/frescor da leitura.

Arquivos que mudam: `bin/lib_pacing_sources.py` ou novo `bin/lib_cockpit.py`, `tests/test_pacing.py` ou novo `tests/test_cockpit.py`.

Oracle: `python3 tests/test_pacing.py`

## Passo 5 — calcular atividade e duração sem declarar trabalho morto como vivo

Derivar o que cada executor faz de `_status.json`, `delegations.jsonl` e eventos atuais, usando início/última atualização real para duração. Para a 3090, iniciar a contagem de parada quando uma observação válida confirmar ausência de uso; reiniciar a contagem ao detectar atividade e declarar sua limitação após reinício do painel. Dado velho ou sensor indisponível deve aparecer como desconhecido, não como parado/rodando confirmado.

Arquivos que mudam: `bin/lib_delegations.py`, `bin/lib_cockpit.py` (se criado no passo 4), `tests/test_pacing.py` ou `tests/test_cockpit.py`.

Oracle: `python3 tests/test_pacing.py`

## Passo 6 — identificar desperdícios nos registros reais

Ler `delegations.jsonl` e `_despachos.jsonl` como JSONL tolerante a linhas inválidas. Agrupar falhas por permissão, timeout, cota e parada silenciosa, mantendo evento, executor e horário para conferência. Classificar somente com evidência no registro; “parada silenciosa” exige estado em andamento sem atualização além do limite documentado. Falha sem causa comprovável fica como “causa não identificada”.

Arquivos que mudam: `bin/lib_cockpit.py` (ou `bin/lib_delegations.py` se o helper não existir), `tests/test_cockpit.py` (novo, se necessário).

Oracle: `python3 tests/test_cockpit.py`

## Passo 7 — expor um contrato agregado de leitura

Criar `GET /api/gui/cockpit`, protegido pelo mesmo controle de acesso das rotas GUI. Resposta com `updated_at`, cotas, saldos, planos sem medidor, atividade, GPU, objetivos reais de `lib_objectives.build` e desperdícios; incluir frescor/erro por fonte. Reaproveitar leitores existentes, não duplicar regras nem chamar serviços externos no navegador.

Arquivos que mudam: `bin/lib_cockpit.py`, `bin/oracfit-panel-server.py`, `tests/test-pacing.sh`, `tests/test_cockpit.py`.

Oracle: `python3 tests/test_cockpit.py`

## Passo 8 — cobrir a API com fontes falsas e sem rede

Adicionar testes da rota e dos leitores com diretório temporário, JSONL e `_cota.json` sintéticos, `urlopen`/subprocesso substituídos e relógio controlado. Cobrir usado/restante, reset, limites 80/100, stale/erro, API Copilot, DeepSeek, GLM, Codex, GPU ocupada/parada e as quatro classes de desperdício. Verificar que nenhuma chave ou saída bruta chega à resposta ou aos logs. Não chamar GitHub, provedores ou SSH reais.

Arquivos que mudam: `tests/test_cockpit.py`, `tests/test-pacing.sh`.

Oracle: `python3 tests/test_cockpit.py && bash tests/test-pacing.sh`

## Passo 9 — reorganizar Agora para leitura rápida no celular

Em `home.html`, ordenar: “Precisa de atenção” (80%/100%, falhas); “Fazendo agora” (executores e GPU, duração); “Cotas e saldo”; “Planos e objetivos”; “Desperdício”. Tornar cada bloco independente para que falha de uma fonte não esconda os demais. Manter links para detalhes existentes, sem repetir o rodapé antigo.

Arquivos que mudam: `panel/home.html`.

Oracle: `bash tests/test-pacing.sh`

## Passo 10 — renderizar números e horários em linguagem simples

Usar componentes em `home.html`/`gui.js` para mostrar “usado”, “resta”, alertas distintos para 80% e 100%, saldo DeepSeek, “sem medidor” e duração legível. Formatar resets com `Intl.DateTimeFormat` e `timeZone: "America/Sao_Paulo"`; mostrar “atualizado há …” por dado e permitir atualizar manualmente. Remover PI, sweet spot, redline e estimativas de ritmo da experiência do dono. Escapar texto vindo dos arquivos/serviços.

Arquivos que mudam: `panel/home.html`, `panel/gui.js`.

Oracle: `bash tests/test-pacing.sh`

## Passo 11 — ligar objetivos reais e falhas ao cockpit

Renderizar a árvore plano > objetivo > tarefa pelo estado efetivo de `lib_objectives.build`, incluindo bloqueios e ligações às tarefas. Exibir desperdícios classificados com horário e executor, sem inferir motivo ausente. Corrigir texto de DSH onde aparecer nesta tela, retirar frase/rodapé de fases antigas e atualizar a última leitura após cada ciclo; manter atualização automática a cada 15 s sem sobrepor requisições.

Arquivos que mudam: `panel/home.html`, `panel/gui.js`, `panel/cockpit.js` (se houver renderizador compartilhado).

Oracle: `bash tests/test-pacing.sh`

## Passo 12 — validar a tela em 412 px com captura falsa

Criar `tests/test-cockpit-mobile.sh` seguindo o padrão de Chromium/Playwright já usado em `tests/test-media.sh`: iniciar servidor local isolado com fixture falsa injetada, sem segredos/rede, carregar `/home.html` a 412 × 915 e salvar uma captura em diretório temporário. A captura deve mostrar cotas, horários de Brasília, atividade, objetivos e desperdício; verificar overflow horizontal e textos cortados. Falhar se Chromium/Playwright não estiver disponível, em vez de declarar sucesso por pular a captura.

Arquivos que mudam: `tests/test-cockpit-mobile.sh`, `tests/test-pacing.sh` (se integrar a captura à suíte).

Oracle: `bash tests/test-cockpit-mobile.sh`

## Passo 13 — executar os gates e produzir a captura final

Rodar os gates de inglês e saúde e gerar o print final de 412 px com dados falsos, nunca com dados pessoais ou respostas reais. Corrigir toda falha introduzida antes de concluir.

Arquivos que mudam: apenas arquivos já listados nos passos anteriores.

Oracle: `python3 bin/check-english.py && bash bin/check-saude.sh && bash tests/test-cockpit-mobile.sh`
