---
ticket: KAM-451
data: 2026-12-23
autor: Equipa KAMBÁ (redigido por agente)
---

§6.3, passo 1 do `createOrder`: o recibo lê-se antes de revalidar preço, stock e tecto, e uma encomenda já criada devolve-se sem os medir. O passo não dizia onde a revalidação corria, e o código fazia-a primeiro.
