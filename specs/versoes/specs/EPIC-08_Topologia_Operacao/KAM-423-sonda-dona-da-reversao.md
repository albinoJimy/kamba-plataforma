---
ticket: KAM-423
data: 2026-12-22
aprovacao: fundador, 2026-12-22 («Patch da sonda (1)»)
---

KAM-423 acrescentado ao EPIC-08 e entregue no mesmo PR: antes do `apply`, o `aplicar` troca por JSON patch a sonda que muda de tipo, que o `rollout undo` de uma reversão deixa ao gestor `kubectl`, e uma falha do `kubectl` passa a dizer porquê. As contagens foram escritas pelo `make backlog-sync`.
