"""KAM-607: o papel guarda no dominio fechado de dat.llm_call_log.papel.

O grau do perigo lia-se pelo papel `chat`, que em producao tem um segundo fornecedor por autorizar: a porta de destinos
pede os dois, e a chamada era sempre recusada. Passa a papel proprio, e sem esta revisao a linha de custo e de
transferencia dele era recusada pelo servidor (`23514`) e perdia-se em silencio, como a `0047` conta do `screening`.

O pai e a particao, o `NO FORCE` da contagem e a recusa do `downgrade` com linhas: pelas razoes escritas na `0047`.
"""

from __future__ import annotations

from alembic import op

revision = "0222"
down_revision = "0221"
branch_labels = None
depends_on = None
# So alarga a lista: a versao anterior nunca escreve o papel novo.
fase = "expand"

TABELA = "dat.llm_call_log"
RESTRICAO_DO_PAPEL = "llm_call_log_papel_ck"

#: O dominio depois desta revisao (dicionario §3.29, emenda 1.370). **Literal**,
#: pela razao da `0023`: o *gate* 3b nao resolve uma chamada de funcao dentro de
#: um `op.execute`.
PAPEIS_SQL_0222 = "'router', 'chat', 'vision', 'embed', 'screening', 'guarda'"

#: O dominio da `0047`, que o `downgrade` repoe. Copiado e nao importado, pela
#: razao da `0038`: uma revisao que importasse constantes de outra descrevia o
#: estado dela e nao o passo que da.
PAPEIS_SQL_ANTES = "'router', 'chat', 'vision', 'embed', 'screening'"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT {RESTRICAO_DO_PAPEL}")
    op.execute(
        f"""
        ALTER TABLE {TABELA}
          ADD CONSTRAINT {RESTRICAO_DO_PAPEL}
          CHECK (papel IN ({PAPEIS_SQL_0222}))
        """
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {TABELA} WHERE papel = 'guarda'")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {TABELA} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0222 recusado: ha {linhas} linha(s) de dat.llm_call_log "
            "com papel guarda e o dominio da 0047 nao as aceita. A tabela e "
            "append-only e nenhum papel tem DELETE, pelo que nao ha forma de as "
            "retirar: exporte-as e decida o que fazer antes de descer."
        )
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT {RESTRICAO_DO_PAPEL}")
    op.execute(
        f"""
        ALTER TABLE {TABELA}
          ADD CONSTRAINT {RESTRICAO_DO_PAPEL}
          CHECK (papel IN ({PAPEIS_SQL_ANTES}))
        """
    )
