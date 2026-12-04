---
title: "Qwen4-35B-A3B no llms.surf cloud: ~200 tok/s numa RTX 3090"
description: "O Qwen4-35B-A3B (versão uncensored, IQ3_S) está no ar no cloud.llms.surf, servido pelo Strata com MTP numa única RTX 3090. Para testar, peça uma chave de API temporária pelo WhatsApp."
date: 2026-12-04
slug: qwen4-35b-a3b-no-cloud
lang: pt-BR
author: Carlos
tags:
  - qwen4
  - moe
  - strata
  - cloud
canonical: https://llms.surf/blog/qwen4-35b-a3b-no-cloud
---

O **Qwen4-35B-A3B** está no ar no [llms.surf cloud](https://cloud.llms.surf). É um MoE de 35 bilhões de parâmetros com cerca de 3 bilhões ativos por token, rodando numa única RTX 3090 a **~200 tok/s** pela API, com 32 mil tokens de contexto.

**Quer testar?** [Mande uma mensagem no WhatsApp](https://wa.me/5522981078606?text=Oi%21%20Quero%20uma%20chave%20de%20API%20tempor%C3%A1ria%20para%20testar%20o%20Qwen4%20no%20llms.surf) pedindo uma chave de API temporária.

## O que está rodando

- **Modelo:** `AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF`, arquivo `AD-IQ3_S`. É uma versão editada para não recusar pedidos; a qualidade das respostas não foi medida por nós.
- **Motor:** Strata, fork `qwen4-opt`. Todos os 10.240 especialistas ficam na placa, a tabela de n-gramas (11,5 GB) é lida do NVMe, e a camada MTP do próprio modelo propõe 3 tokens por vez para a placa conferir.
- **Velocidade:** 199,7 tok/s medidos pela API, num pedido por vez. A especulação não muda o texto: com e sem MTP, a saída gulosa é a mesma.

Antes de escolher essa configuração, medimos 17 formas de rodar o modelo nessa placa. O melhor caminho do llama.cpp fez ~122 tok/s com MTP e ~105 sem. As tabelas completas estão no [post do bestmodel.run](https://bestmodel.run/blog/qwen4-35b-a3b-rtx-3090-strata-mtp).

## Como usar

A API é compatível com a OpenAI: só muda a `base_url`. O modelo responde no serviço `chat`.

```bash
curl https://cloud.llms.surf/v1/chat/completions \
  -H "Authorization: Bearer SUA_CHAVE" \
  -H "Content-Type: application/json" \
  -d '{"model":"chat","messages":[{"role":"user","content":"Explique o que é um hash map."}]}'
```

```python
from openai import OpenAI

client = OpenAI(base_url="https://cloud.llms.surf/v1", api_key="SUA_CHAVE")
r = client.chat.completions.create(model="chat", messages=[{"role": "user", "content": "Olá!"}])
print(r.choices[0].message.content)
```

`stream: true` também funciona. O modelo pensa antes de responder; deixe `max_tokens` com folga para a resposta caber depois do raciocínio.

## Limites

- É uma placa só. Pedidos ao mesmo tempo entram numa fila.
- A chave temporária vale por algumas horas, contadas a partir da primeira chamada.
- Não guardamos o texto dos pedidos; guardamos só a contagem de tokens de cada chave.
