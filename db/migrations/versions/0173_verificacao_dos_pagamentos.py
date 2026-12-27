"""Os pagamentos verificam-se todos os dias, e uma anomalia fica a frente de uma pessoa ate ela a ver (KAM-533).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A verificacao do *ledger* (KAM-053) e o motor de anomalias (KAM-060) estavam escritos e nenhum processo os corria. E o
motor nao corria com papel nenhum: o `kamba_batch`, que e quem tem os sinais e o *inbox*, nao le a `contacts`. Um sinal
gravado na `fraud_signals` tambem nao chegava a ninguem, porque a tabela nao diz se alguem ja o viu.

## O que muda

```text
payment_checks               quando correu cada uma das duas tarefas, e quando correu bem
payment_ledger_proofs        o ultimo elo visto de cada cobranca: um elo que desaparece do fim da cadeia so se ve por aqui
payment_anomalies            o que as duas encontraram, e quem o viu
projeccoes_divergentes       as cobrancas cujo estado nao e o que os eventos dao; uma ilegivel nao esconde as outras
confirmadores_das_anomalias  quem confirma pagamentos na loja, para a regra da auto-compra; o telefone nao sai
anomalia_marcar_vista        uma pessoa diz que a viu, pelo acesso de excepcao (0142)
breakglass_ler               ganha a leitura `anomalias`
payment_instante             o `kamba_batch` passa a poder recalcular um elo; sem ela a verificacao nunca tinha corrido
```

**Nenhuma regra, limiar ou accao muda**, e ver uma anomalia nao toca no pagamento, na cobranca nem na loja.

**A prova fica na mesma base.** Apanha quem mexa na `payment_events`, e nao quem mexa nas duas. Fora do servidor, espera
pelo KAM-079, como a ancora da auditoria.

A `payment_ledger_proofs` e a `payment_anomalies` nao tem chave estrangeira para a cobranca nem para o sinal: uma
cobranca que desapareceu e uma das coisas que tem de se conseguir dizer.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0173"
down_revision = "0166"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le as tabelas nem chama as funcoes.
fase = "expand"

VOLTAS = "platform.payment_checks"
PROVAS = "platform.payment_ledger_proofs"
ANOMALIAS = "platform.payment_anomalies"
PROJECCOES = "platform.projeccoes_divergentes()"
INSTANTE = "platform.payment_instante(timestamptz)"
CONFIRMADORES = "platform.confirmadores_das_anomalias(timestamptz)"
VISTA = "platform.anomalia_marcar_vista(uuid, text, text)"
LER = "platform.breakglass_ler(text, text)"

LISTA = "'limitacoes', 'lojas', 'loja')"
LISTA_NOVA = "'limitacoes', 'anomalias', 'lojas', 'loja')"
RAMO_SEGUINTE = "\n            WHEN 'mortos' THEN"
RAMO_NOVO = """
            WHEN 'anomalias' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', a.id, 'segundos', extract(epoch FROM now() - a.detectada_at)::bigint,
                       'ultima', extract(epoch FROM now() - a.ultima_at)::bigint,
                       'tipo', a.tipo, 'gravidade', a.gravidade, 'cobranca', a.charge_id,
                       'numero', coalesce(o.numero_publico, '-'), 'metodo', c.metodo,
                       'valor_minor', c.amount_minor, 'moeda', c.currency, 'pessoa', s.contact_id))
                INTO v_linhas FROM platform.payment_anomalies a
                LEFT JOIN platform.payment_charges c ON c.id = a.charge_id
                LEFT JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
                LEFT JOIN platform.fraud_signals s ON s.id = a.signal_id
               WHERE a.vista_at IS NULL;"""


def upgrade() -> None:
    _voltas()
    _provas()
    rls.enable_tenant_rls("payment_ledger_proofs")
    _anomalias()
    rls.enable_tenant_rls("payment_anomalies")
    _leituras()
    _marcar_vista()
    _trocar(LER, LISTA, LISTA_NOVA)
    _trocar(LER, RAMO_SEGUINTE, RAMO_NOVO + RAMO_SEGUINTE)


def _voltas() -> None:
    op.execute(
        f"""
        CREATE TABLE {VOLTAS} (
          verificacao  text CONSTRAINT payment_checks_pkey PRIMARY KEY
                       CONSTRAINT payment_checks_verificacao_ck CHECK (verificacao IN ('registo', 'anomalias')),
          ultima_at    timestamptz,
          ultima_ok_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # Ja com as duas linhas: uma tarefa que nunca correu envelhece desde agora, e o alerta ve-a.
    op.execute(f"INSERT INTO {VOLTAS} (verificacao) VALUES ('registo'), ('anomalias')")
    op.execute(
        f"COMMENT ON TABLE {VOLTAS} IS "
        "'Quando correu pela ultima vez a verificacao do registo dos pagamentos e a procura de anomalias, e quando correu "
        "sem falhas (KAM-533). Uma linha por tarefa, posta pela revisao. Encontrar uma anomalia nao e falhar.'"
    )
    op.execute(f"REVOKE ALL ON {VOLTAS} FROM PUBLIC")
    op.execute(f"GRANT SELECT, UPDATE (ultima_at, ultima_ok_at) ON {VOLTAS} TO kamba_batch")


def _provas() -> None:
    op.execute(
        f"""
        CREATE TABLE {PROVAS} (
          charge_id uuid CONSTRAINT payment_ledger_proofs_pkey PRIMARY KEY,
          tenant_id uuid NOT NULL,
          event_id  bigint NOT NULL,
          row_hash  bytea NOT NULL CONSTRAINT payment_ledger_proofs_row_hash_ck CHECK (octet_length(row_hash) = 32),
          provada_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT payment_ledger_proofs_tenant_fk FOREIGN KEY (tenant_id) REFERENCES platform.tenants (id)
        )
        """
    )
    op.execute(f"CREATE INDEX payment_ledger_proofs_tenant_idx ON {PROVAS} (tenant_id, charge_id)")
    op.execute(
        f"COMMENT ON TABLE {PROVAS} IS "
        "'O ultimo elo do registo de cada cobranca, na ultima verificacao (KAM-533). A verificacao seguinte exige que ele "
        "la continue, com o mesmo row_hash: o verify_ledger_chain nao ve um elo que desapareceu do fim.'"
    )
    op.execute(f"REVOKE ALL ON {PROVAS} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT, UPDATE (event_id, row_hash, provada_at) ON {PROVAS} TO kamba_batch")


def _anomalias() -> None:
    op.execute(
        f"""
        CREATE TABLE {ANOMALIAS} (
          id           uuid CONSTRAINT payment_anomalies_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id    uuid NOT NULL,
          -- As tres da verificacao do registo, e as regras do motor que correm com hora.
          tipo         text NOT NULL CONSTRAINT payment_anomalies_tipo_ck CHECK (tipo IN (
                         'cadeia_partida', 'projeccao_divergente', 'elo_desaparecido',
                         'pagamento_divergente_repetido', 'hmac_invalido_em_massa', 'pagamento_orfao',
                         'pagamento_duplicado', 'auto_compra', 'desvio_de_confirmacoes_manuais',
                         'cod_sem_pagamento_repetido')),
          gravidade    smallint NOT NULL CONSTRAINT payment_anomalies_gravidade_ck CHECK (gravidade BETWEEN 1 AND 5),
          -- O que faz de duas a mesma: enquanto ninguem a vir, ha uma linha so.
          chave        text NOT NULL CONSTRAINT payment_anomalies_chave_ck CHECK (length(chave) BETWEEN 1 AND 200),
          charge_id    uuid,
          signal_id    bigint,
          detectada_at timestamptz NOT NULL DEFAULT now(),
          ultima_at    timestamptz NOT NULL DEFAULT now(),
          vista_at     timestamptz,
          vista_por    text,
          vista_motivo text,
          -- Do registo, e ja vista: a primeira volta que deixou de a encontrar. Se voltar, e outra vez.
          passou_at    timestamptz,
          CONSTRAINT payment_anomalies_vista_ck CHECK (
            num_nonnulls(vista_at, vista_por, vista_motivo) IN (0, 3)
            AND (vista_por IS NULL OR vista_por ~ '^[a-z][a-z0-9-]{{1,31}}$')
            -- Nem telefone nem IBAN, como na retained_payment_reviews.
            AND (vista_motivo IS NULL OR (length(btrim(vista_motivo)) BETWEEN 5 AND 300
                                          AND vista_motivo !~ '([0-9][ .-]*){{9}}'))),
          CONSTRAINT payment_anomalies_tenant_fk FOREIGN KEY (tenant_id) REFERENCES platform.tenants (id)
        )
        """
    )
    op.execute(f"CREATE UNIQUE INDEX payment_anomalies_por_ver_uq ON {ANOMALIAS} (tenant_id, chave) WHERE vista_at IS NULL")
    op.execute(f"CREATE INDEX payment_anomalies_vistas_idx ON {ANOMALIAS} (tenant_id, chave, ultima_at) WHERE vista_at IS NOT NULL")
    op.execute(
        f"COMMENT ON TABLE {ANOMALIAS} IS "
        "'O que a verificacao dos pagamentos encontrou, e que pessoa da KAMBA o viu e porque (KAM-533). Sem contacto nem "
        "valores: o sinal e a cobranca tem-nos. Marca-se vista so pela anomalia_marcar_vista.'"
    )
    op.execute(f"REVOKE ALL ON {ANOMALIAS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT (tenant_id, tipo, gravidade, chave, charge_id, signal_id), UPDATE (ultima_at, passou_at) "
        f"ON {ANOMALIAS} TO kamba_batch"
    )
    op.execute(f"GRANT SELECT ON {ANOMALIAS} TO kamba_audit")


def _leituras() -> None:
    # `STABLE`, e nao por velocidade: le a cobranca e os eventos dela no mesmo instante. Volatil, um pagamento que
    # entrasse entre as duas leituras dava uma divergencia que nao existe.
    op.execute(
        f"""
        CREATE FUNCTION {PROJECCOES} RETURNS TABLE (charge_id uuid, projectado text, reconstruido text)
        LANGUAGE plpgsql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_c record;
        BEGIN
          FOR v_c IN
            SELECT c.id, c.estado FROM platform.payment_charges c
             -- Sem eventos, uma cobranca so pode estar `iniciada`: `paga` sem nenhum e a divergencia mais grave que ha.
             WHERE c.estado <> 'iniciada' OR EXISTS (SELECT 1 FROM platform.payment_events e WHERE e.charge_id = c.id)
             ORDER BY c.id
          LOOP
            BEGIN
              reconstruido := platform.rebuild_charge_state(v_c.id);
            EXCEPTION WHEN data_corrupted THEN
              reconstruido := 'ilegivel';
            END;
            IF reconstruido IS DISTINCT FROM v_c.estado THEN
              charge_id := v_c.id;
              projectado := v_c.estado;
              RETURN NEXT;
            END IF;
          END LOOP;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROJECCOES} IS "
        "'As cobrancas cujo estado nao e o que os eventos dao (KAM-533). `ilegivel` quando os eventos nao se conseguem "
        "seguir: uma assim nao esconde as outras.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.confirmadores_das_anomalias(p_desde timestamptz)
        RETURNS TABLE (contact_id uuid, phone_hmac text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT f.contact_id,
                 CASE WHEN EXISTS (SELECT 1 FROM platform.payment_charges c
                                    WHERE c.tenant_id = f.tenant_id AND c.criado_at >= p_desde
                                      AND c.payer_hmac = k.phone_hmac)
                      THEN encode(k.phone_hmac, 'hex') END
            FROM platform.payment_confirmers f
            JOIN platform.contacts k ON k.contact_id = f.contact_id AND k.tenant_id = f.tenant_id
           WHERE f.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
             AND f.ativo AND k.phone_hmac IS NOT NULL
           ORDER BY f.contact_id
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMADORES} IS "
        "'Quem confirma pagamentos na loja do contexto, para a regra da auto-compra (KAM-533). O phone_hmac so sai quando "
        "e o payer_hmac de uma cobranca da loja, que quem chama ja le. SECURITY DEFINER porque o kamba_batch nao le a "
        "contacts.'"
    )
    # A `verify_ledger_chain` recalcula cada elo por ela. Ate aqui o `kamba_batch` tinha a da formula e nao esta, e a
    # verificacao dava `42501` na primeira cobranca que encontrasse.
    op.execute(f"GRANT EXECUTE ON FUNCTION {INSTANTE} TO kamba_batch")
    for funcao in (PROJECCOES, CONFIRMADORES):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_batch")


def _marcar_vista() -> None:
    # A forma da `revisao_limitacao_decidir` (`0163`).
    op.execute(
        """
        CREATE FUNCTION platform.anomalia_marcar_vista(p_anomalia uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_a        platform.payment_anomalies;
        BEGIN
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{1,31}$' THEN
            RAISE EXCEPTION 'quem ve tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL THEN
            RAISE EXCEPTION 'falta o motivo' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_a FROM platform.payment_anomalies a WHERE a.id = p_anomalia FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'anomalia_desconhecida';
          ELSIF v_a.vista_at IS NOT NULL THEN
            RETURN 'anomalia_ja_vista';
          END IF;
          UPDATE platform.payment_anomalies
             SET vista_at = clock_timestamp(), vista_por = v_operador, vista_motivo = btrim(p_motivo)
           WHERE id = v_a.id;
          PERFORM platform.audit_append(
            v_a.tenant_id, 'staff', v_operador, 'review.acesso', 'payment_anomalies', v_a.id::text || ':' || 'vista', NULL,
            sha256(convert_to(v_a.id::text || chr(31) || 'vista' || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN 'anomalia_vista';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {VISTA} IS "
        "'Uma pessoa da KAMBA diz que viu uma anomalia de pagamento, com o motivo (KAM-533). Nao muda o pagamento, a "
        "cobranca nem a loja. Devolve anomalia_vista, anomalia_ja_vista ou anomalia_desconhecida. SECURITY DEFINER porque "
        "o kamba_breakglass nao toca nas tabelas; so ele a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {VISTA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {VISTA} TO kamba_breakglass")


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
    _trocar(LER, RAMO_NOVO + RAMO_SEGUINTE, RAMO_SEGUINTE)
    _trocar(LER, LISTA_NOVA, LISTA)
    op.execute(f"REVOKE EXECUTE ON FUNCTION {INSTANTE} FROM kamba_batch")
    for funcao in (VISTA, CONFIRMADORES, PROJECCOES):
        op.execute(f"DROP FUNCTION {funcao}")
    for tabela in (ANOMALIAS, PROVAS, VOLTAS):
        op.execute(f"DROP TABLE {tabela}")
