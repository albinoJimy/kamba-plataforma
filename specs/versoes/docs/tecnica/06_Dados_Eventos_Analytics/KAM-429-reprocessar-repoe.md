---
ticket: KAM-429
data: 2026-12-22
autor: Equipa KAMBÁ (redigido por agente)
---

§6.4 e §6.5: reprocessar uma entrada da DLQ repõe o evento na fila. A consulta do reconciliador ganha a segunda metade, com os pares cujas entradas estão todas `reprocessada`, na janela de 24 h contada da resolução.
