---
ticket: KAM-143
data: 2026-12-29
autor: Equipa KAMBÁ (redigido por agente)
---

A prova nocturna corre primeiro, em cada mutação da `tests_entrada`, o módulo que a costuma apanhar, e a suite inteira a seguir se ele passar. Nessa ordem só conta uma falha desse módulo; se cair outro, repete-se a suite pela ordem do costume. Uma mutação que sobrevive continua a passar pela suite inteira. A linha de base de cada um desses módulos corre também sozinha.
