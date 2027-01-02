"""O dinheiro pago e por entregar tem um limite por loja (KAM-676).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O tecto de uma loja e por encomenda e por dia. Nada limitava o que os clientes ja pagaram e ainda nao receberam, que e o que
perdem se ela desaparecer. E o «nao recebi» da `0231` ficava escrito sem chegar a uma pessoa da KAMBA.

## O que muda

```text
trust_level.por_entregar_max_minor     o limite da loja. Nulo, a regra esta desligada e nenhuma compra se recusa por ela
por_entregar(excepto)                  quanto esta preso, quanto esta por pagar, quem diz que nao recebeu, e se a loja parou
por_entregar_cabe(v, excepto, c, t)   uma encomenda paga antes cabe? Com `t`, tranca a loja ate ao fim da transaccao
payment_charge_dentro_do_tecto         com o limite: pagar ao receber passa, e pagar antes tem de caber
order_deliveries_nao_recebeu           um «nao recebi» abre um caso na `review_case`, um por encomenda paga
v_casos_por_ver, breakglass_ler,
revisao_caso_responder, gestao_decidir a especie `nao_recebeu`, com duas respostas: a loja entregou, ou nao entregou
```

**O «nao recebi» chega a KAMBA mesmo com o limite desligado.** Nao depende do limite, e sim de a pergunta estar ligada
(`COM_PERGUNTA_SE_RECEBEU`, KAM-675): quem pagou e nao recebeu tem de ter alguem que o veja. Desligado, nada se recusa nem para.

**O interruptor e a coluna.** Escreve-a o recalculo diario da confianca, e quem cobra segue o que la esta.

## O que conta

Por encomenda, e sempre o total dela:

* por pagar, com o meio de quem paga antes: conta como reserva, para que duas ao mesmo tempo nao passem as duas;
* paga, a caminho ou com a entrega falhada: conta;
* entregue: deixa de contar quando o cliente diz que recebeu, ou **tres dias** depois sem resposta (*proposta*). Um «nao
  recebi» conta ate ele dizer que recebeu, o dinheiro voltar, ou uma pessoa da KAMBA dizer que a loja entregou;
* em disputa ou por reembolsar: conta ate se devolver;
* dinheiro que entrou a mais ou depois do cancelamento: conta ate se decidir.

Quem paga ao receber so conta com um «nao recebi» depois de pagar, uma disputa ou um reembolso: antes disso nao arriscou nada.

**A loja para de receber antes** com dois «nao recebi» de pessoas diferentes por decidir (*proposta*). Um que a KAMBA confirmou
continua a contar ate o dinheiro voltar.

## O `downgrade`

**Recusa** com casos destes por responder: a versao anterior mostra-os sem comando, e ninguem os fechava.
"""

from __future__ import annotations

from alembic import op

revision = "0234"
down_revision = "0233"
branch_labels = None
depends_on = None
# So acrescenta, e a coluna nasce nula: sem ela, o *trigger* decide como antes.
fase = "expand"

NIVEL = "platform.trust_level"
LIDO = "platform.por_entregar(uuid)"
CABE = "platform.por_entregar_cabe(bigint, uuid, uuid, boolean)"
ABRIR = "platform.order_deliveries_nao_recebeu()"
CASO = "platform.caso_do_nao_recebi(uuid)"
ESPECIE = "platform.especie_do_nao_recebi(uuid, text)"
COBRANCA = "platform.payment_charge_dentro_do_tecto()"
AUDITAR = "platform.trust_level_auditar()"
LER = "platform.breakglass_ler(text, text)"
RESPONDER = "platform.revisao_caso_responder(uuid, text, text, text, text)"
DECIDIR = "platform.gestao_decidir(text, text, bytea, bytea, bytea, bytea)"
VISTA = "platform.v_casos_por_ver"
ASSINADO = "platform.gestao_com_vista(text)"
PAY = "kamba_pay_encomendas"

#: O motivo do caso. Com o id da encomenda, e um por encomenda.
CODIGO = "nao_recebeu:"

