"""O SQL da subscricao de eventos (KAM-038).

Em constantes e separado da logica pela razao do `consultas.py` do KAM-025: a
*suite* do *gate* 8 corre **estas** cadeias e nao copias delas. Os marcadores
sao `%s`, **posicionais**, e a ordem em que aparecem no texto e a ordem dos
argumentos — um parametro trocado aqui nao da erro, da a conversa de outra
pessoa.

## As duas escritas no `platform` que este ficheiro traz

O *lint* de arquitectura do *gate* 2 (`tools/lint_arch/tool_schema.py`) proibe
`INSERT`/`UPDATE`/`DELETE` contra o `platform` em modulos do AGR fora de `tls/`,
porque «a TLS e a unica via de leitura e escrita dos **agentes**» (§6.1,
ADR-015). A `events_dlq` entra na lista `ESCRITAS_DO_PLANO_DE_CONTROLO` daquele
modulo, e a entrada so e legitima porque as quatro condicoes dele valem:

1. **nenhum passo depende de saida de modelo nem de texto do cliente** — o que
   se escreve e o envelope que o `evt_emitir` construiu e um `erro` de lista
   fechada (`MOTIVOS_DA_DLQ`);
2. **e plano de controlo e nao dado de negocio** — uma entrada na DLQ diz que
   uma entrega parou, nao mexe em encomenda, preco nem contacto;
3. **o `tenant_id` esta na instrucao e ela corre dentro de `tenant_guard.tx`**,
   pelo que o isolamento continua a ser da base;
4. **o canon nomeia o AGR como dono da escrita**: o `consumo.py` do KAM-006
   escreve por extenso que «nao trata de retentativas nem de DLQ — isso e
   politica, e vive no trabalhador», e o trabalhador destas subscricoes e este
   servico.

A `events_consumed` **nao** precisa de entrada nenhuma: quem lhe escreve e o
`kamba_core.eventos.consumir` (KAM-006), que vive em `libs/` e nao em
`services/`, e o *lint* so varre `services/*/src/**`.
"""

from __future__ import annotations

#: Abre uma entrada na DLQ. Idempotente **entre as abertas**.
#:
#: O `ON CONFLICT ... WHERE estado = 'aberta' DO NOTHING` nao e optimizacao: e
#: o alvo do indice parcial `events_dlq_aberta_uq` da revisao `0005`, e a
#: razao esta escrita la por extenso — com a unicidade inteira, um ciclo novo
#: depois de uma resolucao nao escrevia nada e ficava uma DLQ a zero sobre um
#: efeito por aplicar. **O alvo esta nomeado**: um `DO NOTHING` sem alvo
#: engolia um conflito em qualquer outro indice que a tabela venha a ter.
#:
#: O `envelope` vai como texto com `::jsonb`: o `pg8000` nao tem adaptador para
#: `dict` e um `str` sem o molde chega como `text`, que a coluna recusa.
#:
#: Parametros: `consumer`, `event_id`, `tipo`, `versao`, `tenant_id`,
#: `envelope`, `erro`, `tentativas`, `ultima_falha`,
#: `ultima_falha_classe` (KAM-456; `None` fora de `tentativas_esgotadas`).
SQL_ABRIR_DLQ = """
  INSERT INTO platform.events_dlq
    (consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas,
     ultima_falha, ultima_falha_classe)
  VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
      ON CONFLICT (consumer, event_id) WHERE estado = 'aberta' DO NOTHING
"""

