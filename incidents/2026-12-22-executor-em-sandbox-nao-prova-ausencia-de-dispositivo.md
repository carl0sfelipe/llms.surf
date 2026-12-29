---
id: 2026-12-22-executor-em-sandbox-nao-prova-ausencia-de-dispositivo
titulo: Executor em sandbox disse que /dev/kvm não existe — e existia
data: 2026-12-22
recorrivel: sim
regra: pendente
status: aberto
---

# Executor em sandbox disse que /dev/kvm não existe — e existia

## Sintoma

A tarefa 166 reportou que `/dev/kvm` não existia e que não havia emulador na máquina. Os dois existiam; o laço autônomo não estava travado por isso, mas a resposta afirmava ausência como fato sobre a máquina.

## Causa

O executor roda dentro de um sandbox que esconde dispositivos do host. O que ele vê é a visão da sandbox, não da máquina. Evidência: `backlog/T7-perto-auditorias.md` (22/12, S02), item 2 das perdas de contexto: "a tarefa 166 disse que `/dev/kvm` não existe e que não há emulador. Os dois existem: o sandbox do executor esconde os dispositivos".

## Correção aplicada

Nenhuma. A auditoria de intenção (T7) é que pegou a contradição, por leitura de código fora da sandbox.

## O que falta

Convenção de leitura: "não existe" vindo de executor em sandbox vale como "não enxergo daqui", nunca como fato sobre a máquina; afirmação de ausência só se confirma com conferência fora da sandbox. Sem código que force isso, continua valendo o texto do prompt como garantia.

## Pode acontecer de novo?

Sim. Qualquer tarefa de ambiente (hardware, processo, serviço) pode receber um "não existe" falso e tomar decisão em cima.
