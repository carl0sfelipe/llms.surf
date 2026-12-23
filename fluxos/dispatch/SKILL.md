# Dispatch — Fluxo de Orquestração Multi-Modelo

**Objetivo:** Executar um ciclo completo de dispatch — rotear, preparar, executar e verificar — usando o artefato como estado externalizado.

**CRITICAL:** Se um passo diz "leia integralmente e siga step-XX", você lê e segue step-XX. Sem exceções.

## Artefato

O estado do fluxo vive no frontmatter do artefato, baseado no template `fluxos/_comum/artefato-template.md`. Campos relevantes:

- `status`: draft | ready | in-progress | in-review | done | blocked
- `tentativas`: número de tentativas de execução (usado por step-04)
- `bloqueio`: razão do bloqueio, se houver

## HALT

Ao parar, SEMPRE grave o estado no artefato antes de sair:

1. Atualize o campo `status` no frontmatter com o estado terminal.
2. Se houver condição de bloqueio, atualize o campo `bloqueio` com a descrição.
3. Grave as alterações em disco.
4. Pare o fluxo.

Terminar sem deixar rastro é inaceitável — o próximo agente retoma pelo `status`.

## Convenções

- Caminhos nus (ex: `step-01-route.md`) resolvem a partir da raiz deste fluxo (`fluxos/dispatch/`).
- **EARLY EXIT** significa: pare este passo imediatamente, leia e siga o arquivo alvo.
- Nenhum passo contém comando cru de CLI (`opencode run`, `claude -p`, `curl`, `hermes -z`). Sempre use os wrappers de `bin/`.

## Várias tarefas diferentes ao mesmo tempo

`bin/dispatch-fleet.py fleet.json` roda tarefas independentes em paralelo, em contas diferentes, cada uma na sua cópia e julgada pelo próprio oráculo (formato no cabeçalho do arquivo). Comece por `--gate-only`: mostra todos os problemas de todas as specs de uma vez, sem chamar modelo.

- Declare o oráculo e os dados dele em `read_only`.
- Oráculo com regra de texto ou regex leva `reference` (um patch com uma resposta certa). Oráculo que recusa resposta certa gasta mais cota que modelo fraco.
- Oráculo verde não vê cor, forma nem bom senso: entrega visual só entra depois de alguém olhar a imagem.
- Tarefa fechada, com os trechos exatos na spec, vai para o modelo rápido. Tarefa que pede investigação vai para o que raciocina, com `timeout` maior.
- `--resume` refaz só o que não passou; `stop_at` fecha a conta antes de secar; `bin/fleet-report.py` compara as contas (tokens por entrega).
- Limite de chamadas simultâneas não é fim de cota: na conta da Z.ai, use no máximo 3 em paralelo, somando todas as frotas.
- Rode a frota a partir de uma cópia do repositório quando for editar os scripts dela ao mesmo tempo: o bash lê o arquivo enquanto executa.

### Caçada com prova

Para revisar código com modelo barato sem receber achado inventado: peça defeitos, não opinião, e só aceite o que um programa pequeno mostrar. O oráculo é `bin/check-findings.py 2`, rodado na pasta do modelo; o formato está no cabeçalho dele.

- Dê uma área por item (4 ou 5 arquivos) e diga o que conta: resultado perdido ou errado, estado sem saída, falha contada como sucesso. Estilo e risco teórico não contam.
- Mande gravar cada prova assim que ela falhar pelo motivo certo. Resposta que só pensa é cortada no limite de saída.
- Leia cada achado antes de consertar: a prova mostra o comportamento, não que o esperado esteja certo.
- Consertou, a prova vai para `tests/regressions/`: ela sai 0 enquanto o defeito não voltar. Ela pega também conserto malfeito.
- Dê `fallback` à raia de caçada longa. Em 23/12/2026 o plano do GLM acabou no meio de duas caçadas e a raia não tinha para onde ir.
- Caçada reprovada por cota não é lixo: olhe `findings/` antes de repetir. Naquela noite, 5 provas já gravadas renderam 5 consertos.
- Copie a pasta de trabalho com os arquivos ocultos. Sem o `.gitignore`, o arquivo que o próprio oráculo gera conta como "mexeu em outro arquivo" e reprova trabalho certo.

## Primeiro passo

Leia integralmente e siga: `./step-01-route.md` para iniciar o fluxo.
