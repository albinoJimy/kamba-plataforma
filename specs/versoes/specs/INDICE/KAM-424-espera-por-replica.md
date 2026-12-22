---
ticket: KAM-424
data: 2026-12-22
aprovacao: fundador, 2026-12-22 («ESPERA_S por réplica»)
---

KAM-424 acrescentado ao EPIC-08 e entregue no mesmo PR: o `rollout status` de cada Deployment espera `ESPERA_S` vezes as réplicas pedidas, porque um de duas réplicas com o nó carregado precisava de 166 s contra os 120 s. As contagens foram escritas pelo `make backlog-sync`.
