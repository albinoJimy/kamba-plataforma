"""O dono diz que ja transferiu a mensalidade, e a loja nao para sozinha (KAM-605).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A regua (`0208`) so sabe do dinheiro quando uma pessoa da KAMBA o ve no extracto. Quem transferiu, e ninguem viu, parava ao decimo dia.

## O que muda

```text
billing_payment_claims       o dono diz que transferiu um mes, com a referencia do banco. Uma vez por mes (`UNIQUE`)
mensalidade_declarar         o dono declara, no contexto da loja dele
mensalidade_declaracoes_ler  a consola ve as que estao por ver
mensalidade_nao_encontrada   uma pessoa da KAMBA procurou no extracto e nao encontrou
```

**O tecto.** Uma declaracao segura a paragem (`segura`) ate uma pessoa responder, e nao se repete no mesmo mes. Quem tem dois
meses nao encontrados em 180 dias, ainda por pagar, pode declarar, e o caso abre-se, mas ja nao segura nada. Numa loja ja parada tambem nao: quem a retoma e o pagamento.

**O dinheiro nao se mexe aqui**: um mes so fica pago com duas pessoas (`mensalidade_aprovar`).

## O `downgrade`

Recusa se houver declaracoes: apagava o que o dono disse e o que lhe respondemos.
"""

from __future__ import annotations

import rls
from alembic import op

revision = "0211"
down_revision = "0208"
branch_labels = None
depends_on = None
# So acrescenta.
fase = "expand"

DECLARACOES = "platform.billing_payment_claims"
CICLOS = "platform.billing_cycles"
COBRANCAS = "platform.payment_charges"
SUBSCRICOES = "platform.subscriptions"

DECLARAR = "platform.mensalidade_declarar(uuid, text)"
LER = "platform.mensalidade_declaracoes_ler()"
NAO_ENCONTRADA = "platform.mensalidade_nao_encontrada(uuid, uuid, text, text)"

EM_DIVIDA = "'cobranca_emitida', 'em_atraso'"
#: O numero da operacao como o banco o escreve. Um IBAN tem 21 algarismos ou mais, e nao cabe.
REFERENCIA = "'^[A-Za-z0-9][A-Za-z0-9 ./_-]{2,39}$'"
IBAN = "'([0-9][ .-]*){21}'"


def upgrade() -> None:
    _tabela()
    rls.enable_tenant_rls("billing_payment_claims")
    _declarar()
    _ler()
    _nao_encontrada()


def _tabela() -> None:
    op.execute(
        f"""
        CREATE TABLE {DECLARACOES} (
          id               uuid CONSTRAINT billing_payment_claims_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL,
          billing_cycle_id uuid NOT NULL,
          referencia       text NOT NULL CONSTRAINT billing_payment_claims_referencia_ck
                                CHECK (referencia ~ {REFERENCIA} AND referencia !~ {IBAN}),
          segura           boolean NOT NULL,
          declarado_at     timestamptz NOT NULL DEFAULT now(),
          recusado_at      timestamptz,
          recusado_por     text CONSTRAINT billing_payment_claims_recusado_por_ck CHECK (recusado_por ~ '^[a-z][a-z0-9-]{{1,31}}$'),
          motivo           text CONSTRAINT billing_payment_claims_motivo_ck
                                CHECK (length(btrim(motivo)) BETWEEN 5 AND 300 AND motivo !~ '([0-9][ .-]*){{9}}'),
          CONSTRAINT billing_payment_claims_ciclo_fk
              FOREIGN KEY (tenant_id, billing_cycle_id) REFERENCES {CICLOS} (tenant_id, id),
          CONSTRAINT billing_payment_claims_uma_uq UNIQUE (billing_cycle_id),
          CONSTRAINT billing_payment_claims_recusa_ck CHECK (num_nonnulls(recusado_at, recusado_por, motivo) IN (0, 3))
        )
        """
    )
    op.execute(f"CREATE INDEX billing_payment_claims_tenant_idx ON {DECLARACOES} (tenant_id, billing_cycle_id)")
    op.execute(
        f"COMMENT ON TABLE {DECLARACOES} IS "
        "'O dono diz que ja transferiu um mes da mensalidade, uma vez por mes (KAM-605). Enquanto segura e ninguem a recusa, o assistente "
        "da loja nao para por esse mes. Nao da nada por pago. Escreve-se so pela mensalidade_declarar e pela mensalidade_nao_encontrada.'"
    )
    op.execute(f"REVOKE ALL ON {DECLARACOES} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {DECLARACOES} TO kamba_app, kamba_batch, kamba_audit")


