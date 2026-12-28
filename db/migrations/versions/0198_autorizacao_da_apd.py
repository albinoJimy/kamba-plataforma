"""Duas pessoas da KAMBA gravam a autorizacao da APD para um fornecedor (KAM-558).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A `tenant_destinations` (`0036`) nega tudo o que nao tenha uma linha `autorizado`, e nenhum comando escrevia uma. Sem ela o AGR
recusa o classificador, nenhum produto de uma loja nova se aprova, e a loja nao abre.

## O que muda

```text
destination_authorization  o documento da APD: quem o propos, quem o confirmou, a referencia, a data e o SHA-256 do ficheiro
autorizacoes_ler           o que esta em vigor e o que espera pela segunda pessoa
autorizacao_propor         uma pessoa, com o documento; ainda nada muda
autorizacao_confirmar      outra pessoa, que escreve a mesma referencia e o SHA-256 do ficheiro que ela abriu; passa a valer
autorizacao_retirar        uma pessoa, e vale em menos de um minuto; ou desiste de uma proposta
v_transfer_audit           conta tambem as janelas ja fechadas: renovar uma autorizacao nao faz de cada chamada antiga uma violacao
```

**A porta exige todos os paises de um fornecedor**, porque a chamada nao escolhe de onde a servem. Um pais retirado continua por isso a
fecha-la, ate duas pessoas dizerem, numa autorizacao nova, que o fornecedor so trata estes dados no pais dela (`so_neste_pais`).

**A linha e global** (`tenant_id` nulo): a regra da `porta.py` serve-a a todas as lojas, e a decisao propria de uma loja continua a
tapa-la. Nao se grava nada ao criar uma loja.

**A base nao sabe se o documento e verdadeiro.** Exige que duas pessoas digam a mesma referencia e tenham o mesmo ficheiro.

## O `downgrade`

Tira o que acrescentou, e com a tabela perde-se quem registou cada autorizacao. As linhas da `tenant_destinations` ficam como estao: a
que valia continua a valer, e depois de subir outra vez a lista mostra-a «sem registo», e retira-se da mesma maneira.
"""

from __future__ import annotations

from alembic import op

revision = "0198"
down_revision = "0185"
branch_labels = None
depends_on = None
# So acrescenta.
fase = "expand"

AUTORIZACOES = "platform.destination_authorization"
DESTINOS = "platform.tenant_destinations"
LER = "platform.autorizacoes_ler()"
PROPOR = "platform.autorizacao_propor(text, text, text, text, date, bytea, text, boolean, boolean, boolean, text)"
CONFIRMAR = "platform.autorizacao_confirmar(uuid, text, bytea, text)"
RETIRAR = "platform.autorizacao_retirar(uuid, text, text)"
VISTA = "platform.v_transfer_audit"
#: As da vista (`0036`).
DE_MODELO = "'conversa', 'embeddings', 'visao'"

OPERADOR = "'^[a-z][a-z0-9-]{1,31}$'"
VIVAS = "'proposta', 'em_vigor'"


def upgrade() -> None:
    _autorizacoes()
    # O dono das funcoes e NOBYPASSRLS: escreve so linhas globais, e so dentro delas.
    op.execute(
        f"CREATE POLICY destinos_da_apd ON {DESTINOS} FOR ALL TO kamba_migrator "
        "USING (tenant_id IS NULL AND current_setting('app.escrita_destinos', true) = 'on') "
        "WITH CHECK (tenant_id IS NULL AND current_setting('app.escrita_destinos', true) = 'on')"
    )
    _ler()
    _propor()
    _confirmar()
    _retirar()
    _vista(
        f"""
                      OR (d.tenant_id IS NULL AND EXISTS (
                            SELECT 1 FROM {AUTORIZACOES} a
                             WHERE a.provider = d.provider AND a.country = d.country AND a.purpose = d.purpose
                               AND a.confirmada_em <= c.ts AND (a.retirada_em IS NULL OR a.retirada_em > c.ts)))"""
    )


