# Runbook RB-K02 — Facilitador de pagamentos em baixo

| Campo | Valor |
|---|---|
| ID | **RB-K02** |
| Versão | 1.1 |
| Cenário | A criação de referências falha, os *callbacks* do facilitador param ou chegam inválidos, ou há pagamentos que o cliente fez e nós não reconhecemos |
| Severidade | **P1** |
| Alertas que o activam | `avisos_de_pagamento_recusados` (P1, ramo C), `pagamento_sem_aviso` (P1, ramo F) e `reconciliacao_a_falhar` (P2, ramo E), do KAM-463. O `pagamento_na_fila_de_mortos` (KAM-465) aponta para o [`evento-na-fila-de-mortos.md`](evento-na-fila-de-mortos.md). Duas regras continuam por escrever (`ops/metricas/catalogo.yaml`, `regras_por_escrever`): anomalia ≥ 3 e órfão > 24 h |
| Gatilho manual | Uma PME diz que o cliente pagou e a encomenda não confirmou; referências a falhar nos logs; as consultas do §2 |
| Nível de degradação | **N4** (doc 09 §12): referência «segue em breve» ou `ManualProvider` com limite; reservas estendidas; **nunca** marcar paga sem evento |
| Dono | Plataforma/SRE, com o Responsável de Produto para as confirmações manuais |
| Última revisão | 2026-12-24 (KAM-463: o cabeçalho, o §0, o §1, o §3.1 ponto 2, o §3.2, o §3.3, o §3.5 e o §3.6; o resto é do KAM-083) |
| Último ensaio | **Nunca.** Mesa-redonda, roteiro em [`folha-de-ensaio.md`](folha-de-ensaio.md) §3.3. Credor: o fundador |
| Linha canónica | [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §13, linha RB-K02; §12, N4 |
| Estado | **Proposta**, não ensaiada |

---

## 0. Antes de começar

O que o operador tem de saber antes do primeiro passo:

- **O ProxyPay está desligado em todos os ambientes** (2026-12-24, `KAMBA_PAY_CONFORMIDADE` vazio em `staging`; em `prod` o
  `pay` não liga as *flags*). O adaptador, a rota dos *callbacks* e a reconciliação de 5 em 5 min existem no serviço `pay`
  (KAM-278), e só correm com ele ligado. Até lá, o `pay` guarda cada *callback* em `erro` e responde 200, e os três
  contadores do KAM-463 ficam a zero.
- **Um contador a zero não prova que está tudo bem**, pela mesma razão. Confirmar no registo do arranque do `pay`:
  `service_started` é com o adaptador, `service_started_sem_adaptador` é sem ele.
- **Não confundir com o `hnd_callback_rejeitado_total`**, que conta os *callbacks* do **Chatwoot**, nem com os outros dois
  «reconciliadores»: o `eventos/reconciliador.ts` é do *outbox* e o `orders/reconcile.ts` é do espelho de encomendas.
- **O agendador da expiração das reservas não está ligado** (KAM-071): hoje as reservas
  não expiram sozinhas, e «alargar o TTL» não tem efeito a evitar. Também não há rota nem
  comando para o alargar (`extendReservation` existe só como função).

O que **existe** e vale a pena saber: as tabelas do *ledger* de pagamentos e a regra na
base de que uma cobrança **não passa a `paga` sem autenticação** (`hmac`, `consulta` ou
`manual`; restrição `confirmar_exige_autenticacao`, revisão 0029).

## 1. Cenário e gatilho

| Ramo | Sinal | Vai para |
|---|---|---|
| **A — referências não se criam** | erro 5xx ou 429 do facilitador ao emitir | §3.1 |
| **B — *callbacks* parados** | nenhum *callback* recebido em horário comercial com cobranças emitidas | §3.2 |
| **C — *callbacks* inválidos** | falhas de autenticação > 3 por hora | §3.3 |
| **D — pagamento por reconhecer** | a PME ou o cliente diz que pagou | §3.4 |
| **E — reconciliação a falhar** | `reconciliacao_a_falhar`: três voltas falhadas em 20 min | §3.5 |
| **F — pagamento sem aviso** | `pagamento_sem_aviso`: a reconciliação escreveu um pagamento cujo aviso não ficou tratado em 5 min | §3.6 |

O ramo C distingue-se dos outros por ter, quase sempre, causa nossa: uma rotação de chave
mal feita ([RB-K07](RB-K07-rotacao-de-segredos.md)) — a chave da API do ProxyPay **é** a
chave do HMAC.

## 2. Diagnóstico

As quatro consultas são de leitura e correm com o utilizador do contentor (atravessa a
RLS). Todas `verificado` contra uma base com as migrações até à 0039, a 2026-11-09
([`../evidencia/KAM-083.md`](../evidencia/KAM-083.md) §2); `não verificado` contra
produção, onde hoje devolvem vazio pelo §0.

```bash
# 1. Cobranças à espera, por tenant e facilitador, a mais antiga primeiro
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
    SELECT tenant_id, provider, estado, count(*) AS n, min(criado_at) AS mais_antiga
      FROM platform.payment_charges
     WHERE estado IN ('\''emitida'\'','\''aguarda_cliente'\'','\''pendente_confirmacao'\'')
     GROUP BY 1, 2, 3 ORDER BY mais_antiga"'
```

```bash
# 2. Callbacks nas últimas 24 h, por hora: quantos chegaram e quantos falharam a autenticação
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
    SELECT date_trunc('\''hour'\'', recebido_at) AS hora,
           count(*) FILTER (WHERE authn_ok IS FALSE) AS falhas_de_autenticacao,
           count(*) AS recebidos, max(recebido_at) AS ultimo
      FROM platform.payment_callbacks_inbox
     WHERE recebido_at > now() - interval '\''24 hours'\''
     GROUP BY 1 ORDER BY 1 DESC"'
```

```bash
# 3. Eventos de pagamento na DLQ (Sev1 pelo prefixo payment.)
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
    SELECT consumer, tipo, count(*) AS abertas, min(criado_at) AS mais_antiga
      FROM platform.events_dlq
     WHERE estado = '\''aberta'\'' AND tipo LIKE '\''payment.%'\''
     GROUP BY 1, 2"'
```

```bash
# 4. Reservas de stock que expiram nas próximas 2 h
docker exec kamba-prod-postgres-1 \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
    SELECT count(*) AS a_expirar_em_2h, min(expira_at) AS primeira
      FROM platform.stock_reservations
     WHERE estado = '\''ativa'\'' AND expira_at < now() + interval '\''2 hours'\''"'
```

**Do lado do facilitador:** o estado do serviço pelo canal técnico do facilitador (lista
de contactos, linha 3), e o estado do banco ou da EMIS se o facilitador apontar para lá.
A consulta directa (`GET /payments`) **não se faz à mão** a partir deste runbook: usa a
chave da API, que é segredo de plataforma, e não há ferramenta que a leia do cofre sem a
expor num terminal.

## 3. Mitigação

### 3.1 Ramo A — referências não se criam

1. Confirmar com o facilitador (canal técnico) que a falha é dele.
2. Entrar em **N4**: o cliente recebe «a referência segue em breve» e o pedido fica em
   fila — **quando houver** o fluxo; hoje o adaptador está desligado (§0).
3. Se a falha dura mais de 1 h em horário comercial, o Responsável de Produto decide se
   activa o **`ManualProvider`** para os *tenants* afectados. Os limites são por
   *tenant* (`manual_max_minor`, `manual_dupla_acima_minor`, `manual_daily_max_minor`,
   `manual_max_por_contacto_24h`); **sem valor, recusa** — não há «sem limite».

### 3.2 Ramo B — *callbacks* parados

1. Consulta 2 do §2: o `ultimo` é antigo e a consulta 1 tem cobranças `emitida`?
2. Separar «o facilitador não envia» de «nós não recebemos»: o *proxy* de entrada (`proxy-tls`) e o registo do `pay`,
   que serve a rota.
3. A reconciliação de 5 em 5 min recupera os pagamentos sem aviso, e cada um dá o `pagamento_sem_aviso`. Se ela também
   falhar (§3.5), resta a PME a conferir os pagamentos no painel do facilitador.

### 3.3 Ramo C — *callbacks* inválidos

0. O alerta não diz de que loja. Diz a consulta, de leitura (*não verificada* contra uma base):
   `SELECT account_id, count(*), max(recebido_at) FROM platform.payment_callbacks_inbox WHERE estado = 'hmac_invalido'
   AND recebido_at > now() - interval '2 hours' GROUP BY 1`. Uma só conta aponta para a chave dela; várias, para a nossa.
1. Houve rotação da chave do facilitador (`proxypay_api_key`) nas últimas horas? Se sim,
   é o [RB-K07](RB-K07-rotacao-de-segredos.md): a chave da API é a chave do HMAC, e o
   inventário diz que não há janela dupla **confirmada** do lado do ProxyPay (NÃO VERIFICADO, `E2` pergunta 10) — o reconciliador tem de estar activo durante
   a troca.
2. Se não houve rotação, é tentativa de forjar pagamentos: **[RB-K10](RB-K10-incidente-de-seguranca.md)**,
   classe P1 («pagamento forjado», `08` §10).

### 3.4 Ramo D — pagamento por reconhecer

1. **Nunca confirmar por imagem.** Um comprovativo enviado pelo cliente não é evento de
   pagamento; a base recusa confirmar sem `hmac`, `consulta` ou `manual`.
2. Confirmar no painel do facilitador que o pagamento existe, com a referência.
3. Confirmar pelo acto humano auditado — `platform.manual_confirmar(...)`, revisão 0032 —
   que é o único caminho manual, deixa linha no `audit_log` (`payment.manual_confirm`) e
   está sujeito à dupla confirmação acima do limite do *tenant*. É **decisão do
   Responsável de Produto**, uma a uma. `não verificado` neste runbook: a assinatura da
   função está no dicionário §3 e na revisão 0032.

### 3.5 Ramo E — a reconciliação falha

Uma volta falhada sozinha não é nada: a seguinte vem 5 min depois. Três em 20 min são cerca de 15 min em que um pagamento
sem aviso não se vê. O registo do `pay` diz a loja (`tenant_id`) e o motivo, no `outcome`:

| `outcome` | O que é | O que fazer |
|---|---|---|
| `pay_reconciliacao_conta_por_ler` | o facilitador não respondeu ou recusou a chave, **ou a nossa base falhou** a procurar a cobrança; o erro está no `reconciliacao_falhou` ao lado | erro da base: a base. Do facilitador, numa loja: a chave dela; em todas: §3.1 |
| `pay_reconciliacao_processamento_falhado` | o pagamento leu-se e não se escreveu | a base; o pagamento fica na fila do facilitador e volta |
| `pay_reconciliacao_pagamento_ilegivel` | um pagamento com uma forma nova | corrigir o adaptador; os outros da fila entram na mesma |
| `pay_reconciliacao_fila_bloqueada` | cem entradas por reconhecer tapam o resto | ver os órfãos (`pay_pagamento_orfao`) no painel do facilitador |

Sem nenhuma destas linhas, a volta nem as lojas leu: é a base.

**O alerta não vê uma volta pendurada.** Se a base não responder, em vez de recusar, a volta não termina e não se conta.

### 3.6 Ramo F — pagamento sem aviso

**O pagamento já está escrito: não o confirmar à mão.** O que falhou foi o aviso.

1. Ver se o aviso chegou, na consulta 2 do §2. Sem recebidos: §3.2. Com falhas de autenticação: §3.3.
2. Chegou e está em `erro` na `payment_callbacks_inbox`: procurar a causa no registo do `pay`, à hora do aviso.
3. Um pagamento com o valor errado também conta aqui: escreve-se como `divergente` e a cobrança não fica paga.

## 4. Critério de recuperação

- a consulta 1 do §2 deixa de ter cobranças `emitida` mais antigas do que a validade da
  referência;
- a consulta 2 mostra *callbacks* a chegar, com `falhas_de_autenticacao` a 0;
- a consulta 3 não tem DLQ de `payment.*` aberta;
- cada pagamento reconhecido à mão tem a sua linha `payment.manual_confirm` no `audit_log`.

## 5. Escalamento

Primário → secundário (15 min) → Arquitecto. De fora: o canal técnico do facilitador
(lista de contactos). Callbacks forjados → **RB-K10**.

## 6. Comunicação

**À PME — proposta, por aprovar pelo Responsável de Produto.** Por e-mail (envio manual
até o fornecedor de e-mail estar aprovado — ver RB-K01 §6).

> **Assunto:** KAMBÁ — pagamentos por referência com atraso
>
> Caro parceiro,
>
> Desde as {hora} (hora de Luanda) o serviço de pagamentos por referência está com
> falhas do lado do {facilitador}. Os pagamentos já feitos pelos seus clientes não se
> perdem: confirmamos cada um assim que o serviço voltar.
>
> Até lá, pedimos que **não entregue encomendas com base em fotografias de
> comprovativos** — confirme sempre o pagamento connosco antes.
>
> Voltamos a escrever quando estiver resolvido.
>
> Equipa KAMBÁ

## 7. Factos de terceiros

| Facto | Estado | Fonte |
|---|---|---|
| ProxyPay: o *callback* leva `X-Signature` = HMAC-SHA-256 da chave da API sobre o corpo bruto — a chave da API **é** a chave do HMAC | **CONFIRMADO** (`E2`, *webhooks* do RPS); nenhum adaptador nosso o exercita ainda | `docs/tecnica/04`; `ops/secrets-inventory.yaml`, `proxypay_api_key` |
| O facilitador tem *rate limit* (429); o valor | **NÃO VERIFICADO** | doc 09 §11 |
| A OPG do *express* expira a 30 min e o cliente tem 90 s para validar | **CONFIRMADO** | `E2` (OPG; páginas de produto do Express) |

---

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | O *stub* do KAM-080 passa a runbook no modelo comum (**KAM-083**): quatro ramos, quatro consultas à base verificadas, o N4 sem confirmação por imagem, o reconhecimento manual pelo único caminho auditado, e o texto à PME por aprovar. O §0 regista o que não existe (adaptador, reconciliador, rota) e que o catálogo aponta para este runbook uma métrica do Chatwoot | KAM-083 |
| 1.1 | Dezembro 2026 | **KAM-463**: três alertas activam este runbook, com os ramos E e F novos. O §0 deixa de dizer que não há adaptador, reconciliador nem rota: há, desligados. | Equipa KAMBÁ (redigido por agente) |