def _declarar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_declarar(p_cobranca uuid, p_referencia text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja       uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
          v_referencia text := btrim(p_referencia);
          v_ciclo      uuid;
          v_estado     text;
          v_segura     boolean;
          v_id         uuid;
        BEGIN
          IF v_loja IS NULL THEN
            RAISE EXCEPTION 'sem loja no contexto' USING ERRCODE = 'insufficient_privilege';
          ELSIF v_referencia IS NULL OR v_referencia !~ {REFERENCIA} OR v_referencia ~ {IBAN} THEN
            RETURN 'referencia_invalida';
          END IF;
          SELECT c.id INTO v_ciclo
            FROM {CICLOS} c JOIN {COBRANCAS} p ON p.billing_cycle_id = c.id AND p.tenant_id = c.tenant_id
           WHERE p.id = p_cobranca AND p.tenant_id = v_loja;
          IF v_ciclo IS NULL THEN
            RETURN 'sem_mes';
          END IF;
          -- A tranca da regua (`SQL_REGUA_TRANCAR`), antes da linha e de ver se a loja ja parou: pela ordem contraria as duas
          -- prendiam-se uma a outra.
          PERFORM pg_advisory_xact_lock(hashtextextended('mensalidade:' || v_ciclo::text, 0));
          SELECT c.estado INTO v_estado FROM {CICLOS} c WHERE c.id = v_ciclo AND c.tenant_id = v_loja FOR UPDATE;
          IF v_estado NOT IN ({EM_DIVIDA}) THEN
            RETURN 'ja_pago';
          END IF;
          -- O tecto: numa loja ja parada, ou com dois meses por encontrar em 180 dias que continuem por pagar, abre-se o caso e nao se segura nada.
          SELECT s.assistente_parado_em IS NULL
                 AND (SELECT count(*) FROM {DECLARACOES} d JOIN {CICLOS} c ON c.id = d.billing_cycle_id AND c.tenant_id = d.tenant_id
                       WHERE d.tenant_id = v_loja AND c.estado IN ({EM_DIVIDA}) AND d.recusado_at > now() - interval '180 days') < 2
            INTO v_segura FROM {SUBSCRICOES} s WHERE s.tenant_id = v_loja;
          INSERT INTO {DECLARACOES} (tenant_id, billing_cycle_id, referencia, segura)
          VALUES (v_loja, v_ciclo, v_referencia, coalesce(v_segura, false))
          ON CONFLICT ON CONSTRAINT billing_payment_claims_uma_uq DO NOTHING
          RETURNING id INTO v_id;
          RETURN CASE WHEN v_id IS NULL THEN 'ja_declarada' ELSE 'declarada' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECLARAR} IS "
        "'O dono diz que transferiu um mes por pagar da loja dele, com a referencia do banco, uma vez por mes (KAM-605). SECURITY DEFINER "
        "porque o kamba_app nao escreve no billing, e porque quem decide se ela segura a paragem e a base.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECLARAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DECLARAR} TO kamba_app")


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja record;
          v_dela jsonb;
          v_tudo jsonb := '[]'::jsonb;
        BEGIN
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN SELECT t.id FROM platform.tenants t ORDER BY t.id LOOP
            PERFORM set_config('app.tenant_id', v_loja.id::text, true);
            SELECT jsonb_agg(jsonb_build_object(
                     'cobranca', p.id, 'referencia', d.referencia, 'segura', d.segura, 'recusou', d.recusado_por,
                     'segundos', extract(epoch FROM now() - d.declarado_at)::bigint) ORDER BY d.declarado_at)
              INTO v_dela
              FROM {DECLARACOES} d
              JOIN {CICLOS} c ON c.id = d.billing_cycle_id AND c.tenant_id = d.tenant_id
              JOIN {COBRANCAS} p ON p.billing_cycle_id = c.id AND p.tenant_id = c.tenant_id
             WHERE d.tenant_id = v_loja.id AND c.estado IN ({EM_DIVIDA});
            v_tudo := v_tudo || coalesce(v_dela, '[]'::jsonb);
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'O que os donos disseram ter transferido, dos meses ainda por pagar (KAM-605). SECURITY DEFINER porque o kamba_breakglass nao le "
        "tabelas.'"
    )
    _so_para_a_consola(LER)


