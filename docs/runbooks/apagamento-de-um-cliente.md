# Runbook — o pedido de apagamento de um cliente não se aplica

**Esboço** (KAM-576). A volta e os alertas têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Um cliente pediu na conversa que lhe apagassem os dados, e o pedido não fecha |
| Severidade | P2 (*proposta*): nenhuma loja pára, mas o prazo dito ao cliente são trinta dias |
| Quem age | Operação |
| Alertas que apontam para aqui | `apagamento_a_falhar` (P2), um sítio falha há meia hora; `apagamento_parado` (P2), um pedido falha antes de chegar aos sítios, ou é de uma pessoa da loja; `apagamento_atrasado` (P2), um pedido aberto há vinte dias; `apagamentos_por_medir` (P2), a volta não acaba há quinze minutos |
| Estado | **Esboço** |

## 1. Ver que pedidos estão abertos, e porquê

```sql
SELECT d.dsar_id, d.tenant_id, d.recebido_at, d.prazo_interno_at, d.estado, d.espera_motivo,
       (SELECT string_agg(e.escopo, ',' ORDER BY e.escopo) FROM platform.erasure_ledger e WHERE e.dsar_id = d.dsar_id) AS feitos
  FROM platform.dsar_requests d WHERE d.tipo = 'eliminacao' AND d.estado <> 'concluido' ORDER BY d.recebido_at;
```

Um pedido de cópia dos dados (`tipo = 'exportacao'`) com vinte dias também conta nos atrasados: o envio não saiu. O cliente pode
pedi-la outra vez na conversa; se já não escreve, responde-lhe uma pessoa.

| `espera_motivo` | O que quer dizer | O que fazer |
|---|---|---|
| vazio | ainda não lhe pegaram, ou está a andar | nada; a volta corre de 5 em 5 minutos |
| `retencao_legal` | há uma retenção legal sobre o cliente, uma das fichas dele ou a loja | nada se apaga até ela ser levantada. Responder ao cliente é decisão de uma pessoa `(a confirmar por parecer)` |
| `em_conversa` | a conversa ainda não parou: 10 minutos com o assistente, 24 horas com uma pessoa | se estiver assim há dias, resolver a conversa no Chatwoot. Aos 25 dias do pedido apaga-se na mesma |
| `encomenda_por_acabar` | o contacto e a morada esperam por uma encomenda, uma devolução ou uma marcação | fechá-la. Aos 25 dias do pedido o contacto apaga-se na mesma: quem ainda tiver de a entregar aponta-o antes |
| `pessoa_da_loja` | quem pediu é o dono, ou confirma pagamentos | não se apaga como cliente. Trata-se à mão, com a saída da loja ou da pessoa. A conversa prometeu-lhe trinta dias |
| `falha` | um sítio falhou | §2 |

## 2. Um sítio falha

O registo do `onboarding-lote` diz qual, com `outcome` `apagamento_<sítio>_falhou` e a loja. Os outros sítios seguiram, e o que
falhou repete-se em cada volta.