#: O que se troca em cada funcao: o que la esta, e o `_NOVO`. O `downgrade` faz as mesmas ao contrario.
AUDITADO = "NEW.motivo || chr(31) || NEW.versao_config,"
AUDITADO_NOVO = "NEW.motivo || chr(31) || NEW.versao_config || coalesce(chr(31) || NEW.por_entregar_max_minor::text, ''),"
VARIAVEL = "          v_total bigint;\n"
VARIAVEL_NOVO = "          v_total bigint;\n          v_limite bigint;\n"
LER_O_NIVEL = "SELECT t.tecto_pedido_minor INTO v_tecto"
LER_O_NIVEL_NOVO = "SELECT t.tecto_pedido_minor, t.por_entregar_max_minor INTO v_tecto, v_limite"
LER_O_TOTAL = "          SELECT o.total_minor INTO v_total"
LER_O_TOTAL_NOVO = """          -- KAM-676: quem paga ao receber nao arrisca nada, e com o limite ligado o tecto e so de quem paga antes.
          IF v_limite IS NOT NULL AND NEW.metodo = 'cod' THEN
            RETURN NEW;
          END IF;
          SELECT o.total_minor INTO v_total"""
FIM_DA_COBRANCA = "          RETURN NEW;\n        END;"
FIM_DA_COBRANCA_NOVO = """          -- Dois `IF`: numa so condicao, a base pedia o EXECUTE da funcao a quem cobra mesmo com a regra desligada.
          IF v_limite IS NOT NULL AND v_total IS NOT NULL THEN
            IF platform.por_entregar_cabe(greatest(v_total, NEW.amount_minor), NEW.order_id, NULL, true) <> 'cabe' THEN
              RAISE EXCEPTION 'cobranca recusada: acima do que a loja pode ter pago e por entregar (KAM-676)'
                USING ERRCODE = 'check_violation';
            END IF;
          END IF;
          RETURN NEW;
        END;"""
CASO_LIDO = "THEN platform.caso_da_conta(r.caso_id) END))"
CASO_LIDO_NOVO = (
    "THEN platform.caso_da_conta(r.caso_id) END,\n"
    "                       'entrega', CASE WHEN r.especie = 'nao_recebeu' THEN platform.caso_do_nao_recebi(r.caso_id) END))"
)
CASOS_LIDOS = "AND (r.especie <> 'por_aplicar' OR r.parado);"
CASOS_LIDOS_NOVO = "AND (r.especie <> 'por_aplicar' OR r.parado) AND r.especie <> 'recebeu_depois';"
RESPOSTAS = "'suspender', 'levantar') THEN\n            RAISE"
RESPOSTAS_NOVO = "'suspender', 'levantar', 'loja_entregou', 'nao_entregou') THEN\n            RAISE"
PARES = "('conta_confirmada', 'nao_suspender')) THEN"
PARES_NOVO = (
    "('conta_confirmada', 'nao_suspender'),\n"
    "                  ('nao_recebeu', 'loja_entregou'), ('nao_recebeu', 'nao_entregou')) THEN"
)
REJEITAR = "p_resposta IN ('manter', 'suspender') THEN 'rejeitar'"
REJEITAR_NOVO = "p_resposta IN ('manter', 'suspender', 'nao_entregou') THEN 'rejeitar'"
DESFECHO = "WHEN 'suspender' THEN 'loja_a_suspender' ELSE"
DESFECHO_NOVO = (
    "WHEN 'suspender' THEN 'loja_a_suspender'\n"
    "                                 WHEN 'loja_entregou' THEN 'entrega_aceite' WHEN 'nao_entregou' THEN 'entrega_por_provar' ELSE"
)
# O que a loja tem por entregar muda com as outras encomendas dela, e nao com este caso: nao invalida o que se assinou.
FORA_DO_ASSINADO = "ELSE (linha - ARRAY['segundos', 'ultima', 'limitada_ha', 'idades'])::text END"
FORA_DO_ASSINADO_NOVO = "ELSE ((linha - ARRAY['segundos', 'ultima', 'limitada_ha', 'idades']) #- '{entrega,loja}')::text END"
LISTA = "('repetir-loja', 'por-nascer'),"
LISTA_NOVO = "('loja-entregou', 'casos'), ('nao-entregou', 'casos'), ('repetir-loja', 'por-nascer'),"
RESPOSTA_DA_PAGINA = "WHEN 'levantar-suspensao' THEN 'levantar' ELSE 'visto' END"
RESPOSTA_DA_PAGINA_NOVO = (
    "WHEN 'levantar-suspensao' THEN 'levantar'\n"
    "                                          WHEN 'loja-entregou' THEN 'loja_entregou' WHEN 'nao-entregou' THEN 'nao_entregou' ELSE 'visto' END"
)