def _vista(janelas_fechadas: str) -> None:
    """A da `0036`, com mais uma maneira de um destino estar autorizado no instante da chamada."""
    op.execute(
        f"""
        CREATE OR REPLACE VIEW {VISTA}
          WITH (security_invoker = true) AS
          SELECT c.id, c.ts, c.tenant_id, c.fornecedor, c.modelo, c.papel,
                 c.resultado
            FROM dat.llm_call_log c
           WHERE c.resultado <> 'destino_negado'
             AND (
               NOT EXISTS (
                 SELECT 1
                   FROM {DESTINOS} d
                  WHERE d.provider = c.fornecedor
                    AND d.purpose IN ({DE_MODELO})
                    AND (d.tenant_id = c.tenant_id
                         OR (d.tenant_id IS NULL
                             AND NOT EXISTS (
                               SELECT 1
                                 FROM {DESTINOS} e
                                WHERE e.tenant_id = c.tenant_id
                                  AND e.provider = c.fornecedor
                                  AND e.purpose IN ({DE_MODELO})
                             )))
               )
               OR EXISTS (
                 SELECT 1
                   FROM {DESTINOS} d
                  WHERE d.provider = c.fornecedor
                    AND d.purpose IN ({DE_MODELO})
                    AND (d.tenant_id = c.tenant_id
                         OR (d.tenant_id IS NULL
                             AND NOT EXISTS (
                               SELECT 1
                                 FROM {DESTINOS} e
                                WHERE e.tenant_id = c.tenant_id
                                  AND e.provider = c.fornecedor
                                  AND e.purpose IN ({DE_MODELO})
                             )))
                    AND NOT (
                      (d.apd_ref IS NOT NULL
                       AND d.autorizado_em IS NOT NULL
                       AND d.autorizado_em <= c.ts
                       AND (d.revogado_em IS NULL OR d.revogado_em > c.ts)){janelas_fechadas}
                    )
               )
             )
        """
    )


