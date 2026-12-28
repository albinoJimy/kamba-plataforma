"""O que a Meta diz do numero da loja fica guardado, com a data de cada coisa (KAM-441).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O `account_update` e os outros avisos da Meta chegavam, registavam-se em `inbound_events`, e mais nada: um
numero restringido continuava a enviar, e um desligado continuava `ativo`.

## O que muda

```text
tenant_channels.avisos_meta      por assunto: se esta em vigor, desde quando, ate quando, e porque
channel_quality_log              aceita os tres eventos que faltavam
channel_coexistence              aceita os motivos de desligamento que nao trazem um dos seis
canais_do_waba, canais_com_aviso as duas perguntas que se fazem sem saber a loja
loja_a_encerrar                  a Meta repor a conta nao volta a ligar uma loja que se encerra
agr_vendedor                     subscreve o channel.updated, que avisa o dono
```

**Porque a data por assunto.** A Meta repete um aviso ate sete dias e nao promete ordem. Um estado so, sem
data, deixava uma restricao antiga desfazer o levantamento que chegou antes dela. E nenhum aviso diz que uma
restricao acabou: so a `expiration` o diz, e por isso o `ate` tambem se guarda.

**Porque duas funcoes `SECURITY DEFINER` e nao um `GRANT`.** O aviso traz o `waba_id` e nao o
`phone_number_id`, e o `kamba_resolver` nao le o `waba_id`: o `test_nao_le_o_que_nao_precisa` recusa-o de
proposito. A funcao responde a uma pergunta so, sobre um `waba_id` que quem pergunta ja tem. A politica
`avisos_da_meta` deixa o dono delas ver os canais, e so com a variavel que elas ligam (a forma da `0142`).

## O `downgrade`

Tira o que acrescentou, com os registos e os avisos destes tipos, que so ela tem. Um canal desligado por um
motivo novo **continua desligado**, sem motivo na `channel_coexistence`.
"""

from __future__ import annotations

from alembic import op

revision = "0168"
down_revision = "0175"
branch_labels = None
depends_on = None
# So acrescenta e so alarga listas: a versao anterior da aplicacao nao le a coluna nem chama as funcoes.
fase = "expand"

CANAIS = "platform.tenant_channels"
COLUNA = "avisos_meta"
POLITICA = "avisos_da_meta"
VARIAVEL = "app.leitura_avisos_da_meta"
DO_WABA = "platform.canais_do_waba(text)"
COM_AVISO = "platform.canais_com_aviso()"
A_ENCERRAR = "platform.loja_a_encerrar()"
TIPO = "channel.updated"
#: Os cinco literais como cadeias: o ensaio do AGR le esta constante e compara-a com o `registry/`.
LINHAS = (("agr_vendedor", "channel.updated", "2", "transacao", "false"),)

EVENTOS_ANTES = (
    "'phone_number_quality_update', 'business_capability_update', "
    "'account_alerts', 'message_template_quality_update'"
)
EVENTOS_NOVOS = "'account_update', 'message_template_status_update', 'template_category_update'"
MOTIVOS_ANTES = (
    "'primary_inactivity', 'companion_inactivity', 'business_downgrade', "
    "'change_number', 'user_re_registered', 'account_disconnected'"
)
#: Os que nao trazem um dos seis: a Meta diz que o `disconnection_info` pode faltar, e os outros sao eventos.
MOTIVOS_NOVOS = (
    "'partner_removed', 'app_uninstalled', 'account_offboarded', 'account_deleted', 'account_disabled'"
)


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {CANAIS} ADD COLUMN {COLUNA} jsonb NOT NULL DEFAULT '{{}}'::jsonb "
        "CONSTRAINT tenant_channels_avisos_meta_ck CHECK (jsonb_typeof(avisos_meta) = 'object')"
    )
    op.execute(
        f"COMMENT ON COLUMN {CANAIS}.{COLUNA} IS "
        "'O ultimo aviso da Meta por assunto (parceria, ligacao, conta, conta_em_risco, iniciar_conversas, "
        "responder, limites): activo, em (a data do aviso), ate e motivo. Um aviso mais antigo do que o guardado "
        "nao o muda (KAM-441). Sem dados pessoais.'"
    )
    op.execute(f"GRANT UPDATE ({COLUNA}) ON {CANAIS} TO kamba_app")
    _dominio("channel_quality_log", "channel_quality_log_evento_ck", "evento", f"{EVENTOS_ANTES}, {EVENTOS_NOVOS}")
    _dominio(
        "channel_coexistence", "channel_coexistence_motivo_ck", "motivo_desligamento",
        f"{MOTIVOS_ANTES}, {MOTIVOS_NOVOS}",
    )
    op.execute(
        f"CREATE POLICY {POLITICA} ON {CANAIS} FOR SELECT TO kamba_migrator "
        f"USING (current_setting('{VARIAVEL}', true) = 'on')"
    )
    _canais_do_waba()
    _canais_com_aviso()
    _loja_a_encerrar()
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
            f"VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)"
        )


def _dominio(tabela: str, restricao: str, coluna: str, valores: str) -> None:
    op.execute(f"ALTER TABLE platform.{tabela} DROP CONSTRAINT {restricao}")
    op.execute(f"ALTER TABLE platform.{tabela} ADD CONSTRAINT {restricao} CHECK ({coluna} IN ({valores}))")