#: Os dois da `0181`, para a vista por extenso.
EM_VIGOR = """(s.passo = 'suspensao' AND s.recurso_de IS NULL AND NOT EXISTS (
                            SELECT 1 FROM platform.ts_sanction d WHERE d.tenant_id = s.tenant_id AND d.recurso_de = s.id
                               AND d.recurso_estado = 'provido'))"""
NOUTRA_LISTA = """(
              (r.onboarding_id IS NOT NULL AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                 AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'recurso_aberto'))
              OR (r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise') AND (
                    (r.tipo = 'catalogo' AND EXISTS (SELECT 1 FROM platform.v_nomes_por_rever n WHERE n.caso_id = r.id))
                 OR (r.tipo = 'saga' AND starts_with(r.motivo_codigo, 'saga:'))
                 OR (r.tipo = 'trust' AND EXISTS (SELECT 1 FROM platform.v_limitacoes_por_decidir l WHERE l.caso_id = r.id))
                 OR (r.tipo = 'recurso' AND EXISTS (
                      SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.passo = 'limitacao'
                        AND r.motivo_codigo = 'sancao:' || s.id::text)))))"""


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca um trecho no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION '{funcao}: o corpo nao e o que a {revision} espera';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def _vista(especie: str, sem_prazo: str) -> None:
    """A da `0181`, por extenso: muda a especie que fica no fim, e as que nao tem prazo."""
    # `numero_preso` e `loja_suspensa` ja tiveram resposta e continuam a vista: sao o unico sitio de onde se desfazem.
    # `por_aplicar` conta desde a resposta: o lote reescreve o `efeito_pendente_at` a cada tentativa que falha.
    op.execute(
        f"""
        CREATE OR REPLACE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT x.tenant_id, x.caso_id, x.tipo, x.caso_estado, x.especie, x.causa, x.desde, x.versao,
               CASE WHEN x.especie IN ('por_aplicar', 'continua_parada') THEN x.desde < now() - interval '1 hour'
                    WHEN x.especie IN ('numero_preso', 'loja_suspensa', 'adormecido'{sem_prazo}) THEN false
                    WHEN x.caso_estado = 'em_triagem_automatica' THEN x.desde < now() - interval '1 hour'
                    ELSE x.sla_alerta_at < now() END AS parado
          FROM (
            SELECT r.tenant_id, r.id AS caso_id, r.tipo, r.estado AS caso_estado, r.sla_alerta_at,
                   md5(coalesce(r.motivo_interno, '') || chr(31) || r.evidencias::text) AS versao,
                   CASE WHEN r.estado IN ('decidido', 'decidido_final') THEN
                          coalesce((SELECT max(l.em) FROM platform.review_decision_log l WHERE l.case_id = r.id), r.criado_at)
                        ELSE r.criado_at END AS desde,
                   CASE
                     WHEN r.estado IN ('decidido', 'decidido_final') AND r.tipo = 'trust' AND r.efeito_pendente_at IS NOT NULL
                       THEN 'por_aplicar'
                     WHEN r.estado IN ('decidido', 'decidido_final') THEN
                       CASE WHEN r.tipo <> 'trust' THEN 'numero_preso'
                            WHEN EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND {EM_VIGOR}
                                                                               AND s.case_id = r.id) THEN 'loja_suspensa'
                            ELSE 'continua_parada' END
                     WHEN r.estado NOT IN ('em_triagem_automatica', 'aberto', 'em_analise') THEN 'outro'
                     WHEN r.tipo = 'es_falhado' AND (r.motivo_codigo = 'es_falhado' OR starts_with(r.motivo_codigo, 'es_falhado:'))
                       THEN 'numero_divergente'
                     WHEN r.tipo IN ('es_falhado', 'saga') AND starts_with(r.motivo_codigo, 'smoke:') THEN 'teste_falhado'
                     WHEN r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:conta.') THEN 'conta_por_confirmar'
                     WHEN r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:conta_confirmada.')
                       THEN 'conta_confirmada'
                     WHEN (r.tipo = 'catalogo' AND starts_with(r.motivo_codigo, 'nome:'))
                       OR (r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_limitacao:entregas.')) THEN 'adormecido'
                     ELSE {especie} END AS especie,
                   CASE WHEN starts_with(r.motivo_codigo, 'smoke:') THEN split_part(split_part(r.motivo_codigo, ':', 2), '.', 1)
                        WHEN starts_with(r.motivo_codigo, 'sancao_suspensao:conta') THEN r.motivo_interno
                        ELSE split_part(r.motivo_codigo, ':', 1) END AS causa
              FROM platform.review_case r
             WHERE (r.estado NOT IN ('decidido', 'decidido_final') AND NOT {NOUTRA_LISTA})
                OR (r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:')
                    AND r.estado IN ('decidido', 'decidido_final')
                    AND (r.efeito_pendente_at IS NOT NULL OR EXISTS (
                         SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.case_id = r.id AND {EM_VIGOR})
                      -- Levantada, e a loja parada na mesma: ja estava restrita quando a suspenderam, e nada a devolve sozinha.
                      OR (r.estado = 'decidido_final'
                          AND EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.case_id = r.id)
                          AND EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = r.tenant_id AND t.estado = 'suspenso')
                          AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND {EM_VIGOR})
                          AND r.id = (SELECT s.case_id FROM platform.ts_sanction s
                                       WHERE s.tenant_id = r.tenant_id AND s.passo = 'suspensao' AND s.recurso_de IS NULL
                                       ORDER BY s.em DESC, s.id DESC LIMIT 1)
                          AND (SELECT l.motivo = 'decisao_ts' AND l.de <> 'ativo' FROM platform.tenant_state_log l
                                WHERE l.tenant_id = r.tenant_id AND l.para = 'suspenso' ORDER BY l.em DESC LIMIT 1))))
                -- So o caso desta prisao: um mais antigo, ja decidido, e de outra tentativa.
                OR (r.tipo = 'es_falhado' AND r.estado = 'decidido'
                    AND (r.motivo_codigo = 'es_falhado' OR starts_with(r.motivo_codigo, 'es_falhado:'))
                    AND EXISTS (SELECT 1 FROM platform.onboarding_guia g
                                 WHERE g.onboarding_id = r.onboarding_id AND g.tenant_id = r.tenant_id
                                   AND g.estado = 'falhado' AND g.motivo = 'numero_divergente'
                                   AND r.criado_at >= coalesce(g.numero_ligado_at, '-infinity'::timestamptz))
                    AND NOT EXISTS (SELECT 1 FROM platform.review_case n
                                     WHERE n.onboarding_id = r.onboarding_id AND n.tipo = 'es_falhado'
                                       AND (n.motivo_codigo = 'es_falhado' OR starts_with(n.motivo_codigo, 'es_falhado:'))
                                       AND n.criado_at > r.criado_at))
          ) x
        """
    )


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {NIVEL} ADD COLUMN por_entregar_max_minor bigint "
        "CONSTRAINT trust_level_por_entregar_max_minor_ck CHECK (por_entregar_max_minor >= tecto_pedido_minor)"
    )
    op.execute(
        f"COMMENT ON COLUMN {NIVEL}.por_entregar_max_minor IS "
        "'Quanto podem os clientes desta loja ter pago e ainda nao recebido, em unidade menor (KAM-676). Nulo com a regra "
        "desligada. Escreve-o o recalculo da confianca.'"
    )
    op.execute(f"GRANT UPDATE (por_entregar_max_minor) ON {NIVEL} TO kamba_batch")
    op.execute(f"GRANT SELECT (por_entregar_max_minor) ON {NIVEL} TO kamba_app, {PAY}")
    # As entregues ha pouco leem-se em cada compra, com a loja trancada.
    op.execute(
        "CREATE INDEX orders_mirror_entregue_idx ON platform.orders_mirror (tenant_id, entregue_at) WHERE estado = 'entregue'"
    )
    _por_entregar()
    _caso()
    _vista("platform.especie_do_nao_recebi(r.tenant_id, r.motivo_codigo)", ", 'recebeu_depois'")
    _trocar(AUDITAR, AUDITADO, AUDITADO_NOVO)
    _trocar(COBRANCA, VARIAVEL, VARIAVEL_NOVO)
    _trocar(COBRANCA, LER_O_NIVEL, LER_O_NIVEL_NOVO)
    _trocar(COBRANCA, LER_O_TOTAL, LER_O_TOTAL_NOVO)
    _trocar(COBRANCA, FIM_DA_COBRANCA, FIM_DA_COBRANCA_NOVO)
    _trocar(LER, CASO_LIDO, CASO_LIDO_NOVO)
    _trocar(LER, CASOS_LIDOS, CASOS_LIDOS_NOVO)
    _trocar(RESPONDER, RESPOSTAS, RESPOSTAS_NOVO)
    _trocar(RESPONDER, PARES, PARES_NOVO)
    _trocar(RESPONDER, REJEITAR, REJEITAR_NOVO)
    _trocar(RESPONDER, DESFECHO, DESFECHO_NOVO)
    _trocar(ASSINADO, FORA_DO_ASSINADO, FORA_DO_ASSINADO_NOVO)
    _trocar(DECIDIR, LISTA, LISTA_NOVO)
    _trocar(DECIDIR, RESPOSTA_DA_PAGINA, RESPOSTA_DA_PAGINA_NOVO)


