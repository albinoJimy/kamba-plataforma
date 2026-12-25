---
ticket: KAM-399
data: 2026-12-25
autor: Equipa KAMBÁ (redigido por agente)
---

§6.1 e §6.2: a aresta `aguarda_pagamento → cancelada`, o cliente que desiste antes de pagar, e o cancelamento aceite pela loja a caminho do reembolso. A tabela dos eventos diz que o AGR lê o `order.exception` na `v4` e avisa a loja do `order.cancelled` com o motivo `cliente_desiste`.
