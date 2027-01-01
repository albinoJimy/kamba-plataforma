---
ticket: KAM-143
data: 2027-01-01
autor: Equipa KAMBÁ (redigido por agente)
---

A prova nocturna corre primeiro o módulo que costuma apanhar cada mutação em nove suites, e não só na `tests_entrada`, com a lista em `db/mutacoes_a_frente.json`, gerada dos registos de uma noite. O encravamento que o `test_trancas_das_migracoes.py` provoca de propósito deixa de invalidar a prova das outras mutações, e três mutações cujo defeito é o próprio encravamento contam como apanhadas quando falha o ensaio delas, com o sinal e a instrução delas. O número de fatias e o tecto de 150 minutos ficam.