def _por_entregar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.por_entregar(p_excepto uuid)
        RETURNS TABLE (limite_minor bigint, preso_minor bigint, por_pagar_minor bigint, parado boolean, nao_recebidas jsonb)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          WITH loja AS (
            SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid AS id
          ), encomendas AS (
            SELECT o.* FROM loja l JOIN platform.orders_mirror o ON o.tenant_id = l.id
             WHERE o.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao', 'paga', 'em_entrega', 'entrega_falhada',
                                'em_disputa', 'reembolso_pendente')
            UNION ALL
            SELECT o.* FROM loja l JOIN platform.orders_mirror o ON o.tenant_id = l.id
             WHERE o.estado = 'entregue' AND o.entregue_at > now() - interval '3 days'
            UNION ALL
            SELECT o.* FROM loja l JOIN platform.order_deliveries d ON d.tenant_id = l.id AND d.recebeu IS FALSE
              JOIN platform.orders_mirror o ON o.tenant_id = d.tenant_id AND o.id = d.order_id
             WHERE o.estado = 'entregue' AND o.entregue_at <= now() - interval '3 days'
          ), lidas AS (
            SELECT o.id, o.numero_publico, o.total_minor, o.estado, o.entrega_confirmada_por, d.recebeu, o.paga_at,
                   -- De uma ja paga vale como se pagou, e nao o meio que la ficou: quem muda para numerario ainda pode pagar a
                   -- referencia que tinha, e esse dinheiro entrou antes da entrega.
                   coalesce((SELECT c.metodo = 'cod' FROM platform.payment_charges c
                              WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id AND c.estado = 'paga'
                                AND o.paga_at IS NOT NULL ORDER BY c.tentativa DESC LIMIT 1),
                            starts_with(o.meio_pagamento, 'numerario_'),
                            (SELECT c.metodo = 'cod' FROM platform.payment_charges c
                              WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id ORDER BY c.tentativa DESC LIMIT 1),
                            false) AS ao_receber,
                   EXISTS (SELECT 1 FROM platform.review_case r
                             JOIN platform.review_decision_log l ON l.case_id = r.id AND l.tenant_id = r.tenant_id AND l.decisao = 'aprovar'
                            WHERE r.tenant_id = o.tenant_id AND r.tipo = 'trust' AND r.motivo_codigo = '{CODIGO}' || o.id::text) AS provou
              FROM encomendas o
              LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
             WHERE o.id IS DISTINCT FROM p_excepto
          ), contadas AS (
            SELECT x.numero_publico, x.total_minor,
                   CASE
                     WHEN x.estado IN ('em_disputa', 'reembolso_pendente') THEN 'preso'
                     WHEN x.estado = 'entregue' THEN
                       CASE WHEN x.recebeu IS FALSE AND NOT x.provou AND x.paga_at IS NOT NULL THEN 'nao_recebeu'
                            WHEN x.recebeu IS NULL AND NOT x.ao_receber AND x.entrega_confirmada_por IS DISTINCT FROM 'cliente' THEN 'preso' END
                     WHEN x.ao_receber THEN NULL
                     WHEN x.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao') THEN 'por_pagar'
                     ELSE 'preso' END AS como
              FROM lidas x
          ), a_mais AS (
            SELECT coalesce(sum(f.valor_minor), 0) AS minor FROM loja l JOIN platform.refund_cases f ON f.tenant_id = l.id
             WHERE f.estado IN ('aberto', 'a_executar_pela_pme') AND f.motivo IN ('pagamento_duplicado', 'pagamento_apos_cancelamento')
          ), queixas AS (
            -- De quem diz que nao recebeu e a KAMBA ainda nao respondeu, ou ja confirmou e o dinheiro nao voltou. Conta-se pelo
            -- caso, e nao pela entrega: corrigir a entrega apaga a resposta, e nao o caso.
            SELECT DISTINCT (
                     WITH RECURSIVE cadeia(contacto, passos) AS (
                       SELECT o.contact_id, 0
                       UNION ALL
                       SELECT k.merged_into, c.passos + 1 FROM cadeia c JOIN platform.contacts k ON k.contact_id = c.contacto
                        WHERE k.merged_into IS NOT NULL AND c.passos < 8)
                     SELECT c.contacto FROM cadeia c ORDER BY c.passos DESC LIMIT 1) AS contacto
              FROM loja l
              JOIN platform.review_case r ON r.tenant_id = l.id AND r.tipo = 'trust' AND starts_with(r.motivo_codigo, '{CODIGO}')
              JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id::text = split_part(r.motivo_codigo, ':', 2)
              LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
             WHERE d.recebeu IS NOT TRUE
               AND NOT EXISTS (SELECT 1 FROM platform.review_decision_log g WHERE g.case_id = r.id AND g.tenant_id = r.tenant_id
                                  AND (g.decisao = 'aprovar' OR o.estado = 'reembolsada'))
          )
          SELECT (SELECT t.por_entregar_max_minor FROM loja l JOIN platform.trust_level t ON t.tenant_id = l.id),
                 (coalesce(sum(c.total_minor) FILTER (WHERE c.como IN ('preso', 'nao_recebeu')), 0) + (SELECT a.minor FROM a_mais a))::bigint,
                 coalesce(sum(c.total_minor) FILTER (WHERE c.como = 'por_pagar'), 0)::bigint,
                 (SELECT count(*) >= 2 FROM queixas),
                 coalesce(jsonb_agg(jsonb_build_object('numero', c.numero_publico, 'minor', c.total_minor) ORDER BY c.numero_publico)
                            FILTER (WHERE c.como = 'nao_recebeu'), '[]'::jsonb)
            FROM contadas c
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LIDO} IS "
        "'Quanto os clientes da loja do contexto ja pagaram e nao receberam, e se ela pode continuar a receber antes de entregar "
        "(KAM-676), sem contar a encomenda dada. SECURITY DEFINER porque o PAY e o COM nao leem os casos da KAMBA; so diz o "
        "resultado.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.por_entregar_cabe(p_minor bigint, p_excepto uuid, p_contacto uuid, p_trancar boolean)
        RETURNS text
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja  uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
          v_tecto bigint;
          v_lido  record;
          v_quem  uuid;
        BEGIN
          -- Antes de ler: quem espera aqui ve a encomenda que a outra transaccao escreveu. Pede READ COMMITTED.
          IF p_trancar AND v_loja IS NOT NULL THEN
            PERFORM pg_advisory_xact_lock(hashtextextended('platform.por_entregar:' || v_loja::text, 0));
          END IF;
          SELECT t.tecto_pedido_minor INTO v_tecto FROM platform.trust_level t WHERE t.tenant_id = v_loja;
          IF v_tecto IS NULL OR p_minor IS NULL THEN
            RETURN 'sem_nivel';
          ELSIF p_minor > v_tecto THEN
            RETURN 'acima_do_tecto';
          END IF;
          SELECT * INTO v_lido FROM platform.por_entregar(p_excepto);
          IF v_lido.limite_minor IS NULL THEN
            RETURN 'cabe';
          END IF;
          -- Por pagar, cada cliente ocupa ate ao valor de uma encomenda: senao um so enchia a loja sem pagar nada.
          v_quem := coalesce(p_contacto, (SELECT o.contact_id FROM platform.orders_mirror o WHERE o.tenant_id = v_loja AND o.id = p_excepto));
          RETURN CASE WHEN v_lido.parado THEN 'parado'
                      WHEN p_minor + (SELECT coalesce(sum(o.total_minor), 0) FROM platform.orders_mirror o
                                       WHERE o.tenant_id = v_loja AND o.contact_id = v_quem AND o.id IS DISTINCT FROM p_excepto
                                         AND o.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao')
                                         AND starts_with(o.meio_pagamento, 'numerario_') IS NOT TRUE) > v_tecto THEN 'acima_do_cliente'
                      WHEN v_lido.preso_minor + v_lido.por_pagar_minor + p_minor > v_lido.limite_minor THEN 'acima_do_limite'
                      ELSE 'cabe' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CABE} IS "
        "'Uma encomenda paga antes de receber, deste valor, cabe no que a loja do contexto pode ter pago e por entregar (KAM-676)? "
        "Diz cabe, ou porque nao. Por pagar, cada cliente ocupa ate ao valor de uma encomenda. SECURITY DEFINER como a por_entregar.'"
    )
    for funcao in (LIDO, CABE):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LIDO} TO kamba_app")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CABE} TO kamba_app, {PAY}")


