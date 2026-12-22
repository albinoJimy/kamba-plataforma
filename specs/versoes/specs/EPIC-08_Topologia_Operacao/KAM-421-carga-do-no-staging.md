---
ticket: KAM-421
data: 2026-12-22
aprovacao: fundador, 2026-12-22 («A: sondas httpGet»; A, B, C, D, E e F só para staging)
---

KAM-421 acrescentado e entregue no mesmo PR (linha na Tabela Resumo e bloco em `specs/tickets/KAM-421.md`), da leitura do nó de `staging` com loadavg de ~40 em 8 núcleos. As sondas `exec` passam a `httpGet` onde o `kubelet` chega ao GET do compose, com período de 30 s e prazo de 10 s, e o lint do `tools/k3s_staging` passa a exigir essa forma: é uma mudança de *gate* ratificada pelo fundador. Os serviços pequenos passam de 0,25 a 0,5 de CPU no compose de `staging`, o `prazo-do-dono` passa a correr de 5 em 5 min. O metrics-server ficou fora: não fica pronto no kernel 5.4 do nó. O `puxar` já não repetia uma release tentada, e fica como estava.