#: A conversa de um contacto, com o modo e se ha *handoff* a espera.
#:
#: Uma linha ou nenhuma, e **nenhuma nao e «esta em `bot`»** — e a mesma regra
#: do `SQL_PALAVRA_DA_CONVERSA` do KAM-025, e pela mesma razao: zero linhas quer
#: dizer que a conversa nao existe, foi apagada, ou que o contexto de RLS e de
#: outro *tenant*. Nas tres, o evento nao acorda nada; e e assim que um envelope
#: com `tenant_id` forjado fica sem efeito (criterio 4), porque o contexto vem
#: do envelope validado e so ve as conversas desse *tenant*.
#:
#: **O `tenant_id` esta no predicado alem da RLS**, pela razao do KAM-015 e do
#: KAM-018: repeti-lo torna a consulta correcta mesmo corrida sem contexto —
#: devolve zero linhas em vez da conversa de outro.
#:
#: **Porque e que ha um `ORDER BY`**: a `conversations` e
#: `UNIQUE (tenant_id, contact_id, channel_id)` (revisao `0009`), pelo que o
#: mesmo contacto em dois canais do mesmo *tenant* tem **duas** conversas, e um
#: evento traz `contact_id` e nao `channel_id` (o *payload* nunca traz canal:
#: §7.1). Escolhe-se a de entrada mais recente, que e a unica com janela
#: possivelmente aberta — a janela e `last_inbound_at + 24 h` (§3.14). O
#: desempate pelo `id` existe para que a escolha seja **deterministica**: sem
#: ele, duas conversas sem entrada nenhuma davam linhas diferentes em execucoes
#: diferentes, e a repeticao de uma entrega notificava outra conversa.
#:
#: **Sao dois parametros e nao quatro**, ao contrario do
#: `SQL_PALAVRA_DA_CONVERSA` do KAM-025: ali o `EXISTS` recebia o par outra vez
#: porque a conversa era conhecida pelo `id`; aqui ela e **procurada** pelo
#: contacto, pelo que o `EXISTS` se correlaciona com as colunas de `c` e nao ha
#: segundo par para passar. Repeti-lo era passar o `conversation_id` que ainda
#: nao se sabe.
#:
#: Parametros: o `tenant_id` e o `contact_id`.
#:
#: **KAM-361: a `resposta_por_entregar`.** Uma resposta de WhatsApp desta conversa
#: que o `outbound` ainda nao entregou (`entregue_at` nulo), com menos de
#: `TECTO_DA_ESPERA_S` de idade no relogio da base. E o que faz a referencia de
#: pagamento esperar pela mensagem do turno que criou a encomenda: a fila do
#: `outbound` nao garante a ordem de duas respostas da mesma conversa (medido em
#: staging a 2026-12-16: emitidas por ordem, entregues trocadas). O tecto existe
#: para que uma resposta que nunca sai (recusada, sem credencial) nao prenda a
#: referencia ate a DLQ.
#:
#: **KAM-680: uma resposta que o `outbound` ja deu por tratada nao prende nada**, mesmo sem
#: `entregue_at`: a Meta recusou-a, o guarda calou-a ou a janela fechou. O recibo em
#: `events_consumed` nasce na transaccao do desfecho, e enquanto houver um reenvio por fazer nao existe.
#: A segunda condicao sobre o `ocorrido_em` e a que usa o indice do arquivo: a primeira sozinha varria a loja inteira.
#:
#: **KAM-406: a `janela_fechada`**, com a margem da `MARGEM_DA_JANELA` do `pela_resposta.py`.
TECTO_DA_ESPERA_S = 120  # *proposta*: cobre ate ao 4.o degrau da escada (§6.4)

#: KAM-482. O contacto que ficou, quando o do evento se fundiu noutro: a conversa e as mensagens
#: passaram para ele, e a encomenda continua a dizer o antigo. Ate oito passos, como na `0071`.
SQL_CONTACTO_VIGENTE = """
  WITH RECURSIVE cadeia(contacto, passos) AS (
    SELECT %s::uuid, 0
    UNION ALL
    SELECT k.merged_into, c.passos + 1
      FROM cadeia c
      JOIN platform.contacts k ON k.tenant_id = %s AND k.contact_id = c.contacto
     WHERE k.merged_into IS NOT NULL AND c.passos < 8)
  SELECT contacto::text FROM cadeia ORDER BY passos DESC LIMIT 1
"""

SQL_CONVERSA_DO_CONTACTO = f"""
  SELECT c.id::text AS conversa,
         c.mode AS modo,
         EXISTS (
           SELECT 1
             FROM platform.handoffs h
            WHERE h.tenant_id = c.tenant_id
              AND h.conversation_id = c.id
              AND h.status = 'waiting'
         ) AS handoff_a_espera,
         EXISTS (
           SELECT 1
             FROM platform.agent_replies r
            WHERE r.tenant_id = c.tenant_id
              AND r.conversation_id = c.id
              AND r.canal = 'whatsapp'
              AND r.entregue_at IS NULL
              AND r.criado_at > now() - make_interval(secs => {TECTO_DA_ESPERA_S})
              AND NOT EXISTS (
                SELECT 1
                  FROM platform.events_log l
                  JOIN platform.events_consumed e ON e.consumer = 'outbound' AND e.event_id = l.event_id
                 WHERE l.tenant_id = r.tenant_id
                   AND l.ocorrido_em >= r.criado_at
                   AND l.ocorrido_em > now() - make_interval(secs => {TECTO_DA_ESPERA_S})
                   AND l.tipo = 'agent.replied'
                   AND l.agregado_id = c.id::text
                   AND l.envelope->'payload'->>'reply_id' = r.reply_id::text
              )
         ) AS resposta_por_entregar,
         coalesce(c.window_expires_at <= now() + interval '5 minutes', true) AS janela_fechada
    FROM platform.conversations c
   WHERE c.tenant_id = %s
     AND c.contact_id = %s
   ORDER BY (c.id = %s::uuid) DESC NULLS LAST, c.last_inbound_at DESC NULLS LAST, c.id
   LIMIT 1
"""
