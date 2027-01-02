# Runbook — um número novo por registar na Meta

**Esboço** (KAM-548). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono ligou à KAMBÁ um número novo (`cloud_only`). Falta registá-lo na Meta, e até lá a loja **não consegue enviar** |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | Uma hora desde a ligação (*proposta*): cabem nela as três primeiras tentativas |
| Alertas que apontam para aqui | `numero_por_registar` (P2) e `numeros_por_registar_por_medir` (P2) |
| Estado | **Esboço** |

## 1. Porquê

Quem regista é o `gwy-canais`, de minuto a minuto, com o PIN que guardou no cofre ao ligar o número:

```bash
kubectl -n kamba logs deploy/gwy-canais --since=6h | grep -E 'numero_por_registar|numero_registado|registo_dos_numeros|canais_internos'
```

| O que diz | O que é | O que fazer |
|---|---|---|
| `pin_recusado` | O número já tem na Meta uma confirmação em dois passos com outro PIN | §3 |
| `limite_da_meta` | Dez pedidos em 72 horas: a Meta bloqueou o número (133016 dela) | Esperar as 72 horas. Ligar outra vez não ajuda, e o sistema não volta a pedir antes |
| `pin_perdido` | O cofre já não tem o PIN | Pedir ao dono que ligue o número outra vez na página de registo: cria-se um PIN novo |
| `cofre` | O cofre não respondeu. Repete-se de cinco em cinco minutos | Ver o estado do Doppler |
| `token_…` | A loja não tem *token* que sirva | [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `meta_sem_resposta` ou `meta_http_5…` | A Meta não respondeu. Repete-se sozinho, cada vez mais tarde | [`RB-K01`](RB-K01-meta-em-baixo.md) se durar |
| `meta_133006` | O número ainda não foi verificado na Meta | O dono acaba a verificação no Gestor do WhatsApp |
| `meta_133015` | O número foi apagado há pouco | Nada: a tentativa seguinte já serve |
| `meta_` com outro número | O código de erro da Meta | Procurar o código na [lista dela](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes) |
| `canais_internos_sem_meta` | O `gwy-canais` não tem a configuração da Meta, e a volta não corre | Ver as variáveis e os segredos dele |
| nada | O processo está em baixo | `kubectl -n kamba get pods` |

## 2. Qual é a loja

Só leitura, sem mostrar o número nem a referência do PIN:

```sql
SELECT g.onboarding_id, c.fase, g.numero_confirmado, g.numero_ligado_at, k.estado AS canal,
       o.registo_motivo, o.registo_tentativas, cardinality(o.registo_pedidos) AS pedidos, o.registo_proxima_em
  FROM platform.channel_onboarding o
  JOIN platform.tenant_channels k ON k.tenant_id = o.tenant_id AND k.id = o.channel_id
  JOIN platform.onboarding_guia g ON g.tenant_id = k.tenant_id AND g.phone_number_id = k.phone_number_id
  JOIN platform.onboarding_case c ON c.id = g.onboarding_id
 WHERE k.channel_mode = 'cloud_only' AND k.estado NOT IN ('desligado', 'encerrado')
   AND o.registado_em IS NULL AND o.pin_ref IS NOT NULL
 ORDER BY g.numero_ligado_at;
```

| O que se vê | O que é |
|---|---|
| `numero_confirmado` a `false` | Só se regista o número que o dono disse ser dele: [`numero-por-confirmar.md`](numero-por-confirmar.md) primeiro |
| `registo_motivo` vazio e `registo_tentativas` a 0 | Ninguém tentou: a volta não corre, §1 |
| `registo_motivo` preenchido | A causa da última falha: §1. O `pin_recusado` fica até o número se registar, mesmo que a falha seguinte seja outra; essa está no registo |
| `registo_proxima_em` | A hora da próxima tentativa. Com oito `pedidos` nas últimas 72 horas não se pede, para não chegar ao bloqueio da Meta |

**Não mudes estas colunas à mão.** Um `registado_em` escrito à mão deixa a loja a achar que envia, e apagar os `registo_pedidos` leva ao bloqueio.

## 3. Quando o PIN é recusado

Só o dono pode resolver, e **a KAMBÁ nunca lhe pede o PIN**. A página de ligar o número diz-lhe o que fazer, também com a loja já aberta. **Nenhum SMS sai**: telefona-lhe, para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4).

1. no Gestor do WhatsApp, abrir as definições do número;
2. escolher «Confirmação em dois passos» e desligá-la.

A tentativa seguinte regista o número sem o dono fazer mais nada. As esperas crescem até um dia, e por isso pode demorar. Se ele não puder esperar, liga o número outra vez na página de registo: a espera recomeça, e os pedidos já feitos continuam a contar.

O nome dos menus e o que a Meta faz a um número verdadeiro estão NÃO VERIFICADOS, à espera da aprovação da aplicação (KAM-102).

## 4. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-548: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