def _nao_encontrada() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_nao_encontrada(p_loja uuid, p_cobranca uuid, p_motivo text, p_operador text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_ciclo    uuid;
          v_id       uuid;
        BEGIN
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR NOT (length(btrim(p_motivo)) BETWEEN 5 AND 300 AND p_motivo !~ '([0-9][ .-]*){{9}}') THEN
            RAISE EXCEPTION 'o motivo leva 5 a 300 letras, sem telefone nem IBAN' USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.tenant_id', p_loja::text, true);
          SELECT c.id INTO v_ciclo FROM {CICLOS} c JOIN {COBRANCAS} p ON p.billing_cycle_id = c.id AND p.tenant_id = c.tenant_id
           WHERE p.id = p_cobranca AND p.tenant_id = p_loja AND c.estado IN ({EM_DIVIDA}) FOR UPDATE OF c;
          IF EXISTS (SELECT 1 FROM platform.billing_ops_approvals a WHERE a.tenant_id = p_loja AND a.charge_id = p_cobranca) THEN
            RETURN 'mensalidade_ja_vista';
          END IF;
          UPDATE {DECLARACOES} d SET recusado_at = now(), recusado_por = v_operador, motivo = btrim(p_motivo)
           WHERE d.tenant_id = p_loja AND d.billing_cycle_id = v_ciclo AND d.recusado_at IS NULL
          RETURNING d.id INTO v_id;
          IF v_id IS NULL THEN
            RETURN 'mensalidade_sem_declaracao';
          END IF;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'review.acesso', 'billing_payment_claims', v_id::text, NULL,
              sha256(convert_to(v_id::text || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN 'mensalidade_nao_encontrada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {NAO_ENCONTRADA} IS "
        "'Uma pessoa da KAMBA procurou no extracto a transferencia que o dono declarou, e nao a encontrou (KAM-605). A regua volta a contar, "
        "e avisa o dono outra vez antes de parar o assistente. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(NAO_ENCONTRADA)


def _so_para_a_consola(funcao: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_breakglass")


def downgrade() -> None:
    # Sob `FORCE` sem contexto, o dono conta zero (a licao do KAM-050).
    op.execute(f"ALTER TABLE {DECLARACOES} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        DO $guarda$
        BEGIN
          IF EXISTS (SELECT 1 FROM {DECLARACOES}) THEN
            RAISE EXCEPTION 'downgrade recusado: ha donos que disseram ter transferido, e apagava-se (KAM-605)'
              USING ERRCODE = 'object_not_in_prerequisite_state';
          END IF;
        END $guarda$
        """
    )
    for funcao in (NAO_ENCONTRADA, LER, DECLARAR):
        op.execute(f"DROP FUNCTION {funcao}")
    rls.disable_tenant_rls("billing_payment_claims")
    op.execute(f"DROP TABLE {DECLARACOES}")