def _autorizacoes() -> None:
    op.execute(
        f"""
        CREATE TABLE {AUTORIZACOES} (
          authorization_id uuid CONSTRAINT destination_authorization_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          provider         text NOT NULL CONSTRAINT destination_authorization_provider_ck CHECK (provider ~ '^[a-z][a-z0-9_-]{{1,62}}$'),
          country          text NOT NULL CONSTRAINT destination_authorization_country_ck CHECK (country ~ '^[A-Z]{{2}}$'),
          purpose          text NOT NULL,
          apd_ref          text NOT NULL
                           CONSTRAINT destination_authorization_apd_ref_ck CHECK (apd_ref ~ '^[A-Za-z0-9][A-Za-z0-9._/:-]{{4,127}}$'),
          apd_data         date NOT NULL,
          documento_sha256 bytea NOT NULL
                           CONSTRAINT destination_authorization_documento_sha256_ck CHECK (octet_length(documento_sha256) = 32),
          contrato_ref     text NOT NULL
                           CONSTRAINT destination_authorization_contrato_ref_ck CHECK (length(btrim(contrato_ref)) BETWEEN 5 AND 120),
          so_neste_pais    boolean NOT NULL,
          estado           text NOT NULL DEFAULT 'proposta'
                           CONSTRAINT destination_authorization_estado_ck CHECK (estado IN ('proposta', 'em_vigor', 'desistida', 'retirada')),
          proposta_por     text NOT NULL CONSTRAINT destination_authorization_proposta_por_ck CHECK (proposta_por ~ {OPERADOR}),
          proposta_em      timestamptz NOT NULL DEFAULT now(),
          confirmada_por   text CONSTRAINT destination_authorization_confirmada_por_ck CHECK (confirmada_por ~ {OPERADOR}),
          confirmada_em    timestamptz,
          retirada_por     text CONSTRAINT destination_authorization_retirada_por_ck CHECK (retirada_por ~ {OPERADOR}),
          retirada_nota    text,
          retirada_em      timestamptz,
          -- So vale, e so valeu, o que outra pessoa confirmou.
          CONSTRAINT destination_authorization_confirmada_ck CHECK (
            num_nonnulls(confirmada_por, confirmada_em) IN (0, 2)
            AND (confirmada_por IS NULL OR confirmada_por <> proposta_por)
            AND (estado NOT IN ('em_vigor', 'retirada') OR confirmada_por IS NOT NULL)),
          CONSTRAINT destination_authorization_retirada_ck CHECK (
            num_nonnulls(retirada_por, retirada_nota, retirada_em) = CASE WHEN estado IN ('desistida', 'retirada') THEN 3 ELSE 0 END)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX destination_authorization_viva_uq ON {AUTORIZACOES} (provider, country, purpose) WHERE estado IN ({VIVAS})"
    )
    op.execute(
        f"COMMENT ON TABLE {AUTORIZACOES} IS "
        "'As autorizacoes da APD para mandar dados a um fornecedor, para todas as lojas (KAM-558): a referencia, a data e o SHA-256 do "
        "documento, e as duas pessoas que o tem. A que vale esta tambem na tenant_destinations, que e a que a porta le.'"
    )
    op.execute(f"REVOKE ALL ON {AUTORIZACOES} FROM PUBLIC")
    # Os dois que leem a `v_transfer_audit`, que corre com os privilegios de quem a le.
    op.execute(f"GRANT SELECT ON {AUTORIZACOES} TO kamba_audit, kamba_batch")


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          WITH fechadas AS (
            SELECT d.provider, d.purpose, string_agg(d.country, ', ' ORDER BY d.country) AS paises
              FROM {DESTINOS} d WHERE d.tenant_id IS NULL AND (d.status <> 'autorizado' OR d.apd_ref IS NULL)
             GROUP BY d.provider, d.purpose),
          linhas AS (
            SELECT a.authorization_id AS id, a.provider, a.country, a.purpose, a.apd_ref, a.apd_data,
                   left(encode(a.documento_sha256, 'hex'), 8) AS sha256, a.contrato_ref, a.so_neste_pais, a.estado, a.proposta_por,
                   a.confirmada_por, a.proposta_em AS desde
              FROM {AUTORIZACOES} a WHERE a.estado IN ({VIVAS})
            UNION ALL
            -- O que a porta le e nenhuma pessoa registou aqui: escrito por outro caminho, ou antes de esta revisao descer.
            SELECT d.id, d.provider, d.country, d.purpose, d.apd_ref, NULL, NULL, d.contrato_ref, NULL, 'sem_registo', NULL, NULL,
                   d.autorizado_em
              FROM {DESTINOS} d
             WHERE d.tenant_id IS NULL AND d.status = 'autorizado' AND NOT EXISTS (
                   SELECT 1 FROM {AUTORIZACOES} a WHERE a.provider = d.provider AND a.country = d.country AND a.purpose = d.purpose
                      AND a.estado = 'em_vigor'))
          SELECT coalesce(jsonb_agg(jsonb_build_object(
                   'id', l.id, 'fornecedor', l.provider, 'pais', l.country, 'finalidade', l.purpose, 'apd_ref', l.apd_ref,
                   'apd_data', l.apd_data, 'sha256', l.sha256, 'contrato', l.contrato_ref, 'so_neste_pais', l.so_neste_pais,
                   'estado', l.estado, 'propos', l.proposta_por, 'confirmou', l.confirmada_por, 'fechada_por', f.paises,
                   'segundos', extract(epoch FROM now() - l.desde)::bigint) ORDER BY l.desde), '[]'::jsonb)
            FROM linhas l LEFT JOIN fechadas f ON f.provider = l.provider AND f.purpose = l.purpose
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'As autorizacoes da APD em vigor, e as que esperam pela segunda pessoa (KAM-558). Do SHA-256 so o principio: quem confirma "
        "tira o dele do documento que abriu. SECURITY DEFINER porque o kamba_breakglass nao le tabelas.'"
    )
    _so_para_a_consola(LER)


def _propor() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.autorizacao_propor(p_fornecedor text, p_pais text, p_finalidade text, p_apd_ref text, p_apd_data date,
                                                    p_sha256 bytea, p_contrato text, p_retencao_zero boolean, p_sem_treino boolean,
                                                    p_so_neste_pais boolean, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_estado text;
        BEGIN
          IF p_retencao_zero IS NOT TRUE OR p_sem_treino IS NOT TRUE THEN
            RETURN 'autorizacao_sem_garantias';
          ELSIF p_apd_data IS NULL OR p_apd_data > (now() AT TIME ZONE 'Africa/Luanda')::date THEN
            RETURN 'autorizacao_sem_data';
          END IF;
          -- Um par de cada vez: duas propostas ao mesmo tempo passam uma a uma.
          PERFORM pg_advisory_xact_lock(hashtextextended('{AUTORIZACOES}:' || concat_ws(chr(31), p_fornecedor, p_pais, p_finalidade), 0));
          SELECT a.estado INTO v_estado FROM {AUTORIZACOES} a
           WHERE a.provider = p_fornecedor AND a.country = p_pais AND a.purpose = p_finalidade AND a.estado IN ({VIVAS});
          IF v_estado = 'proposta' THEN
            RETURN 'autorizacao_ja_proposta';
          ELSIF v_estado = 'em_vigor' THEN
            RETURN 'autorizacao_ja_vale';
          END IF;
          INSERT INTO {AUTORIZACOES} (provider, country, purpose, apd_ref, apd_data, documento_sha256, contrato_ref, so_neste_pais,
                                       proposta_por)
          VALUES (p_fornecedor, p_pais, p_finalidade, p_apd_ref, p_apd_data, p_sha256, btrim(p_contrato), p_so_neste_pais,
                  lower(btrim(p_operador)));
          RETURN 'autorizacao_proposta';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROPOR} IS "
        "'Uma pessoa da KAMBA propoe uma autorizacao da APD, com a referencia, a data e o SHA-256 do documento (KAM-558). Nada muda "
        "ate outra pessoa a confirmar. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(PROPOR)


def _confirmar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.autorizacao_confirmar(p_autorizacao uuid, p_apd_ref text, p_sha256 bytea, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_pedida   {AUTORIZACOES};
        BEGIN
          SELECT * INTO v_pedida FROM {AUTORIZACOES} a WHERE a.authorization_id = p_autorizacao FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'autorizacao_desconhecida';
          ELSIF v_pedida.estado <> 'proposta' THEN
            RETURN 'autorizacao_ja_decidida';
          ELSIF v_pedida.proposta_por = v_operador THEN
            RETURN 'autorizacao_mesma_pessoa';
          ELSIF p_apd_ref IS DISTINCT FROM v_pedida.apd_ref OR p_sha256 IS DISTINCT FROM v_pedida.documento_sha256 THEN
            RETURN 'autorizacao_nao_bate';
          END IF;
          UPDATE {AUTORIZACOES} SET estado = 'em_vigor', confirmada_por = v_operador, confirmada_em = now()
           WHERE authorization_id = v_pedida.authorization_id;
          PERFORM set_config('app.escrita_destinos', 'on', true);
          -- Uma linha que ja la esteja (por tratar, negada ou retirada) passa a dizer o que este documento diz.
          INSERT INTO {DESTINOS} AS d (tenant_id, provider, country, purpose, status, apd_ref, contrato_ref, retencao_zero, sem_treino,
                                       autorizado_em)
          VALUES (NULL, v_pedida.provider, v_pedida.country, v_pedida.purpose, 'autorizado', v_pedida.apd_ref, v_pedida.contrato_ref,
                  true, true, now())
          ON CONFLICT ON CONSTRAINT tenant_destinations_destino_uk DO UPDATE
             SET status = 'autorizado', apd_ref = excluded.apd_ref, contrato_ref = excluded.contrato_ref, retencao_zero = true,
                 sem_treino = true, autorizado_em = excluded.autorizado_em, revogado_em = NULL, atualizado_at = now();
          -- So os que foram retirados. Um pais negado, por tratar ou em vigor nao sai por uma pessoa dizer que ja nao conta.
          IF v_pedida.so_neste_pais THEN
            DELETE FROM {DESTINOS} d
             WHERE d.tenant_id IS NULL AND d.provider = v_pedida.provider AND d.purpose = v_pedida.purpose
               AND d.country <> v_pedida.country AND d.status = 'revogado';
          END IF;
          PERFORM set_config('app.escrita_destinos', 'off', true);
          IF EXISTS (SELECT 1 FROM {DESTINOS} d
                      WHERE d.tenant_id IS NULL AND d.provider = v_pedida.provider AND d.purpose = v_pedida.purpose
                        AND (d.status <> 'autorizado' OR d.apd_ref IS NULL)) THEN
            RETURN 'autorizacao_fechada_por_outro_pais';
          END IF;
          RETURN 'autorizacao_em_vigor';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR} IS "
        "'Outra pessoa da KAMBA, com o mesmo documento da APD, poe a autorizacao em vigor para todas as lojas (KAM-558). So o "
        "kamba_breakglass a executa.'"
    )
    _so_para_a_consola(CONFIRMAR)


def _retirar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.autorizacao_retirar(p_autorizacao uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_pedida {AUTORIZACOES};
          v_havia  boolean;
        BEGIN
          IF p_motivo IS NULL OR length(btrim(p_motivo)) NOT BETWEEN 5 AND 300 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 300 letras' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_pedida FROM {AUTORIZACOES} a WHERE a.authorization_id = p_autorizacao FOR UPDATE;
          IF NOT FOUND THEN
            -- Uma linha «sem registo»: quem a retira fica no diario da consola.
            PERFORM set_config('app.escrita_destinos', 'on', true);
            UPDATE {DESTINOS} d
               SET status = 'revogado', revogado_em = greatest(clock_timestamp(), d.autorizado_em + interval '1 microsecond'),
                   atualizado_at = now()
             WHERE d.id = p_autorizacao AND d.tenant_id IS NULL AND d.status = 'autorizado' AND NOT EXISTS (
                   SELECT 1 FROM {AUTORIZACOES} a WHERE a.provider = d.provider AND a.country = d.country AND a.purpose = d.purpose
                      AND a.estado = 'em_vigor');
            v_havia := FOUND;
            PERFORM set_config('app.escrita_destinos', 'off', true);
            RETURN CASE WHEN v_havia THEN 'autorizacao_retirada' ELSE 'autorizacao_desconhecida' END;
          ELSIF v_pedida.estado NOT IN ({VIVAS}) THEN
            RETURN 'autorizacao_ja_decidida';
          END IF;
          UPDATE {AUTORIZACOES}
             SET estado = CASE v_pedida.estado WHEN 'proposta' THEN 'desistida' ELSE 'retirada' END,
                 retirada_por = lower(btrim(p_operador)), retirada_nota = btrim(p_motivo), retirada_em = now()
           WHERE authorization_id = v_pedida.authorization_id;
          IF v_pedida.estado = 'proposta' THEN
            RETURN 'autorizacao_desistida';
          END IF;
          PERFORM set_config('app.escrita_destinos', 'on', true);
          UPDATE {DESTINOS} d
             SET status = 'revogado', revogado_em = greatest(clock_timestamp(), d.autorizado_em + interval '1 microsecond'),
                 atualizado_at = now()
           WHERE d.tenant_id IS NULL AND d.provider = v_pedida.provider AND d.country = v_pedida.country
             AND d.purpose = v_pedida.purpose AND d.status = 'autorizado';
          PERFORM set_config('app.escrita_destinos', 'off', true);
          RETURN 'autorizacao_retirada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RETIRAR} IS "
        "'Uma pessoa da KAMBA retira uma autorizacao da APD, para todas as lojas, ou desiste de uma proposta (KAM-558). A porta "
        "deixa de a ler em 60 segundos. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(RETIRAR)


def _so_para_a_consola(funcao: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_breakglass")


def downgrade() -> None:
    _vista("")
    for funcao in (RETIRAR, CONFIRMAR, PROPOR, LER):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute(f"DROP POLICY destinos_da_apd ON {DESTINOS}")
    op.execute(f"DROP TABLE {AUTORIZACOES}")
