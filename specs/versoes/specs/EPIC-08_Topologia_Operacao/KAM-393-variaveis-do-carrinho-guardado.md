---
ticket: KAM-393
data: 2026-12-24
autor: Equipa KAMBÁ (redigido por agente)
---

As tabelas das variáveis do `com` e do `onboarding-web` ganham a `KAMBA_CARRINHO_GUARDADO` e a `KAMBA_LEMBRETE_DO_CARRINHO`, desligadas por omissão, e a do `com` a `KAMBA_LEMBRETES`, que só o *job* `lembretes` usa. As duas primeiras ligam-se em `staging`, para medir; `prod` não as liga.
