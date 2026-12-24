---
ticket: KAM-394
data: 2026-12-24
autor: Equipa KAMBÁ (redigido por agente)
---

As tabelas das variáveis do `com` e do `onboarding-web` ganham a `KAMBA_IDENTIFICACAO_DO_CLIENTE`, desligada por omissão. Liga-se em `staging`, para medir; `prod` não a liga. Em `staging` a `KAMBA_COM_IDENTITY_DB_URL` passa a obrigatória: estava vazia, e sem ela o COM não guarda nem abre dados de um cliente.
