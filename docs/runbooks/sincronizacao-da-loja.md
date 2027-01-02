# Runbook — a sincronização do WhatsApp de uma loja parada

**Esboço** (KAM-543). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O dono ligou à KAMBÁ o número que já usa no telemóvel (coexistência). A KAMBÁ pede à Meta os contactos e o histórico, e a loja só se activa com isso acabado |
| Severidade | P2 por pedir, P3 por acabar (*proposta*) |
| Quem age | Uma pessoa da operação |
| Prazo | **24 horas a contar da ligação**: depois disso a Meta já não aceita os pedidos, e o dono tem de ligar o número outra vez |
| Alertas que apontam para aqui | `sincronizacao_por_pedir` (P2), `sincronizacao_por_acabar` (P3) e `sincronizacoes_por_medir` (P2) |
| Estado | **Esboço** |

## 1. Porquê

Os pedidos faz-os o `onboarding-lote`, de dez em dez minutos até a Meta os aceitar. Os avisos que ela manda a seguir trata-os o `worker-canal-entrada`:

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=1h | grep -E 'sincronizacao|es_sincronizado|guia_volta'
kubectl -n kamba logs deploy/worker-canal-entrada --since=1h | grep sincronizacao
```

| O que diz | O que é | O que fazer |
|---|---|---|
| `sincronizacao_por_pedir`, com `fora_das_24h` | A Meta recusou por já terem passado as 24 horas (código 2593108 dela) | §3 |
| `sincronizacao_por_pedir`, com `190` | O *token* da loja já não serve | [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `sincronizacao_por_pedir`, com outro número | O código de erro da Meta | Procurar o código na [lista dela](https://developers.facebook.com/documentation/business-messaging/whatsapp/support/error-codes) |
| `sincronizacao_por_pedir`, com `recusada_401` ou `recusada_403`, `sem_canal`, `sem_segredo` ou `nao_abre` | A loja não tem *token* que sirva | [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `sincronizacao_por_pedir`, com `TypeError`, `TimeoutError` ou `recusada_5…` | A Meta não respondeu. Repete-se sozinho | [`RB-K01`](RB-K01-meta-em-baixo.md) se durar |
| `sincronizacao_em_atraso` | Passaram 12 horas | §2 |
| `sincronizacao_sem_fim_dito` | Passaram 24 horas com os pedidos aceites, e a Meta não disse que acabou. A loja seguiu em frente | Nada. É o normal numa loja sem mensagens |
| `sincronizacao_falhada` | Passaram 24 horas com um pedido por aceitar | §3 |
| `sincronizacao_atrasado`, no `worker-canal` | Chegou um aviso de uma ligação anterior | Nada |
| `sincronizacoes_por_ler` | A base não respondeu à medição | [`base-sem-ligacoes.md`](base-sem-ligacoes.md) |
| nada | O processo está em baixo | `kubectl -n kamba get pods` |

## 2. Qual é a loja

Só leitura, sem mostrar o número:

```sql
SELECT g.onboarding_id, g.estado, g.numero_confirmado, g.numero_ligado_at, k.estado AS canal,
       x.estado AS sincronizacao, x.prazo_em, x.pedido_tentado_em, x.contactos_pedidos_em, x.historico_pedido_em,
       x.contactos_vistos, x.mensagens_vistas, x.meta_error_code
  FROM platform.onboarding_guia g
  JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id
  LEFT JOIN platform.channel_coexistence x ON x.tenant_id = k.tenant_id AND x.channel_id = k.id
  JOIN platform.onboarding_case c ON c.id = g.onboarding_id
 WHERE k.channel_mode = 'coexistencia' AND k.estado <> 'encerrado' AND NOT g.sincronizado
   AND c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado')
   AND (g.estado IN ('subscrito', 'a_sincronizar') OR (g.estado = 'falhado' AND g.motivo = 'sincronizacao_vencida'))
 ORDER BY g.numero_ligado_at;
```

| O que se vê | O que é |
|---|---|
| `numero_confirmado` a `false` | Só se pede com o número confirmado, e o prazo corre na mesma: [`numero-por-confirmar.md`](numero-por-confirmar.md) primeiro |
| `sincronizacao` vazia | A volta do `onboarding-lote` não corre: §1 |
| Um dos `…_pedidos_em` vazio, com o `pedido_tentado_em` recente | A Meta está a recusar: o código está no registo do §1 |
| Os dois preenchidos, sem mensagens | A Meta aceitou e ainda não mandou nada. Às 24 horas fecha sozinha. Se há mais lojas assim, ver se o `worker-canal-entrada` corre e tem a `KAMBA_AVISOS_DA_META` ligada |

**Não mudes estes estados à mão.** O `sincronizado` abre a activação da loja.

## 3. Quando falhou

O guia da loja fica em `falhado` com `sincronizacao_vencida`. Se o número se desligou entretanto fica em `desligado`, sem este alerta. Nos dois casos a página de registo volta a abrir, também com a loja já criada, e diz ao dono o que fazer:

1. no WhatsApp Business, abrir **Definições → Conta → Business Platform** e desligar a KAMBÁ;
2. voltar à página de registo e tocar em «Ligar o WhatsApp».

A ligação nova usa o mesmo canal, com um *token* novo, e pede tudo outra vez. Numa loja já aberta nada disto acontece: o número dela funciona, e segue sem o histórico.

**Nenhum caso se abre.** Se o dono não repetir sozinho, telefona-lhe, para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4): o `sincronizacao_por_acabar` fica ligado até ele repetir a ligação, ou até o registo se cancelar. A Meta manda desligar na app antes de repetir (CONFIRMADO na documentação dela, lida a 2026-12-27); com um número verdadeiro o caminho inteiro está NÃO VERIFICADO, à espera da aprovação da aplicação (KAM-102).

## 4. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-543: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