def _canais_do_waba() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.canais_do_waba(p_waba_id text)
        RETURNS TABLE (tenant_id uuid, channel_id uuid, phone_number_id text)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('{VARIAVEL}', 'on', true);
          RETURN QUERY
            SELECT c.tenant_id, c.id, c.phone_number_id FROM platform.tenant_channels c
             WHERE c.waba_id = p_waba_id ORDER BY c.tenant_id, c.id;
          PERFORM set_config('{VARIAVEL}', 'off', true);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DO_WABA} IS "
        "'Os canais de uma conta do WhatsApp, de que loja for (KAM-441). O aviso da Meta traz o waba_id e nao o "
        "numero. SECURITY DEFINER porque o kamba_resolver nao le o waba_id, e continua a nao ler; so ele a executa.'"
    )
    _so_o_resolvedor(DO_WABA)


def _canais_com_aviso() -> None:
    # Um aviso sem prazo conta sete dias (proposta, o `SEM_PRAZO_MS` do core-ts): a Meta nao diz que o risco passou, e
    # uma loja que saiu nao pode deixar o alerta aceso para sempre.
    op.execute(
        f"""
        CREATE FUNCTION platform.canais_com_aviso()
        RETURNS TABLE (tipo text, canais integer)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('{VARIAVEL}', 'on', true);
          RETURN QUERY
            WITH assunto AS (
              SELECT c.id, a.key AS nome
                FROM platform.tenant_channels c CROSS JOIN LATERAL jsonb_each(c.avisos_meta) a
               WHERE c.estado IN ('pendente', 'ativo', 'restrito', 'desligado')
                 AND a.value ->> 'activo' = 'true'
                 AND coalesce((a.value ->> 'ate')::timestamptz, (a.value ->> 'em')::timestamptz + interval '7 days') > now()
                 AND (c.estado <> 'desligado' OR a.key IN ('parceria', 'ligacao', 'conta'))
            )
            SELECT t.tipo, (
                     CASE t.tipo
                       WHEN 'qualidade_vermelha' THEN
                         (SELECT count(*) FROM platform.tenant_channels c
                           WHERE c.estado IN ('ativo', 'restrito') AND c.quality_rating = 'red')
                       WHEN 'qualidade_amarela' THEN
                         (SELECT count(*) FROM platform.tenant_channels c
                           WHERE c.estado IN ('ativo', 'restrito') AND c.quality_rating = 'yellow')
                       WHEN 'desligado' THEN
                         (SELECT count(DISTINCT s.id) FROM assunto s
                           WHERE s.nome IN ('parceria', 'ligacao'))
                       ELSE (SELECT count(*) FROM assunto s WHERE s.nome = t.assunto)
                     END)::integer
              FROM (VALUES ('conta_desactivada', 'conta'), ('respostas_bloqueadas', 'responder'),
                           ('inicio_bloqueado', 'iniciar_conversas'), ('conta_em_risco', 'conta_em_risco'),
                           ('desligado', NULL), ('qualidade_vermelha', NULL),
                           ('qualidade_amarela', NULL)) AS t (tipo, assunto);
          PERFORM set_config('{VARIAVEL}', 'off', true);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {COM_AVISO} IS "
        "'Quantos numeros tem um aviso da Meta em vigor, por tipo, para a metrica e o alerta (KAM-441). So "
        "contagens, de todas as lojas. So o kamba_resolver a executa.'"
    )
    _so_o_resolvedor(COM_AVISO)


def _loja_a_encerrar() -> None:
    # O `kamba_app` nao le a `offboarding_run`, e continua a nao ler. O `FORCE` da RLS obriga tambem o dono da funcao:
    # sem o tenant no contexto, ela ve zero linhas.
    op.execute(
        f"""
        CREATE FUNCTION {A_ENCERRAR} RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT EXISTS (SELECT 1 FROM platform.offboarding_run r WHERE r.estado <> 'cancelada')
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {A_ENCERRAR} IS "
        "'Se a loja do contexto tem um encerramento em curso (KAM-441): a Meta repor a conta nao volta a ligar o "
        "numero dela. So sim ou nao; so o kamba_app a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {A_ENCERRAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {A_ENCERRAR} TO kamba_app")


def _so_o_resolvedor(funcao: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_resolver")


def downgrade() -> None:
    op.execute(f"DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = '{TIPO}'")
    for tabela, limpeza in (
        ("held_notices", f"DELETE FROM platform.held_notices WHERE tipo = '{TIPO}'"),
        ("channel_quality_log", f"DELETE FROM platform.channel_quality_log WHERE evento IN ({EVENTOS_NOVOS})"),
        (
            "channel_coexistence",
            "UPDATE platform.channel_coexistence SET motivo_desligamento = NULL, desligado_em = NULL "
            f"WHERE motivo_desligamento IN ({MOTIVOS_NOVOS})",
        ),
    ):
        op.execute(f"ALTER TABLE platform.{tabela} NO FORCE ROW LEVEL SECURITY")
        op.execute(limpeza)
        op.execute(f"ALTER TABLE platform.{tabela} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP FUNCTION {A_ENCERRAR}")
    op.execute(f"DROP FUNCTION {COM_AVISO}")
    op.execute(f"DROP FUNCTION {DO_WABA}")
    op.execute(f"DROP POLICY {POLITICA} ON {CANAIS}")
    _dominio("channel_coexistence", "channel_coexistence_motivo_ck", "motivo_desligamento", MOTIVOS_ANTES)
    _dominio("channel_quality_log", "channel_quality_log_evento_ck", "evento", EVENTOS_ANTES)
    op.execute(f"ALTER TABLE {CANAIS} DROP COLUMN {COLUNA}")
