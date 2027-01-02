# Runbook — uma loja a que só falta o pagamento à Meta

**Esboço** (KAM-544). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O número da loja está ligado e verificado, e o passo do pagamento (`meta_pagamento`) não fecha: a loja **não abre**. Ou uma loja aberta cuja conta a Meta deixou de nos deixar ver |
| Severidade | P3 (*proposta*) |
| Quem age | Uma pessoa da operação, que telefona ao dono |
| Prazo | 72 horas desde a ligação do número (*proposta*): a sincronização pode levar 24, e ficam duas para o dono |
| Alertas que apontam para aqui | `pagamento_da_loja_por_fechar` (P3) e `pagamentos_das_lojas_por_medir` (P2) |
| Estado | **Esboço** |

## 1. O que se sabe, e o que não

A Meta **não nos diz se a conta tem cartão**. Só mostra um erro quando há um: o 141006, que trava as conversas que a loja começa e deixa passar as respostas. O passo fecha com dois factos: o dono dizer, na página de ligar o número, que juntou o cartão, e a Meta não mostrar um erro de pagamento depois disso. **Um passo verde não prova que o cartão existe.**

Só funciona com `KAMBA_CARTAO_DA_META=dono` no `onboarding-web` **e** no `onboarding-lote`. Sem ela nenhuma loja fecha o passo, e o alerta toca por todas. Quem confirma é o dono, por decisão do fundador de 2026-12-28. Está ligada em `staging`; em `prod` não, até à ordem dele.

## 2. Qual é a loja

Só leitura:

```sql
SELECT g.onboarding_id, c.fase, g.estado AS guia, k.estado AS canal, k.motivo_restricao, g.numero_ligado_at,
       g.pagamento_declarado_em, g.pagamento_declarado_por, g.pagamento_waba_id = g.waba_id AS desta_conta,
       g.pagamento_lido, g.pagamento_lido_em, g.pagamento_tentado_em, x.ok, x.evidencia_ref
  FROM platform.onboarding_guia g
  JOIN platform.onboarding_case c ON c.id = g.onboarding_id
  JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id AND k.waba_id = g.waba_id
  LEFT JOIN platform.onboarding_gate x ON x.onboarding_id = g.onboarding_id AND x.gate = 'meta_pagamento'
 WHERE c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado') AND k.estado <> 'encerrado'
   AND (g.estado = 'verificado' OR k.motivo_restricao = 'payment_method' OR g.pagamento_tentado_em > coalesce(g.pagamento_lido_em, '-infinity'))
 ORDER BY g.numero_ligado_at;
```

| O que se vê | O que é | O que fazer |
|---|---|---|
| `pagamento_declarado_em` vazio, ou `desta_conta` falso | O dono ainda não disse que juntou o cartão a esta conta | Telefonar-lhe, para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4): juntar o cartão no Gestor do WhatsApp, e tocar em «Já juntei o cartão» na página de ligar o número |
| `evidencia_ref` é `erro_de_pagamento` | A Meta mostra um problema com o pagamento | O dono confirma ou troca o cartão. Lê-se outra vez de dez em dez minutos, e o passo fecha sozinho |
| `evidencia_ref` é `por_ler` | A Meta não respondeu, ou o que disse não chega para decidir | §3 |
| `motivo_restricao` é `payment_method` | Uma loja aberta com o erro: responde a quem lhe escreve e não começa conversas | O mesmo que na segunda linha. O dono foi avisado pelo assistente. Solta-se sozinha |

**Não escrevas o gate nem estas colunas à mão.** Uma loja que abra sem cartão deixa de ter as respostas entregues quando esgotar as mil mensagens grátis do mês.

## 3. Porque é que não se lê

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=6h | grep -E 'pagamento_da_loja_por_ler|meta_pagamento|cartao_da_meta|guia_volta_pagamento'
```

| `error_code` | O que é | O que fazer |
|---|---|---|
| `cartao_da_meta_desligado` (no `outcome`) | A variável está vazia | §1 |
| `recusada_401`, `recusada_403` ou `token_…` | O *token* da loja não serve | [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `recusada_400` | A Meta não nos deixa ler a conta | Ver as permissões da aplicação (KAM-102) |
| `recusada_5…` ou `TimeoutError` | A Meta não respondeu. Repete-se sozinho | [`RB-K01`](RB-K01-meta-em-baixo.md) se durar |
| `conta_bloqueada` | A Meta bloqueou a conta por outra razão | O dono vê o motivo no Gestor do WhatsApp |
| `conta_por_perceber` ou `sem_a_conta` | A resposta não tem a forma documentada | Abrir um ticket: a Meta pode ter mudado a resposta |

Uma leitura sem erro vale 72 horas. Se a Meta deixar de responder mais tempo do que isso antes de a loja abrir, o passo volta a vermelho.

## 4. Desligar

Tirar a variável dos dois serviços. A volta seguinte põe vermelhos os passos que o dono tinha fechado em lojas por abrir, e solta os canais limitados por `payment_method`. As lojas abertas continuam abertas.

O que a Meta responde sobre a conta de uma loja verdadeira está NÃO VERIFICADO, à espera da aprovação da aplicação (KAM-102).

## 5. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-544: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