def _caso() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.order_deliveries_nao_recebeu() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_encomenda uuid;
        BEGIN
          IF TG_TABLE_NAME = 'orders_mirror' THEN
            -- O dinheiro registou-se depois da queixa: o valor fica preso, e alguem tem de o decidir.
            IF NOT EXISTS (SELECT 1 FROM platform.order_deliveries d
                            WHERE d.tenant_id = NEW.tenant_id AND d.order_id = NEW.id AND d.recebeu IS FALSE) THEN
              RETURN NULL;
            END IF;
            v_encomenda := NEW.id;
          ELSE
            v_encomenda := NEW.order_id;
          END IF;
          -- Sem pagamento registado nao ha dinheiro do cliente em jogo: trata-o a loja, com a conversa que a resposta lhe passa.
          -- So se a encomenda se ve por pagar: sem a loja no contexto nao se ve nada, e o INSERT falha em vez de se calar.
          IF EXISTS (SELECT 1 FROM platform.orders_mirror o
                      WHERE o.tenant_id = NEW.tenant_id AND o.id = v_encomenda AND o.paga_at IS NULL) THEN
            RETURN NULL;
          END IF;
          -- Os prazos sao de quem o poe a frente das pessoas, na volta seguinte do lote (`drenarTriagem`).
          -- shortcut: um caso por encomenda. Uma segunda queixa depois de uma pessoa responder nao o reabre; muda-se com o
          -- primeiro caso disso no Piloto.
          INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico,
                                            evidencias, estado, prioridade, sla_alerta_at, sla_due_at)
          VALUES ('trust', NEW.tenant_id, '{CODIGO}' || v_encomenda::text, 'um cliente diz que nao recebeu a encomenda',
                  'nao_foi_possivel_validar',
                  jsonb_build_array(jsonb_build_object('tipo', 'order', 'ref', v_encomenda::text)),
                  'em_triagem_automatica', 3, now(), now())
          ON CONFLICT ON CONSTRAINT review_case_abertura_uq DO NOTHING;
          RETURN NULL;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS "
        "'Um cliente disse que nao recebeu: abre um caso para uma pessoa da KAMBA (KAM-676). SECURITY DEFINER porque o kamba_app "
        "nao escreve na review_case.'"
    )
    op.execute(
        "CREATE TRIGGER order_deliveries_nao_recebeu AFTER UPDATE OF recebeu ON platform.order_deliveries "
        "FOR EACH ROW WHEN (NEW.recebeu IS FALSE AND OLD.recebeu IS DISTINCT FROM NEW.recebeu) "
        f"EXECUTE FUNCTION {ABRIR}"
    )
    op.execute(
        "CREATE TRIGGER orders_mirror_paga_sem_receber AFTER UPDATE OF paga_at ON platform.orders_mirror "
        "FOR EACH ROW WHEN (OLD.paga_at IS NULL AND NEW.paga_at IS NOT NULL) "
        f"EXECUTE FUNCTION {ABRIR}"
    )
    # Como os outros da encomenda: tambem dispara em modo de replica.
    op.execute("ALTER TABLE platform.orders_mirror ENABLE ALWAYS TRIGGER orders_mirror_paga_sem_receber")
    op.execute(
        """
        CREATE FUNCTION platform.caso_do_nao_recebi(p_caso uuid) RETURNS jsonb
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, platform AS $func$
          SELECT jsonb_build_object(
                   'numero', o.numero_publico, 'minor', o.total_minor, 'estado', o.estado, 'paga_em', o.paga_at,
                   'entregue_em', o.entregue_at, 'respondeu_em', d.respondeu_at,
                   'loja', (SELECT jsonb_build_object('preso', p.preso_minor, 'limite', p.limite_minor, 'parada', p.parado)
                              FROM platform.por_entregar(NULL) p))
            FROM platform.review_case r
            JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id::text = split_part(r.motivo_codigo, ':', 2)
            LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
           WHERE r.id = p_caso
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CASO} IS "
        "'A encomenda de um caso nao_recebeu, e o que a loja tem por entregar (KAM-676), sem o nome nem o telefone do cliente. So "
        "a breakglass_ler a chama, no tenant do contexto.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.especie_do_nao_recebi(p_tenant uuid, p_motivo text) RETURNS text
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, platform AS $func$
          SELECT CASE WHEN p_motivo IS NULL OR NOT starts_with(p_motivo, '{CODIGO}') THEN 'outro'
                      WHEN EXISTS (SELECT 1 FROM platform.order_deliveries d
                                    WHERE d.tenant_id = p_tenant AND d.order_id::text = split_part(p_motivo, ':', 2) AND d.recebeu)
                        THEN 'recebeu_depois'
                      ELSE 'nao_recebeu' END
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ESPECIE} IS "
        "'A especie de um caso na v_casos_por_ver quando nenhuma outra serve (KAM-676): nao_recebeu, recebeu_depois se o cliente "
        "entretanto disse que sim, ou outro. Sob a RLS de quem le.'"
    )
    for funcao in (ABRIR, CASO, ESPECIE):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ESPECIE} TO kamba_batch")


def downgrade() -> None:
    """Desce, e **recusa** com casos destes por responder."""
    for tabela in ("review_case", "order_deliveries"):
        op.execute(f"ALTER TABLE platform.{tabela} NO FORCE ROW LEVEL SECURITY")
    casos = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM platform.review_case WHERE starts_with(motivo_codigo, '{CODIGO}') "
        "AND estado NOT IN ('decidido', 'decidido_final') "
        # Um que o cliente ja retirou nao espera resposta: nem a consola o mostra, nem a teria como fechar.
        "AND platform.especie_do_nao_recebi(tenant_id, motivo_codigo) = 'nao_recebeu'").scalar_one()
    for tabela in ("review_case", "order_deliveries"):
        op.execute(f"ALTER TABLE platform.{tabela} FORCE ROW LEVEL SECURITY")
    if casos:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {casos} caso(s) de clientes que dizem que nao receberam, e sem esta revisao "
            "ninguem lhes responde. Responda-lhes antes de descer."
        )
    _trocar(DECIDIR, RESPOSTA_DA_PAGINA_NOVO, RESPOSTA_DA_PAGINA)
    _trocar(DECIDIR, LISTA_NOVO, LISTA)
    _trocar(ASSINADO, FORA_DO_ASSINADO_NOVO, FORA_DO_ASSINADO)
    _trocar(RESPONDER, DESFECHO_NOVO, DESFECHO)
    _trocar(RESPONDER, REJEITAR_NOVO, REJEITAR)
    _trocar(RESPONDER, PARES_NOVO, PARES)
    _trocar(RESPONDER, RESPOSTAS_NOVO, RESPOSTAS)
    _trocar(LER, CASOS_LIDOS_NOVO, CASOS_LIDOS)
    _trocar(LER, CASO_LIDO_NOVO, CASO_LIDO)
    _trocar(COBRANCA, FIM_DA_COBRANCA_NOVO, FIM_DA_COBRANCA)
    _trocar(COBRANCA, LER_O_TOTAL_NOVO, LER_O_TOTAL)
    _trocar(COBRANCA, LER_O_NIVEL_NOVO, LER_O_NIVEL)
    _trocar(COBRANCA, VARIAVEL_NOVO, VARIAVEL)
    _trocar(AUDITAR, AUDITADO_NOVO, AUDITADO)
    _vista("'outro'", "")
    op.execute("DROP TRIGGER order_deliveries_nao_recebeu ON platform.order_deliveries")
    op.execute("DROP TRIGGER orders_mirror_paga_sem_receber ON platform.orders_mirror")
    for funcao in (ABRIR, CASO, ESPECIE, CABE, LIDO):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute("DROP INDEX platform.orders_mirror_entregue_idx")
    op.execute(f"REVOKE SELECT (por_entregar_max_minor) ON {NIVEL} FROM kamba_app, {PAY}")
    op.execute(f"REVOKE UPDATE (por_entregar_max_minor) ON {NIVEL} FROM kamba_batch")
    op.execute(f"ALTER TABLE {NIVEL} DROP COLUMN por_entregar_max_minor")