| Sítio | Causa provável |
|---|---|
| `cofre` | a ligação do `kamba_identity` (`KAMBA_LOTE_IDENTITY_DB_URL`). Enquanto falhar, a conversa também não sai |
| `sto` | o armazém de ficheiros não responde |
| `chatwoot` | `sem_token_do_atendimento`: falta o *token* da loja ([`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md)); `RespostaInesperadaError`: o *token* já não é de um administrador; `ProvedorIndisponivelError`: não respondeu |
| `agr`, `dat` | a base. Uma tabela nova que aponta para uma das que se apagam recusa o `DELETE` |

`apagamento_pedido_falhou` com um erro do armazenamento é o registo de fora: sem ele escrito **nada se apaga**.

Se só o `chatwoot` nunca fecha e não há erro, o Chatwoot aceitou os pedidos e não os cumpriu: quem apaga é a fila do
`chatwoot-worker`. Vê se está de pé.

## 3. A volta não acaba

`outcome` `apagamento_volta_falhou`: a base não respondeu. No arranque, `apagamento_por_configurar` diz o que falta:
`sem_chatwoot`, `sem_identidade` ou, em produção, `sem_registo_fora`. **Por configurar não dá alerta próprio**: a
`apagamento_ligado` fica a 0, e o que avisa é o pedido com vinte dias.

## 4. Ligar e desligar

`KAMBA_APAGAR_A_PEDIDO` no `onboarding-lote`: só `ligada` a liga. **O que se apaga não volta.** Em produção está desligada, e
ligá-la é decisão do fundador, com a `KAMBA_IDENTIFICACAO_DO_CLIENTE`: ligada só esta, os pedidos ficam registados e
ninguém os aplica.

Depois de repor uma cópia da base, desliga-a antes de arrancar e segue o anexo B do
[`RB-K08`](RB-K08-base-de-dados-e-restauro.md).

## 5. Corrigir o telefone de um cliente que o pede

O nome, o NIF e a morada corrige-os o próprio cliente na conversa. O telefone, não: corrige-o quem opera, com um comando.

**De quem é a ficha di-lo a conversa.** O comando recebe o número da conversa do Chatwoot em que a pessoa pediu, o do endereço
`…/conversations/<número>`, e corrige quem escreveu nela. O telefone que a pessoa diz ser o seu de agora não prova nada: o
Chatwoot não mostra o verdadeiro. Quem já não tem o número antigo não consegue pedir por ele: não se corrige, e escreve do número
novo como cliente nova `(a confirmar por parecer)`. Dar a ficha a quem não é dela é dar-lhe as encomendas, a morada e a cópia dos
dados.

**Antes de correr:**

1. Pede-lhe o número certo na conversa, com `+244`, e lê-lho de volta para o confirmar. Um algarismo trocado dá a ficha a quem o tiver.
2. Diz-lhe que, **depois** de feito, tem de escrever à loja do número novo. Até lá não recebe nada, nem o aviso de uma encomenda
   em curso. Se escrever antes, fica com outra ficha e a correcção recusa-se.
3. Confere que não há uma retenção legal sobre a pessoa ou a loja: o número antigo deixa de existir, e o comando **não a vê**,
   porque o papel com que corre não lê a auditoria. Como `kamba_batch`; `t` é que há, e então não se corrige:

```sql
SELECT EXISTS (SELECT 1 FROM (SELECT DISTINCT ON (entity, entity_id) entity, entity_id, action FROM platform.audit_log
                               WHERE tenant_id = '<loja>' AND action IN ('retention.hold_aplicado', 'retention.hold_levantado')
                               ORDER BY entity, entity_id, id DESC) h
                WHERE h.action = 'retention.hold_aplicado'
                  AND (h.entity = 'retention_hold_tenant' OR h.entity_id IN (
                       SELECT unnest(platform.fichas_do_mesmo_cliente(v.tenant_id, ARRAY[v.contact_id]))::text
                         FROM platform.handoffs p JOIN platform.conversations v ON v.tenant_id = p.tenant_id AND v.id = p.conversation_id
                        WHERE p.tenant_id = '<loja>' AND p.external_id = '<número da conversa>')));
```

**O comando.** Escreve-se o número certo, *Enter*, outra vez o mesmo, *Enter*:

```bash
kubectl -n kamba-prod exec -it deploy/worker-canal-entrada -- /bin/sh /run/kamba/lancador.sh \
  node services/worker-canal/src/corrigir_telefone.ts --loja <tenant_id> --conversa <número> --por <o teu nome curto>
```

`telefone_corrigido` é que ficou feito. A partir daí quem escreve do número novo é a pessoa, e quem escreve do antigo é alguém
novo. **Se parou por outra razão, repete-se o mesmo comando**: acaba o que faltava. Um pedido parado há vinte dias conta no
`apagamento_atrasado`.

| `error_code` | O que quer dizer | O que fazer |
|---|---|---|
| `conversa_desconhecida` | esta loja não tem essa conversa | conferir a loja e o número da conversa |
| `telefone_de_outro_contacto` | o número certo já é de outro cliente desta loja, muitas vezes a própria pessoa, que já escreveu dele | nada muda. **Não se juntam as fichas** |
| `pessoa_da_loja` | é o dono, ou confirma pagamentos | muda-se no painel, com a espera de lá |
| `cliente_apagado` | os dados da pessoa já foram apagados | nada a fazer |
| `numero_mal_escrito`, `numeros_diferentes`, `faltam_os_numeros`, `argumentos` | nada mudou | repetir |

## 6. O que nunca se faz

- Fechar um pedido à mão, ou escrever no `erasure_ledger`: é a prova, e a base recusa-a a quem não a deve escrever.
- Apagar encomendas, pagamentos ou o comprovativo de um pagamento por causa de um pedido.
