"""Ao nivel 2 so chega a loja que duas pessoas da KAMBA dizem que existe, e onde (KAM-677).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

```text
store_visit            uma visita: quem a registou, a data, a morada e o que viu; quem a confirmou; quem a anulou
visitas_ler            as que esperam pela segunda pessoa, e as que valem
visita_registar        a primeira pessoa
visita_confirmar       a segunda, com outra chave
visita_anular          uma pessoa desiste de uma por confirmar; uma ja confirmada pede duas
trust_level_guardar    o nivel 2 pede uma visita confirmada, o nivel 1 antes dele, e o motivo `historico_independente`
trust_level_piloto_ck  sai. Era `CHECK (nivel < 2)`
```

**A proibicao nao desaparece, estreita-se.** As 20 vendas conta-as o recalculo (`packages/core-ts/src/confianca/niveis.ts`); a visita
exige-a tambem a base, para que nenhum outro caminho de escrita a dispense.

**Nada se apaga.** Nenhum papel tem `INSERT`, `UPDATE` nem `DELETE` na tabela: so as funcoes a escrevem, e cada passo fica nas colunas
dele. No encerramento da loja fica retida, como as decisoes de revisao.

**Uma visita anulada nao baixa a loja na mesma transaccao**: baixa-a a varredura das descidas do `onboarding-lote`, que corre a cada
minuto.

## O `downgrade`

**Recusa** com uma loja no nivel 2: a restricao de antes nao a aceita. Anulem-se as visitas dessas lojas, com duas pessoas, e a
varredura baixa-as ao 1. Com a tabela perde-se quem visitou cada loja; as linhas do `audit_log` ficam.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0235"
down_revision = "0234"
branch_labels = None
depends_on = None
# A versao anterior da aplicacao nunca escreve o nivel 2, e nao conhece a tabela nem as funcoes.
fase = "expand"

VISITAS = "platform.store_visit"
NIVEL = "platform.trust_level"
GUARDAR = "platform.trust_level_guardar()"
LER = "platform.visitas_ler()"
REGISTAR = "platform.visita_registar(uuid, date, text, text, text)"
CONFIRMAR = "platform.visita_confirmar(uuid, text, text)"
ANULAR = "platform.visita_anular(uuid, text, text)"

OPERADOR = "'^[a-z][a-z0-9-]{1,31}$'"
VIVAS = "'registada', 'confirmada'"

#: A subida ao 2, e cada escrita de quem la esta.
AO_MUDAR = """
            NEW.desde := CASE WHEN NEW.nivel <> OLD.nivel THEN now() ELSE OLD.desde END;"""
AO_MUDAR_NOVO = """
            IF NEW.nivel = 2 AND OLD.nivel <> 2
               AND (OLD.nivel <> 1 OR NEW.motivo <> 'historico_independente') THEN
              RAISE EXCEPTION 'trust_level: ao nivel 2 so se chega do 1, e por historico (KAM-677)'
                USING ERRCODE = 'check_violation';
            ELSIF NEW.nivel = 2 AND NOT EXISTS (SELECT 1 FROM platform.store_visit v
                                                 WHERE v.tenant_id = NEW.tenant_id AND v.estado = 'confirmada') THEN
              RAISE EXCEPTION 'trust_level: sem visita confirmada por duas pessoas nao ha nivel 2 (KAM-677)'
                USING ERRCODE = 'check_violation';
            END IF;
            NEW.desde := CASE WHEN NEW.nivel <> OLD.nivel THEN now() ELSE OLD.desde END;"""
AO_NASCER = """
            SELECT c.id INTO v_caso FROM platform.onboarding_case c WHERE c.tenant_id = NEW.tenant_id;"""
AO_NASCER_NOVO = """
            IF NEW.nivel = 2 THEN
              RAISE EXCEPTION 'trust_level: nenhuma loja nasce no nivel 2 (KAM-677)'
                USING ERRCODE = 'check_violation';
            END IF;
            SELECT c.id INTO v_caso FROM platform.onboarding_case c WHERE c.tenant_id = NEW.tenant_id;"""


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


def upgrade() -> None:
    _visitas()
    _ler()
    _registar()
    _confirmar()
    _anular()
    _trocar(GUARDAR, AO_MUDAR, AO_MUDAR_NOVO)
    _trocar(GUARDAR, AO_NASCER, AO_NASCER_NOVO)
    op.execute(f"ALTER TABLE {NIVEL} DROP CONSTRAINT trust_level_piloto_ck")
    op.execute(
        f"COMMENT ON TABLE {NIVEL} IS "
        "'Nivel de confianca e tecto por pedido de cada tenant (KAM-096). So nasce "
        "com o K1 completo; ao nivel 2 so se chega do 1, por historico e com uma visita confirmada (KAM-677). Escreve o "
        "kamba_batch, cada alteracao vai ao audit_log (trust.tecto). A cobranca de encomenda acima "
        "do tecto e recusada pelo trigger payment_charges_dentro_do_tecto.'"
    )


def _visitas() -> None:
    op.execute(
        f"""
        CREATE TABLE {VISITAS} (
          visit_id         uuid CONSTRAINT store_visit_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL,
          estado           text NOT NULL DEFAULT 'registada'
                           CONSTRAINT store_visit_estado_ck CHECK (estado IN ('registada', 'confirmada', 'desistida', 'anulada')),
          visitada_em      date NOT NULL,
          morada           text NOT NULL CONSTRAINT store_visit_morada_ck CHECK (length(btrim(morada)) BETWEEN 5 AND 200),
          o_que_viu        text NOT NULL CONSTRAINT store_visit_o_que_viu_ck CHECK (length(btrim(o_que_viu)) BETWEEN 5 AND 300),
          registada_por    text NOT NULL CONSTRAINT store_visit_registada_por_ck CHECK (registada_por ~ {OPERADOR}),
          registada_em     timestamptz NOT NULL DEFAULT now(),
          confirmada_por   text CONSTRAINT store_visit_confirmada_por_ck CHECK (confirmada_por ~ {OPERADOR}),
          confirmada_nota  text,
          confirmada_em    timestamptz,
          anular_por       text CONSTRAINT store_visit_anular_por_ck CHECK (anular_por ~ {OPERADOR}),
          anular_nota      text,
          anular_em        timestamptz,
          anulada_por      text CONSTRAINT store_visit_anulada_por_ck CHECK (anulada_por ~ {OPERADOR}),
          anulada_nota     text,
          anulada_em       timestamptz,
          CONSTRAINT store_visit_tenant_fk FOREIGN KEY (tenant_id) REFERENCES platform.tenants (id),
          -- So vale, e so valeu, a que outra pessoa confirmou.
          CONSTRAINT store_visit_confirmada_ck CHECK (
            num_nonnulls(confirmada_por, confirmada_nota, confirmada_em) = CASE WHEN estado IN ('confirmada', 'anulada') THEN 3 ELSE 0 END
            AND (confirmada_por IS NULL OR confirmada_por <> registada_por)),
          -- Quem desiste de uma por confirmar fica no `anular_*`; uma que valeu pede duas pessoas para deixar de valer.
          CONSTRAINT store_visit_anular_ck CHECK (
            num_nonnulls(anular_por, anular_nota, anular_em) IN (0, 3)
            AND (estado <> 'registada' OR anular_por IS NULL)
            AND (estado NOT IN ('desistida', 'anulada') OR anular_por IS NOT NULL)),
          CONSTRAINT store_visit_anulada_ck CHECK (
            num_nonnulls(anulada_por, anulada_nota, anulada_em) = CASE WHEN estado = 'anulada' THEN 3 ELSE 0 END
            AND (anulada_por IS NULL OR anulada_por <> anular_por))
        )
        """
    )
    op.execute(f"CREATE UNIQUE INDEX store_visit_viva_uq ON {VISITAS} (tenant_id) WHERE estado IN ({VIVAS})")
    op.execute(
        f"COMMENT ON TABLE {VISITAS} IS "
        "'As visitas da KAMBA a uma loja (KAM-677): quem a registou, quando foi, a morada e o que viu; quem a confirmou; e quem a "
        "anulou. Sem uma confirmada, a loja nao chega ao nivel 2. So as funcoes da consola a escrevem, e nada se apaga.'"
    )
    rls.enable_tenant_rls("store_visit")
    # A lista le-se sem loja no contexto, e as decisoes acham a loja pelo id da visita: so dentro das funcoes.
    op.execute(
        f"CREATE POLICY visitas ON {VISITAS} FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.leitura_visitas', true) = 'on')"
    )
    op.execute(f"REVOKE ALL ON {VISITAS} FROM PUBLIC")
    # O recalculo, a guarda do nivel e o painel so perguntam se ha uma que valha.
    op.execute(f"GRANT SELECT (tenant_id, estado) ON {VISITAS} TO kamba_batch, kamba_app")


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_vivas  {VISITAS}[];
          v_visita {VISITAS};
          v_linha  jsonb;
          v_tudo   jsonb := '[]'::jsonb;
        BEGIN
          PERFORM set_config('app.leitura_visitas', 'on', true);
          SELECT array_agg(v ORDER BY v.registada_em) INTO v_vivas FROM {VISITAS} v WHERE v.estado IN ({VIVAS});
          PERFORM set_config('app.leitura_visitas', 'off', true);
          FOREACH v_visita IN ARRAY coalesce(v_vivas, ARRAY[]::{VISITAS}[]) LOOP
            PERFORM set_config('app.tenant_id', v_visita.tenant_id::text, true);
            SELECT jsonb_build_object(
                     'id', v_visita.visit_id, 'loja', v_visita.tenant_id, 'nome', t.nome,
                     'nivel', (SELECT n.nivel FROM {NIVEL} n WHERE n.tenant_id = v_visita.tenant_id),
                     'estado', v_visita.estado, 'visitada_em', v_visita.visitada_em, 'morada', v_visita.morada,
                     'o_que_viu', v_visita.o_que_viu, 'registou', v_visita.registada_por,
                     'segundos', extract(epoch FROM now() - v_visita.registada_em)::bigint,
                     'confirmou', v_visita.confirmada_por, 'confirmada_nota', v_visita.confirmada_nota,
                     'quer_anular', v_visita.anular_por, 'anular_nota', v_visita.anular_nota,
                     'anular_segundos', extract(epoch FROM now() - v_visita.anular_em)::bigint)
              INTO v_linha FROM platform.tenants t
             WHERE t.id = v_visita.tenant_id AND t.estado <> 'encerrado' AND t.deleted_at IS NULL;
            -- A morada de uma loja que ja saiu nao se mostra.
            CONTINUE WHEN NOT FOUND;
            v_tudo := v_tudo || jsonb_build_array(v_linha);
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'As visitas a lojas que esperam pela segunda pessoa, e as que valem (KAM-677). SECURITY DEFINER porque o kamba_breakglass "
        "nao le tabelas; so ele a executa.'"
    )
    _so_para_a_consola(LER)


def _registar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.visita_registar(p_loja uuid, p_dia date, p_morada text, p_o_que_viu text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_nova     uuid;
        BEGIN
          {_quem("quem regista")}
          {_texto("a morada", "p_morada", 200)}
          {_texto("o que se viu", "p_o_que_viu", 300)}
          IF p_dia IS NULL OR p_dia > (now() AT TIME ZONE 'Africa/Luanda')::date THEN
            RETURN 'visita_sem_data';
          END IF;
          PERFORM set_config('app.tenant_id', p_loja::text, true);
          IF NOT EXISTS (SELECT 1 FROM platform.tenants t
                          WHERE t.id = p_loja AND t.estado <> 'encerrado' AND t.deleted_at IS NULL) THEN
            RETURN 'visita_sem_loja';
          END IF;
          INSERT INTO {VISITAS} (tenant_id, visitada_em, morada, o_que_viu, registada_por)
          VALUES (p_loja, p_dia, btrim(p_morada), btrim(p_o_que_viu), v_operador)
          ON CONFLICT (tenant_id) WHERE estado IN ({VIVAS}) DO NOTHING
          RETURNING visit_id INTO v_nova;
          IF v_nova IS NULL THEN
            RETURN 'visita_ja_ha';
          END IF;
          {_rasto("p_loja", "v_nova", "'registada'", "p_dia::text || chr(31) || p_morada || chr(31) || p_o_que_viu")}
          RETURN 'visita_registada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {REGISTAR} IS "
        "'Uma pessoa da KAMBA regista que foi a uma loja: o dia, a morada e o que viu (KAM-677). Nada muda ate outra pessoa a "
        "confirmar. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(REGISTAR)


def _confirmar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.visita_confirmar(p_visita uuid, p_nota text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_visita   {VISITAS};
        BEGIN
          {_quem("quem confirma")}
          {_texto("o que confirmou", "p_nota", 300)}
          {_achar()}
          IF v_visita.visit_id IS NULL THEN
            RETURN 'visita_desconhecida';
          ELSIF v_visita.estado <> 'registada' THEN
            RETURN 'visita_ja_decidida';
          ELSIF v_visita.registada_por = v_operador THEN
            RETURN 'visita_mesma_pessoa';
          ELSIF NOT EXISTS (SELECT 1 FROM platform.tenants t
                             WHERE t.id = v_visita.tenant_id AND t.estado <> 'encerrado' AND t.deleted_at IS NULL) THEN
            RETURN 'visita_sem_loja';
          END IF;
          UPDATE {VISITAS} SET estado = 'confirmada', confirmada_por = v_operador, confirmada_nota = btrim(p_nota), confirmada_em = now()
           WHERE visit_id = v_visita.visit_id;
          {_rasto("v_visita.tenant_id", "v_visita.visit_id", "'confirmada'", "p_nota")}
          RETURN 'visita_confirmada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR} IS "
        "'Outra pessoa da KAMBA confirma a visita que a primeira registou, e diz como (KAM-677). So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(CONFIRMAR)


def _anular() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.visita_anular(p_visita uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_visita   {VISITAS};
        BEGIN
          {_quem("quem anula")}
          {_texto("o motivo", "p_motivo", 300)}
          {_achar()}
          IF v_visita.visit_id IS NULL THEN
            RETURN 'visita_desconhecida';
          ELSIF v_visita.estado NOT IN ({VIVAS}) THEN
            RETURN 'visita_ja_decidida';
          ELSIF v_visita.anular_por = v_operador THEN
            RETURN 'visita_mesma_pessoa';
          ELSIF v_visita.anular_por IS NULL THEN
            UPDATE {VISITAS}
               SET estado = CASE v_visita.estado WHEN 'registada' THEN 'desistida' ELSE v_visita.estado END,
                   anular_por = v_operador, anular_nota = btrim(p_motivo), anular_em = now()
             WHERE visit_id = v_visita.visit_id;
            {_rasto("v_visita.tenant_id", "v_visita.visit_id", "'anular'", "p_motivo")}
            RETURN CASE v_visita.estado WHEN 'registada' THEN 'visita_desistida' ELSE 'visita_falta_outra' END;
          END IF;
          UPDATE {VISITAS} SET estado = 'anulada', anulada_por = v_operador, anulada_nota = btrim(p_motivo), anulada_em = now()
           WHERE visit_id = v_visita.visit_id;
          {_rasto("v_visita.tenant_id", "v_visita.visit_id", "'anulada'", "p_motivo")}
          RETURN 'visita_anulada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ANULAR} IS "
        "'Uma pessoa da KAMBA desiste de uma visita por confirmar; uma ja confirmada so deixa de valer com duas (KAM-677). O nivel da "
        "loja baixa na varredura seguinte do recalculo. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(ANULAR)


def _quem(quem: str) -> str:
    return f"""IF v_operador IS NULL OR v_operador !~ {OPERADOR} THEN
            RAISE EXCEPTION '{quem} tem de ter identidade' USING ERRCODE = 'check_violation';
          END IF;"""


def _texto(nome: str, valor: str, maximo: int) -> str:
    return f"""IF {valor} IS NULL OR length(btrim({valor})) NOT BETWEEN 5 AND {maximo} OR {valor} ~ '([0-9][ .-]*){{9}}' THEN
            RAISE EXCEPTION '{nome} leva 5 a {maximo} letras, sem telefone nem IBAN' USING ERRCODE = 'check_violation';
          END IF;"""


def _achar() -> str:
    """A visita, trancada: da loja dela sai o contexto em que se escreve."""
    return f"""PERFORM set_config('app.leitura_visitas', 'on', true);
          SELECT * INTO v_visita FROM {VISITAS} v WHERE v.visit_id = p_visita;
          PERFORM set_config('app.leitura_visitas', 'off', true);
          PERFORM set_config('app.tenant_id', CASE WHEN v_visita.tenant_id IS NULL THEN '' ELSE v_visita.tenant_id::text END, true);
          SELECT * INTO v_visita FROM {VISITAS} v WHERE v.visit_id = p_visita FOR UPDATE;"""


def _rasto(loja: str, visita: str, passo: str, conteudo: str) -> str:
    return f"""PERFORM platform.audit_append(
            {loja}, 'staff', v_operador, 'review.acesso', 'store_visit', {visita}::text || ':' || {passo}, NULL,
            sha256(convert_to({visita}::text || chr(31) || {passo} || chr(31) || {conteudo}, 'UTF8')));"""


def _so_para_a_consola(funcao: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_breakglass")


def downgrade() -> None:
    """Desce, e **recusa** com uma loja no nivel 2."""
    op.execute(f"ALTER TABLE {NIVEL} NO FORCE ROW LEVEL SECURITY")
    lojas = op.get_bind().exec_driver_sql("SELECT count(*) FROM platform.trust_level WHERE nivel = 2").scalar_one()
    op.execute(f"ALTER TABLE {NIVEL} FORCE ROW LEVEL SECURITY")
    if lojas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {lojas} loja(s) no nivel 2, e a restricao de antes nao as aceita. Anulem, com duas "
            "pessoas, as visitas delas, e a varredura do onboarding-lote baixa-as ao nivel 1."
        )
    op.execute(f"ALTER TABLE {NIVEL} ADD CONSTRAINT trust_level_piloto_ck CHECK (nivel < 2)")
    _trocar(GUARDAR, AO_NASCER_NOVO, AO_NASCER)
    _trocar(GUARDAR, AO_MUDAR_NOVO, AO_MUDAR)
    op.execute(
        f"COMMENT ON TABLE {NIVEL} IS "
        "'Nivel de confianca e tecto por pedido de cada tenant (KAM-096). So nasce "
        "com o K1 completo; o nivel 2 nao se atribui no Piloto. Escreve o kamba_batch, "
        "cada alteracao vai ao audit_log (trust.tecto). A cobranca de encomenda acima "
        "do tecto e recusada pelo trigger payment_charges_dentro_do_tecto.'"
    )
    for funcao in (ANULAR, CONFIRMAR, REGISTAR, LER):
        op.execute(f"DROP FUNCTION {funcao}")
    rls.disable_tenant_rls("store_visit")
    op.execute(f"DROP TABLE {VISITAS}")
