---
ticket: KAM-420
data: 2026-12-22
autor: Equipa KAMBÁ (redigido por agente)
---

KAM-420 acrescentado ao EPIC-01 e entregue no mesmo PR: o ensaio `test_o_sql_do_com_escreve_a_linha_encadeada_e_sem_o_telefone` procurava «999» num uuid4 aleatório e avermelhou o *gate* 8 do #263 e do #509 ao acaso; passa a procurar os nove algarismos do telefone. O `Bloqueia` do KAM-002 ganha o KAM-420. As contagens (§1, §3.1, TOTAL) foram escritas pelo `make backlog-sync`.
