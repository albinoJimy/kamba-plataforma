"""O dono e avisado da encomenda nova: a subscricao, e o indice dos avisos dele (KAM-434).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A tabela e a `platform.held_notices` da `0123` (KAM-475), com `destinatario = 'dono'`. As linhas
do dono gravam-se sempre, tambem as dos avisos que saem logo: a hora do ultimo e o que diz se os
seguintes esperam para sair juntos, e e dai que vem o indice. Os seis motivos que so elas tem entram na
lista fechada do `held_notices_motivo_ck`.

## As encomendas do ultimo dia

O reconciliador repoe os eventos das ultimas 24 horas que um consumidor subscreve e nao consumiu.
Sem mais nada, a subscricao nova anunciava ao dono, como novas, as encomendas de um dia inteiro:
as que ja existem ficam marcadas como consumidas (`SQL_JA_PASSADAS`).

**Entre esta revisao e o AGR novo**, uma encomenda nova chega a um AGR que nao conhece o tipo e
abre uma entrada na fila de mortos. Reprocessa-se depois, como nas outras subscricoes novas.

## O `downgrade`

**Recusa** se ha avisos por dar ao dono. Sem eles, apaga as linhas do dono, porque os motivos delas
nao cabem na lista da `0123`, a subscricao, pela chave primaria `(consumer, tipo)`, e o indice. **O
`upgrade` nao usa `ON CONFLICT`** na subscricao, pela razao da `0052`: uma linha ja presente era de
outra revisao. As marcas de consumo do `order.created` tiram-se: deixadas, o `downgrade` da `0005`
recusava-se por linhas que foi esta revisao que escreveu.

Assenta na `0125` da ficha do produto (KAM-388) quando ela entrar no lote.
"""

from __future__ import annotations

from alembic import op

revision = "0126"
down_revision = "0124"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le o indice nem recebe a subscricao.
fase = "expand"

TABELA = "platform.held_notices"

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma da `0052`.
LINHAS = (("agr_vendedor", "order.created", "1", "transacao", "false"),)

#: Dois dias: a janela do reconciliador, com folga.
SQL_JA_PASSADAS = """
    INSERT INTO platform.events_consumed
           (consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq)
    SELECT 'agr_vendedor', l.event_id, l.tenant_id, l.agregado_tipo, l.agregado_id, l.agregado_seq
      FROM platform.events_log l
     WHERE l.tipo = 'order.created' AND l.ocorrido_em > now() - interval '2 days'
        ON CONFLICT DO NOTHING
"""

#: Sem a subscricao, nenhuma destas marcas diz nada, e a subida seguinte volta a marcar as recentes.
SQL_DESMARCAR = """
    DELETE FROM platform.events_consumed c
     USING platform.events_log l
     WHERE c.consumer = 'agr_vendedor' AND l.event_id = c.event_id AND l.tipo = 'order.created'
"""


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_motivo_ck")
    op.execute(
        f"""
        ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_motivo_ck CHECK (motivo IN (
          'modo_humano', 'modo_dono', 'modo_pausada', 'passagem_a_espera', 'calado_no_envio',
          'conversa_voltou', 'substituido', 'ja_nao_e_verdade', 'tratado_pelo_colega',
          'sem_arquivo', 'janela_fechada', 'nao_saiu',
          'por_enviar', 'avisado', 'dono_sem_conversa', 'sem_contacto_do_dono',
          'dono_fora_do_assistente', 'dono_ja_sabe'
        ))
        """
    )
    op.execute(
        f"CREATE INDEX held_notices_dono_idx ON {TABELA} (tenant_id, estado, mudado_at) "
        "WHERE destinatario = 'dono'"
    )
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )
    # Com o `FORCE`, o dono das tabelas ve zero linhas (KAM-050).
    op.execute("ALTER TABLE platform.events_log NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.events_consumed NO FORCE ROW LEVEL SECURITY")
    op.execute(SQL_JA_PASSADAS)
    op.execute("ALTER TABLE platform.events_log FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.events_consumed FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Desce, e **recusa** se ha avisos por dar ao dono."""
    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")
    por_dar = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {TABELA} WHERE destinatario = 'dono' AND estado = 'guardado'"
    ).scalar_one()
    if por_dar:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {por_dar} aviso(s) por dar ao dono. "
            "Espere que saiam, ou avise quem falta antes de descer."
        )
    op.execute(f"DELETE FROM {TABELA} WHERE destinatario = 'dono'")
    op.execute(f"ALTER TABLE {TABELA} FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_motivo_ck")
    op.execute(
        f"""
        ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_motivo_ck CHECK (motivo IN (
          'modo_humano', 'modo_dono', 'modo_pausada', 'passagem_a_espera', 'calado_no_envio',
          'conversa_voltou', 'substituido', 'ja_nao_e_verdade', 'tratado_pelo_colega',
          'sem_arquivo', 'janela_fechada', 'nao_saiu'
        ))
        """
    )
    for consumer, tipo, _versao_max, _finalidade, _exige_ordem in LINHAS:
        op.execute(
            f"DELETE FROM platform.evt_subscricoes WHERE consumer = '{consumer}' AND tipo = '{tipo}'"
        )
    op.execute("ALTER TABLE platform.events_log NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.events_consumed NO FORCE ROW LEVEL SECURITY")
    op.execute(SQL_DESMARCAR)
    op.execute("ALTER TABLE platform.events_log FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.events_consumed FORCE ROW LEVEL SECURITY")
    op.execute("DROP INDEX platform.held_notices_dono_idx")
