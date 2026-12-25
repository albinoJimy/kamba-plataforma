---
ticket: KAM-434
data: 2026-12-24
autor: Equipa KAMBÁ (redigido por agente)
---

Na tabela dos eventos, o AGR passa a ler o `order.created`, para avisar o dono da encomenda nova. O contrato não muda. O `stock.low` passa a sair também quando é uma venda que deixa o artigo abaixo do limiar, e não só quando o dono acerta a quantidade.
