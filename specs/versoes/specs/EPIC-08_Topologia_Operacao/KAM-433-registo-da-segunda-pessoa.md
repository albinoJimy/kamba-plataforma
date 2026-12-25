---
ticket: KAM-433
data: 2026-12-24
autor: Equipa KAMBÁ (redigido por agente)
---

A tabela das variáveis do `onboarding-web` ganha a `COM_SEGUNDA_PESSOA`, a mesma do `com`: sem ela o painel não mostra a página que regista a segunda pessoa. O `onboarding-lote` lê-a também, para registar o dono e essa pessoa. Liga-se em `staging`, para medir; `prod` não a liga.
