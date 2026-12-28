# Runbook — as mensagens-modelo de uma loja na Meta

**Esboço** (KAM-550). A consulta do §2 corre nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Uma loja ligou o número do WhatsApp, e uma mensagem-modelo da KAMBÁ não está aprovada na conta dela. Fora das 24 horas a loja não fala com esse cliente. Dentro delas nada muda, e a activação não pára |
| Severidade | P2 (*proposta*) |
| Quem age | Uma pessoa da operação. Mudar um texto, ou pedir uma mensagem nova à Meta, é decisão do fundador |
| Prazo | 1 dia útil de Luanda (*proposta*) |
| Alertas que apontam para aqui | `template_da_loja_recusado`, `template_da_loja_por_aprovar` e `templates_das_lojas_por_medir`, os três P2 |
| Estado | **Esboço** |

**Aprovada não quer dizer enviada.** A `retomar_conversa`, a única que se cria hoje, só sai com a
`KAMBA_TEMPLATE_RETOMAR=retomar_conversa:pt_PT` no `worker-canal`, e nenhum ambiente a tem. Os avisos do pagamento e da entrega
não têm mensagem-modelo com texto aprovado: fora das 24 horas não saem, e este alerta não o diz.

**Um alerta aceso esconde o seguinte com o mesmo motivo.** A `template_da_loja_recusado` é uma por motivo: enquanto uma loja a
mantém acesa, outra recusada pela mesma razão não avisa outra vez. A consulta do §2 mostra-as todas.

## 1. Porquê

Vê primeiro o registo do `onboarding-lote`:

```bash
kubectl -n kamba logs deploy/onboarding-lote --since=1h | grep -E 'template|guia_volta'
```

| O que diz | O que é | O que fazer |
|---|---|---|
| `templates_da_loja_desligados` (uma vez, no arranque) | A `KAMBA_TEMPLATES_DA_LOJA` está desligada, e ninguém pede nada à Meta. **É assim em `staging` e em produção até o fundador a ligar** | Se há uma loja verdadeira ligada, é a razão do alerta: leva-o ao fundador |
| `template_da_loja_por_tratar`, com `recusada_401`, `recusada_403`, `sem_canal`, `sem_segredo` ou `nao_abre` | A loja não tem *token* que sirva | §2, e [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md) |
| `template_da_loja_por_tratar`, com `recusada_400` | A Meta não aceitou o pedido. O número a seguir é o código dela | Abre um ticket com esse código. Repete-se de dez em dez minutos |
| `template_da_loja_por_tratar`, com `ja_existe` | Outra loja da mesma conta pediu-a ao mesmo tempo | Nada: a volta seguinte encontra-a |
| `template_da_loja_por_tratar`, com `sem_lista`, `sem_id`, `estado_desconhecido`, `categoria_desconhecida` ou `sem_texto` | A Meta respondeu de uma forma que o código não conhece. Nada se mudou | Se durar um dia, abre um ticket com o código |
| `template_da_loja_por_tratar`, com outro código | A Meta ou a rede não responderam | [`RB-K01`](RB-K01-meta-em-baixo.md) se durar |
| `templates_por_ler` | A base não respondeu à medição | [`base-sem-ligacoes.md`](base-sem-ligacoes.md) |
| nada | A Meta ainda está a analisar, ou o processo está em baixo | §2, e `kubectl -n kamba get pods` |

Os treze avisos do pedido (KAM-553) só se pedem com a `KAMBA_TEMPLATES_DOS_AVISOS` também ligada, e só o fundador a liga. Desligada, este
alerta não espera por eles. Ao ligá-la, cada loja passa a ter catorze mensagens, dez por volta ao todo: conta com várias voltas.

## 2. Que loja, e em que estado

Só leitura:

```sql
SELECT g.tenant_id, g.waba_id, t.name, t.lang, t.status, t.category, t.motivo, t.bloqueado_em, t.tentado_at, t.updated_at
  FROM platform.onboarding_guia g
  LEFT JOIN platform.message_templates t ON t.tenant_id = g.tenant_id AND (t.waba_id IS NULL OR t.waba_id = g.waba_id)
 WHERE g.numero_confirmado AND (t.name IS NULL OR t.status <> 'approved' OR t.bloqueado_em IS NOT NULL)
 ORDER BY g.numero_ligado_at;
```

| O que se vê | O que é |
|---|---|
| `name` vazio | Ninguém a pediu: a `KAMBA_TEMPLATES_DA_LOJA` está desligada, ou o canal da loja não é o do guia |
| `pending` | Está com a Meta, ou o pedido ainda falha (§1) |
| `rejected`, com `motivo` | A Meta recusou-a: §3 |
| `paused`, ou `disabled` | A Meta parou-a por causa das queixas dos clientes, ou fomos nós, com a qualidade a vermelho. Com `apagada_na_meta`, alguém a apagou na conta da loja |
| `bloqueado_em` preenchido | A categoria passou a `marketing`, ou o texto na conta não é o aprovado: §3 |

## 3. O que fazer

- **Recusada.** Não se volta a pedir sozinha. O `motivo` é o da Meta. Se só uma loja a tem recusada, o problema é da conta
  dela: vê-a no WhatsApp Manager com o dono. Se são várias, é o texto, e um texto novo é um **nome novo** e leva a
  aprovação do fundador.
- **Texto diferente** (`texto_diferente`). A conta já tinha uma mensagem com o mesmo nome. A KAMBÁ não a envia. O dono pode corrigir o
  texto no WhatsApp Manager; a volta seguinte, até um dia depois, vê-o e levanta o bloqueio, se não houver outro por `marketing`.
- **`marketing`.** Envia-se mais cara, e o Piloto não a envia. O bloqueio não se levanta sozinho: leva-o ao fundador.
- **Apagada** (`apagada_na_meta`). A Meta não deixa criar outra com o mesmo nome durante 30 dias, se já esteve aprovada.

**Não mudes a `message_templates` à mão, e não apagues uma mensagem na Meta para a pedir outra vez.** Fica por escrever o comando
que volta a pedir uma mensagem recusada: hoje pede um ticket.

## 4. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | KAM-550: primeira versão, em esboço | Equipa KAMBÁ (redigido por agente) |
| 0.2 | Dezembro 2026 | KAM-553: os treze avisos do pedido e o interruptor deles | Equipa KAMBÁ (redigido por agente) |
