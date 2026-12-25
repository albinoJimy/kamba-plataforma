"""Parar as confirmacoes de pagamento de uma loja, ou de uma pessoa (KAM-495).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Quem tiver o WhatsApp do dono, ou da segunda pessoa, confirma pagamentos por ele. A KAMBA nao tinha
como o parar: o lote volta a escrever o dono na `payment_confirmers`, um dono novo entra activo, e
recusar um pagamento retido so trava aquele. Por isso o `ativo` nao serve, e ha uma tabela propria.

## Quem le

```text
manual_confirmar, numerario_receber, pagamento_manual_receber    recusam: rejeita / confirmacoes_suspensas
pagamento_manual_recusar                                         recusa: «nao recebi» tambem e do dono
retido_decidir                                                   nao liberta; recusar continua a poder-se
confirmador_pedir, confirmador_registar                          ninguem se regista numa loja parada
cobranca_manual_em_conversa, confirmacao_manual_por_responder,
manual_expirar_confirmacao                                       nada expira enquanto durar
```

**Uma tentativa numa loja parada nao mexe na cobranca.** Nao escreve na `manual_confirmations`, que a
`manual_confirmar` devolvia a `emitida` e fazia o cliente ouvir que o pagamento falhou; fica no ledger.

**A tranca.** Cada decisao pede `pg_advisory_xact_lock_shared` da loja, e a suspensao a exclusiva: uma
confirmacao entra inteira antes, ou le a suspensao. Quem a pede e tambem escreve em pedidos de registo
pede-a primeiro, para nao se cruzarem.

## A primeira de duas aprovacoes

A que deu uma pessoa parada depois disso deixa de contar, e nao volta a contar quando se levanta. **A do
dono conta**, depois de se levantar a loja: o guia manda perguntar-lhe por elas.

## Suspender o dono para a loja toda

E ele quem da a primeira confirmacao. So com ele parado, um dono novo entrava activo, e a primeira
confirmacao dada por quem lhe roubou o telefone ainda podia ser completada.

## Levantar

Duas pessoas da KAMBA, cada uma com o motivo e por onde viu que o numero voltou a ser da loja
(`presencial`, `documento` ou `chamada`; nunca so o proprio WhatsApp). **O limite, o mesmo da `0129`:**
o nome e o que quem opera escreve. O `db/confirmacoes.py` recusa em producao ate ao KAM-484.

Depois de levantada, a loja tem 24 h antes de alguma cobranca expirar (*proposta*), e 23 h para
responder a quem ja disse que pagou, como no KAM-403.

## O `downgrade`

Recusa com uma suspensao viva: voltava a deixar confirmar quem se mandou parar.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a tabela, e o motivo novo cai na frase de sempre.
fase = "expand"

SUSPENSOES = "platform.payment_confirmation_suspensions"
SUSPENSAS = "platform.confirmacoes_suspensas(uuid)"
TRANCAR = "platform.confirmacoes_suspensas_trancar(uuid)"
ANULADA = "platform.primeira_anulada(uuid, timestamptz)"
PARADA = "platform.confirmacao_parada(uuid, uuid, bigint, text)"
SUSPENDER = "platform.confirmacoes_suspender(uuid, text, text)"
LEVANTAR = "platform.confirmacoes_levantar(uuid, text, text, text)"

MANUAL_CONFIRMAR = "platform.manual_confirmar(uuid, uuid, text, bigint)"
NUMERARIO_RECEBER = "platform.numerario_receber(uuid, uuid, text, bigint)"
PAGAMENTO_RECEBER = "platform.pagamento_manual_receber(uuid, uuid, text, bigint)"
PAGAMENTO_RECUSAR = "platform.pagamento_manual_recusar(uuid, uuid, text)"
RETIDO_DECIDIR = "platform.retido_decidir(uuid, text, text, text)"
PEDIR = "platform.confirmador_pedir(text)"
REGISTAR = "platform.confirmador_registar(uuid)"
RETIRAR = "platform.confirmador_retirar(uuid, text)"
EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
POR_RESPONDER = "platform.confirmacao_manual_por_responder(uuid)"
EXPIRAR = "platform.manual_expirar_confirmacao(uuid, integer)"

#: O que uma das tres portas devolve sem escrever a fase nem mexer na cobranca.
DEVOLVE_PARADA = """THEN
            RETURN QUERY SELECT
              NULL::uuid, NULL::bigint, v_charge.estado, 'rejeita'::text, 'confirmacoes_suspensas'::text,
              false, NULL::bigint, false;
            RETURN;
          END IF;
          """

#: A linha de cada porta antes da qual se le a suspensao: **depois** de a mesma mensagem repetida ter
#: ouvido o que ja ficou decidido, e antes de tudo o resto.
ANTES_DA_0032 = "IF v_charge.estado <> 'pendente_confirmacao' THEN"
ANTES_DA_0117 = "IF v_charge.estado NOT IN ('emitida', 'pendente_confirmacao') THEN"
ANTES_DA_0128 = "SELECT coalesce(sum(m.valor_declarado_minor), 0), max(m.criado_at)"
ANTES_DO_NAO_RECEBI = "SELECT o.contact_id INTO v_cliente FROM platform.orders_mirror o"
#: A leitura da primeira aprovacao, nas quatro funcoes.
DESTA_RONDA = "AND m.criado_at >= v_ronda"
A_PRIMEIRA = "AND m.decisao = 'exige_segunda' AND m.valor_bate"
ANTES_DE_LIBERTAR = "v_tecto := platform.ten_tecto(v_charge.tenant_id, 'manual_dupla_acima_minor');"
ANTES_DE_PEDIR = "PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;"
ANTES_DE_REGISTAR = "SELECT r.tenant_id, r.contact_id INTO v_tenant, v_contacto FROM"
O_CONTACTO_SERVE = "WHERE k.tenant_id = v_tenant AND k.contact_id = v_contacto AND k.papel <> 'dono'"
A_OUTRA_PESSOA = "AND p.contact_id IS DISTINCT FROM a.cliente"
A_ENTREGA = "WHERE c.id = p_charge_id AND platform.entrega_em_curso(c.tenant_id, c.order_id))"
HA_23_HORAS = "SELECT d.criado_at <= now() - interval '23 hours'"

#: Quem opera nao escreve telefone nem IBAN: o mesmo CHECK da `0129`.
SEM_NOVE_ALGARISMOS = "!~ '([0-9][ .-]*){9}'"


def upgrade() -> None:
    _tabela()
    _ler()
    _suspender()
    _levantar()
    _nas_tres_portas()
    _na_primeira()
    _na_recusa_e_nos_retidos()
    _no_registo()
    _nos_prazos()


def _tabela() -> None:
    op.execute(
        f"""
        CREATE TABLE {SUSPENSOES} (
          id               uuid CONSTRAINT payment_confirmation_suspensions_pkey PRIMARY KEY
                           DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL,
          -- Vazio e a loja toda.
          contact_id       uuid,
          motivo           text NOT NULL
                           CONSTRAINT payment_confirmation_suspensions_motivo_ck
                           CHECK (length(btrim(motivo)) BETWEEN 5 AND 300 AND motivo {SEM_NOVE_ALGARISMOS}),
          operador         text NOT NULL
                           CONSTRAINT payment_confirmation_suspensions_operador_ck
                           CHECK (operador <> '' AND operador = lower(btrim(operador))),
          criado_at        timestamptz NOT NULL DEFAULT now(),
          aprovado_por     text,
          aprovado_motivo  text,
          aprovado_prova   text,
          aprovado_at      timestamptz,
          levantado_por    text,
          levantado_motivo text,
          levantado_prova  text,
          levantado_at     timestamptz,
          CONSTRAINT payment_confirmation_suspensions_aprovacao_ck CHECK (
            num_nonnulls(aprovado_por, aprovado_motivo, aprovado_prova, aprovado_at) = 0
            OR (num_nonnulls(aprovado_por, aprovado_motivo, aprovado_prova, aprovado_at) = 4
                AND aprovado_por <> '' AND aprovado_por = lower(btrim(aprovado_por))
                AND length(btrim(aprovado_motivo)) BETWEEN 5 AND 300
                AND aprovado_motivo {SEM_NOVE_ALGARISMOS})
          ),
          -- Levantar pede outra pessoa, e nao ha levantada sem a primeira aprovacao.
          CONSTRAINT payment_confirmation_suspensions_levantada_ck CHECK (
            num_nonnulls(levantado_por, levantado_motivo, levantado_prova, levantado_at) = 0
            OR (num_nonnulls(levantado_por, levantado_motivo, levantado_prova, levantado_at) = 4
                AND aprovado_por IS NOT NULL AND levantado_por <> aprovado_por
                AND levantado_por <> '' AND levantado_por = lower(btrim(levantado_por))
                AND length(btrim(levantado_motivo)) BETWEEN 5 AND 300
                AND levantado_motivo {SEM_NOVE_ALGARISMOS})
          ),
          -- Por onde se viu que o numero voltou a ser da loja: nunca so o proprio WhatsApp.
          CONSTRAINT payment_confirmation_suspensions_aprovado_prova_ck
            CHECK (aprovado_prova IN ('presencial', 'documento', 'chamada')),
          CONSTRAINT payment_confirmation_suspensions_levantado_prova_ck
            CHECK (levantado_prova IN ('presencial', 'documento', 'chamada')),
          CONSTRAINT payment_confirmation_suspensions_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id),
          CONSTRAINT payment_confirmation_suspensions_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX payment_confirmation_suspensions_viva_uq ON {SUSPENSOES} "
        "(tenant_id, contact_id) NULLS NOT DISTINCT WHERE levantado_at IS NULL"
    )
    op.execute(
        f"CREATE INDEX payment_confirmation_suspensions_tenant_idx ON {SUSPENSOES} (tenant_id, levantado_at)"
    )
    op.execute(
        f"COMMENT ON TABLE {SUSPENSOES} IS "
        "'As confirmacoes manuais que a KAMBA mandou parar (KAM-495): uma loja, ou uma pessoa dela. "
        "Quem, quando e porque; levantar pede duas pessoas. So se escreve pelas duas funcoes.'"
    )
    rls.enable_tenant_rls("payment_confirmation_suspensions")
    op.execute(f"REVOKE ALL ON {SUSPENSOES} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {SUSPENSOES} TO kamba_batch, kamba_audit")


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmacoes_suspensas(p_contact_id uuid) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT EXISTS (SELECT 1 FROM {SUSPENSOES} s
                          WHERE s.levantado_at IS NULL AND s.contact_id IS NULL)
              OR (EXISTS (SELECT 1 FROM {SUSPENSOES} s WHERE s.levantado_at IS NULL) AND EXISTS (
                    -- A mesma pessoa com outra ficha: a cadeia de `merged_into`, ate oito passos (`0071`).
                    -- **O dono conta sempre**: uma pessoa parada que passe a dono para a loja toda.
                    WITH RECURSIVE cadeia(suspensa, contacto, passos) AS (
                      SELECT b.suspensa, b.contacto, 0 FROM (
                        SELECT false, p_contact_id WHERE p_contact_id IS NOT NULL
                        UNION ALL
                        SELECT false, k.contact_id FROM platform.contacts k WHERE k.papel = 'dono'
                        UNION ALL
                        SELECT true, s.contact_id FROM {SUSPENSOES} s
                         WHERE s.levantado_at IS NULL AND s.contact_id IS NOT NULL) b(suspensa, contacto)
                      UNION ALL
                      SELECT c.suspensa, k.merged_into, c.passos + 1 FROM cadeia c
                        JOIN platform.contacts k ON k.contact_id = c.contacto
                       WHERE k.merged_into IS NOT NULL AND c.passos < 8)
                    SELECT 1 FROM cadeia a JOIN cadeia b ON b.contacto = a.contacto
                     WHERE a.suspensa AND NOT b.suspensa))
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {SUSPENSAS} IS "
        "'Se as confirmacoes da loja do contexto, ou desta pessoa nela, estao paradas (KAM-495). Com NULL, "
        "so a loja, que tambem para com o dono dela parado. SECURITY DEFINER para dizer so sim ou nao: quem a chama nao le a razao nem quem parou.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SUSPENSAS} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SUSPENSAS} TO kamba_app, kamba_identity")
    op.execute(
        f"""
        CREATE FUNCTION platform.primeira_anulada(p_contact_id uuid, p_dada_at timestamptz) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT EXISTS (SELECT 1 FROM {SUSPENSOES} s
                          WHERE s.contact_id = p_contact_id AND s.criado_at >= p_dada_at)
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ANULADA} IS "
        "'Se a primeira de duas aprovacoes deixou de contar, por a KAMBA ter parado quem a deu, depois de "
        "a dar (KAM-495); nao volta a contar quando se levanta. SECURITY DEFINER para dizer so sim ou nao.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ANULADA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ANULADA} TO kamba_app")
    # `VOLATILE` de proposito: a leitura e outra instrucao, e ve o que se gravou enquanto esperou.
    op.execute(
        """
        CREATE FUNCTION platform.confirmacoes_suspensas_trancar(p_contact_id uuid) RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM pg_advisory_xact_lock_shared(
            hashtextextended('confirmacoes' || ':' || current_setting('app.tenant_id')::uuid::text, 0));
          RETURN platform.confirmacoes_suspensas(p_contact_id);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {TRANCAR} IS "
        "'A confirmacoes_suspensas para quem vai decidir (KAM-495): espera por uma suspensao a meio, e "
        "segura a seguinte ate ao fim da transaccao. SECURITY DEFINER, e so o dono das funcoes a chama.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {TRANCAR} FROM PUBLIC")
    op.execute(
        """
        CREATE FUNCTION platform.confirmacao_parada(
          p_charge_id uuid, p_actor_contact_id uuid, p_valor_minor bigint, p_canal_msg_id text)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          -- O resumo, e nao o id: o do WhatsApp traz o telefone, e o ledger nao se apaga.
          v_mensagem text := encode(sha256(convert_to(p_canal_msg_id, 'UTF8')), 'hex');
        BEGIN
          -- A mesma mensagem, entregue outra vez depois de levantada, continua recusada: podia ser a de
          -- quem roubou o telefone. Quem quer confirmar escreve outra.
          IF EXISTS (SELECT 1 FROM platform.payment_events e
                      WHERE e.charge_id = p_charge_id AND e.motivo = 'confirmacoes_suspensas'
                        AND e.payload->>'mensagem' = v_mensagem) THEN
            RETURN true;
          END IF;
          IF NOT platform.confirmacoes_suspensas_trancar(p_actor_contact_id) THEN
            RETURN false;
          END IF;
          -- A tentativa fica no ledger, e nao move a cobranca.
          PERFORM platform.append_payment_event(
            p_charge_id => c.id,
            p_tipo_evento => 'confirmacao_manual_registada',
            p_account_id => c.account_id,
            p_valor_minor => p_valor_minor,
            p_authn_method => 'manual',
            p_authn_ok => false,
            p_decisao => 'rejeitada',
            p_motivo => 'confirmacoes_suspensas',
            p_actor_kind => 'dono',
            p_actor_id => p_actor_contact_id,
            p_payload => jsonb_build_object('fase', 'rejeicao', 'mensagem', v_mensagem))
            FROM platform.payment_charges c WHERE c.id = p_charge_id;
          RETURN true;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PARADA} IS "
        "'Se esta confirmacao se recusa por a loja ou a pessoa estar parada (KAM-495); a tentativa fica no "
        "ledger. SECURITY DEFINER, chamada so pelas tres portas da confirmacao.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {PARADA} FROM PUBLIC")


def _suspender() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmacoes_suspender(
          p_contact_id uuid, p_motivo text, p_operador text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant   uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
          v_operador text := lower(btrim(p_operador));
          v_contacto uuid := p_contact_id;
          v_id       uuid;
        BEGIN
          -- Espera pelas confirmacoes a meio, e segura as seguintes ate isto estar gravado.
          PERFORM pg_advisory_xact_lock(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));
          IF NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = v_tenant) THEN
            RETURN 'loja_desconhecida';
          END IF;
          IF p_contact_id IS NOT NULL THEN
            IF NOT EXISTS (SELECT 1 FROM platform.payment_confirmers p WHERE p.contact_id = p_contact_id)
               AND NOT EXISTS (SELECT 1 FROM platform.contacts k
                                WHERE k.contact_id = p_contact_id AND k.papel = 'dono') THEN
              RETURN 'pessoa_desconhecida';
            END IF;
            -- O dono da sempre a primeira confirmacao: sem ele, para a loja.
            IF EXISTS (SELECT 1 FROM platform.contacts k
                        WHERE k.contact_id = p_contact_id AND k.papel = 'dono') THEN
              v_contacto := NULL;
            END IF;
          END IF;
          -- O relogio, e nao o `now()`: a transaccao pode ter comecado antes da confirmacao por que esperou.
          INSERT INTO {SUSPENSOES} (tenant_id, contact_id, motivo, operador, criado_at)
          VALUES (v_tenant, v_contacto, btrim(p_motivo), v_operador, clock_timestamp())
          ON CONFLICT (tenant_id, contact_id) WHERE levantado_at IS NULL DO NOTHING
          RETURNING id INTO v_id;
          IF v_id IS NULL THEN
            -- Quem para outra vez sabe de mais alguma coisa: a aprovacao de levantar que ja houvesse era
            -- de antes disso, e com ela uma so pessoa levantava.
            UPDATE {SUSPENSOES} s
               SET aprovado_por = NULL, aprovado_motivo = NULL, aprovado_prova = NULL, aprovado_at = NULL
             WHERE s.levantado_at IS NULL AND s.contact_id IS NOT DISTINCT FROM v_contacto
               AND s.aprovado_por IS NOT NULL
            RETURNING s.id INTO v_id;
            IF v_id IS NULL THEN
              RETURN 'ja_suspensa';
            END IF;
            PERFORM platform.audit_append(
              v_tenant, 'staff', v_operador, 'settings.update', 'payment_confirmation_suspensions',
              v_id::text || ':' || 'aprovacao_anulada', NULL,
              sha256(convert_to(v_id::text || chr(31) || 'aprovacao_anulada' || chr(31) || btrim(p_motivo), 'UTF8')));
            RETURN 'aprovacao_anulada';
          END IF;
          -- Um registo a meio nao espera pelo fim da suspensao: o aviso dele foi para o WhatsApp que pode
          -- estar roubado.
          UPDATE platform.payment_confirmer_requests r SET estado = 'cancelado', decidido_at = now()
           WHERE r.estado IN ('pedido', 'provado', 'em_espera')
             AND (v_contacto IS NULL OR r.contact_id = v_contacto);
          PERFORM platform.audit_append(
            v_tenant, 'staff', v_operador, 'settings.update', 'payment_confirmation_suspensions',
            v_id::text || ':' || 'suspensa', NULL,
            sha256(convert_to(v_id::text || chr(31) || 'suspensa' || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE WHEN v_contacto IS NULL THEN 'loja_suspensa' ELSE 'pessoa_suspensa' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {SUSPENDER} IS "
        "'A KAMBA para as confirmacoes manuais de uma loja, ou de uma pessoa dela (KAM-495); o dono para a "
        "loja toda. Devolve loja_suspensa, pessoa_suspensa, ja_suspensa, aprovacao_anulada, "
        "loja_desconhecida ou pessoa_desconhecida. SECURITY DEFINER porque nenhum papel escreve na tabela; so a kamba_batch a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SUSPENDER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SUSPENDER} TO kamba_batch")


def _levantar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmacoes_levantar(
          p_id uuid, p_motivo text, p_prova text, p_operador text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_viva     {SUSPENSOES};
          v_passo    text;
        BEGIN
          SELECT * INTO v_viva FROM {SUSPENSOES} s
           WHERE s.id = p_id AND s.levantado_at IS NULL FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'nao_suspensa';
          END IF;
          IF v_viva.aprovado_por IS NULL THEN
            UPDATE {SUSPENSOES}
               SET aprovado_por = v_operador, aprovado_motivo = btrim(p_motivo),
                   aprovado_prova = coalesce(p_prova, ''), aprovado_at = now()
             WHERE id = p_id;
            v_passo := 'levantar_aprovado';
          ELSIF v_viva.aprovado_por = v_operador THEN
            RETURN 'falta_outra_pessoa';
          ELSE
            UPDATE {SUSPENSOES}
               SET levantado_por = v_operador, levantado_motivo = btrim(p_motivo),
                   levantado_prova = coalesce(p_prova, ''), levantado_at = now()
             WHERE id = p_id;
            v_passo := 'levantada';
          END IF;
          PERFORM platform.audit_append(
            v_viva.tenant_id, 'staff', v_operador, 'settings.update', 'payment_confirmation_suspensions',
            p_id::text || ':' || v_passo, NULL,
            sha256(convert_to(
              p_id::text || chr(31) || v_passo || chr(31) || p_prova || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE v_passo WHEN 'levantada' THEN 'levantada' ELSE 'falta_outra_pessoa' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LEVANTAR} IS "
        "'A primeira pessoa da KAMBA aprova, e outra levanta a suspensao (KAM-495), cada uma com o motivo e a "
        "prova do numero. Devolve levantada, falta_outra_pessoa ou nao_suspensa. SECURITY DEFINER porque "
        "nenhum papel escreve na tabela; so a kamba_batch a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LEVANTAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LEVANTAR} TO kamba_batch")


#: O que cada porta passa a ler. Uma constante por porta, para a mutacao de cada uma ser de uma so.
NA_0032 = (
    "IF v_charge.estado = 'pendente_confirmacao'\n"
    "             AND platform.confirmacao_parada(p_charge_id, p_actor_contact_id, p_valor_declarado_minor, "
    "p_canal_msg_id) "
)
NA_0117 = (
    "IF v_charge.estado IN ('emitida', 'pendente_confirmacao')\n"
    "             AND platform.confirmacao_parada(p_charge_id, p_actor_contact_id, p_valor_declarado_minor, "
    "p_canal_msg_id) "
)
NA_0128 = (
    "IF v_charge.estado IN ('emitida', 'pendente_confirmacao', 'expirada')\n"
    "             AND platform.confirmacao_parada(p_charge_id, p_actor_contact_id, p_valor_declarado_minor, "
    "p_canal_msg_id) "
)
NO_NAO_RECEBI = """IF platform.confirmacoes_suspensas_trancar(p_actor_contact_id) THEN
            RETURN QUERY SELECT false, false;
            RETURN;
          END IF;
          """
#: Quem liberta e a KAMBA, mas o pagamento confirma-se em nome da pessoa da loja.
AO_LIBERTAR = """IF platform.confirmacoes_suspensas_trancar(v_retida.actor_contact_id) THEN
              RETURN 'suspenso';
            END IF;
            """
AO_PEDIR = """IF platform.confirmacoes_suspensas_trancar(NULL) THEN
            RETURN false;
          END IF;
          """
AO_REGISTAR = """IF platform.confirmacoes_suspensas_trancar(NULL) THEN
            RETURN NULL;
          END IF;
          """
NAO_SUSPENSO = " AND NOT platform.confirmacoes_suspensas(v_contacto)"
NEM_SUSPENSA = " AND NOT platform.confirmacoes_suspensas(p.contact_id)"
ENQUANTO_PARADA = """
              OR EXISTS (
            SELECT 1 FROM platform.payment_confirmation_suspensions s
             WHERE s.levantado_at > now() - interval '24 hours')
              OR platform.confirmacoes_suspensas(NULL)"""
DESDE_QUE_SE_LEVANTOU = """SELECT NOT platform.confirmacoes_suspensas(NULL)
                   AND greatest(d.criado_at, (SELECT max(s.levantado_at) FROM platform.payment_confirmation_suspensions s)) <= now() - interval '23 hours'"""
NEM_ANULADA = " AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at)"
NEM_PARADA = "IF v_charge.estado <> 'pendente_confirmacao' OR platform.confirmacoes_suspensas(NULL) THEN"


def _nas_tres_portas() -> None:
    _trocar(MANUAL_CONFIRMAR, ANTES_DA_0032, f"{NA_0032}{DEVOLVE_PARADA}{ANTES_DA_0032}")
    _trocar(NUMERARIO_RECEBER, ANTES_DA_0117, f"{NA_0117}{DEVOLVE_PARADA}{ANTES_DA_0117}")
    _trocar(PAGAMENTO_RECEBER, ANTES_DA_0128, f"{NA_0128}{DEVOLVE_PARADA}{ANTES_DA_0128}")


def _na_primeira() -> None:
    _trocar(MANUAL_CONFIRMAR, DESTA_RONDA, f"{DESTA_RONDA}{NEM_ANULADA}")
    for funcao in (NUMERARIO_RECEBER, PAGAMENTO_RECEBER, RETIDO_DECIDIR):
        _trocar(funcao, A_PRIMEIRA, f"{A_PRIMEIRA}{NEM_ANULADA}")


def _na_recusa_e_nos_retidos() -> None:
    _trocar(PAGAMENTO_RECUSAR, ANTES_DO_NAO_RECEBI, f"{NO_NAO_RECEBI}{ANTES_DO_NAO_RECEBI}")
    _trocar(RETIDO_DECIDIR, ANTES_DE_LIBERTAR, f"{AO_LIBERTAR}{ANTES_DE_LIBERTAR}")


def _no_registo() -> None:
    _trocar(PEDIR, ANTES_DE_PEDIR, f"{AO_PEDIR}{ANTES_DE_PEDIR}")
    _trocar(REGISTAR, ANTES_DE_REGISTAR, f"{AO_REGISTAR}{ANTES_DE_REGISTAR}")
    _trocar(REGISTAR, O_CONTACTO_SERVE, f"{O_CONTACTO_SERVE}{NAO_SUSPENSO}")
    _trocar(RETIRAR, A_OUTRA_PESSOA, f"{A_OUTRA_PESSOA}{NEM_SUSPENSA}")


def _nos_prazos() -> None:
    _trocar(EM_CONVERSA, A_ENTREGA, f"{A_ENTREGA}{ENQUANTO_PARADA}")
    _trocar(POR_RESPONDER, HA_23_HORAS, DESDE_QUE_SE_LEVANTOU)
    _trocar(EXPIRAR, ANTES_DA_0032, NEM_PARADA)


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {SUSPENSOES} NO FORCE ROW LEVEL SECURITY")
    vivas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {SUSPENSOES} WHERE levantado_at IS NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {SUSPENSOES} FORCE ROW LEVEL SECURITY")
    if vivas:
        raise RuntimeError(
            f"downgrade da 0139 recusado: ha {vivas} suspensao(oes) viva(s), e descer deixava confirmar "
            "quem se mandou parar. Levante-as antes de descer."
        )
    _trocar(EXPIRAR, NEM_PARADA, ANTES_DA_0032)
    _trocar(POR_RESPONDER, DESDE_QUE_SE_LEVANTOU, HA_23_HORAS)
    _trocar(EM_CONVERSA, f"{A_ENTREGA}{ENQUANTO_PARADA}", A_ENTREGA)
    _trocar(RETIRAR, f"{A_OUTRA_PESSOA}{NEM_SUSPENSA}", A_OUTRA_PESSOA)
    _trocar(REGISTAR, f"{O_CONTACTO_SERVE}{NAO_SUSPENSO}", O_CONTACTO_SERVE)
    _trocar(REGISTAR, f"{AO_REGISTAR}{ANTES_DE_REGISTAR}", ANTES_DE_REGISTAR)
    _trocar(PEDIR, f"{AO_PEDIR}{ANTES_DE_PEDIR}", ANTES_DE_PEDIR)
    _trocar(RETIDO_DECIDIR, f"{AO_LIBERTAR}{ANTES_DE_LIBERTAR}", ANTES_DE_LIBERTAR)
    _trocar(PAGAMENTO_RECUSAR, f"{NO_NAO_RECEBI}{ANTES_DO_NAO_RECEBI}", ANTES_DO_NAO_RECEBI)
    for funcao in (RETIDO_DECIDIR, PAGAMENTO_RECEBER, NUMERARIO_RECEBER):
        _trocar(funcao, f"{A_PRIMEIRA}{NEM_ANULADA}", A_PRIMEIRA)
    _trocar(MANUAL_CONFIRMAR, f"{DESTA_RONDA}{NEM_ANULADA}", DESTA_RONDA)
    _trocar(PAGAMENTO_RECEBER, f"{NA_0128}{DEVOLVE_PARADA}{ANTES_DA_0128}", ANTES_DA_0128)
    _trocar(NUMERARIO_RECEBER, f"{NA_0117}{DEVOLVE_PARADA}{ANTES_DA_0117}", ANTES_DA_0117)
    _trocar(MANUAL_CONFIRMAR, f"{NA_0032}{DEVOLVE_PARADA}{ANTES_DA_0032}", ANTES_DA_0032)
    for funcao in (LEVANTAR, SUSPENDER, PARADA, TRANCAR, ANULADA, SUSPENSAS):
        op.execute(f"DROP FUNCTION {funcao}")
    rls.disable_tenant_rls("payment_confirmation_suspensions")
    op.execute(f"DROP TABLE {SUSPENSOES}")
