---
ticket: KAM-422
data: 2026-12-22
aprovacao: fundador, 2026-12-22 («Pré-puxar (Recomendado)»)
---

KAM-422 acrescentado ao EPIC-08 e entregue no mesmo PR: o `release staging` pré-puxa as imagens novas da release num `Job` descartável antes da primeira escrita, com o desfecho `prepull_falhou` se ele não acabar em 15 min, e o `rollout status` que falha passa a dizer qual Deployment. As contagens foram escritas pelo `make backlog-sync`.
