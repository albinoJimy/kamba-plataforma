"""Uma decisao sobre uma loja limitada que falha sempre da alerta (KAM-542).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A `v_limitacoes_por_decidir` (`0163`) dizia parada uma decisao por aplicar ha uma hora, e contava essa hora desde o
`efeito_pendente_at`. O lote reescreve-o a cada tentativa que falha (`SQL_MARCAR_EFEITO`), de minutos em minutos: quanto mais
falhava, menos parecia parada. Passa a contar desde a decisao, como a `v_nomes_por_rever` (`0151`) e a `v_casos_por_ver`
(`0181`).

E a decisao das vendas por marcar ficava fora de vista se a loja se limitasse entretanto por outra razao. So o caso por
decidir sai: ai quem decide e o recurso.

A vista vai inteira, e nao so o que muda, porque o gate 3b nao le um `CREATE` montado em execucao.
"""

from __future__ import annotations

from alembic import op

revision = "0183"
down_revision = "0181"
branch_labels = None
depends_on = None
# A vista tem as mesmas colunas: a versao anterior da aplicacao le-a como antes.
fase = "expand"

VISTA = "platform.v_limitacoes_por_decidir"
#: Os casos que o lote abre pelas vendas que a loja nao deu por entregues (`CHAVE_DAS_VENDAS` no `trust/lote.ts`).
DAS_VENDAS = "starts_with(r.motivo_codigo, 'sancao_limitacao:entregas.')"
#: A loja ja esta limitada: as vendas por marcar deixam de ser pergunta, e quem decide e o recurso.
JA_LIMITADA = """EXISTS (SELECT 1 FROM platform.ts_sanction v
                         WHERE v.tenant_id = r.tenant_id AND v.recurso_de IS NULL AND v.passo <> 'aviso'
                           AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                                            WHERE d.tenant_id = v.tenant_id AND d.recurso_de = v.id
                                              AND d.recurso_estado = 'provido'))"""


def upgrade() -> None:
    _vista(
        "(SELECT max(l.em) FROM platform.review_decision_log l WHERE l.case_id = r.id)",
        f"(r.estado IN ('decidido', 'decidido_final') OR NOT {JA_LIMITADA})",
    )


def downgrade() -> None:
    _vista("r.efeito_pendente_at", f"NOT {JA_LIMITADA}")


def _vista(desde: str, vendas: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT r.tenant_id, r.id AS caso_id, CASE r.tipo WHEN 'recurso' THEN 'recurso' ELSE 'vendas_por_marcar' END AS origem,
               r.estado AS caso_estado, r.criado_at AS pedido_at, s.em AS limitada_at,
               (SELECT coalesce(jsonb_object_agg(g.tipo, g.n), '{{}}'::jsonb)
                  FROM (SELECT x.tipo, count(*) AS n FROM platform.ts_signal x
                         WHERE x.tenant_id = r.tenant_id AND x.ocorrido_em > now() - interval '180 days'
                         GROUP BY x.tipo) g) AS sinais,
               CASE WHEN r.estado = 'em_triagem_automatica' THEN r.criado_at < now() - interval '1 hour'
                    WHEN r.estado IN ('aberto', 'em_analise', 'escalado') THEN r.sla_alerta_at < now()
                    ELSE {desde} < now() - interval '1 hour' END AS parado
          FROM platform.review_case r
          LEFT JOIN platform.ts_sanction s
            ON s.tenant_id = r.tenant_id AND r.tipo = 'recurso' AND 'sancao:' || s.id::text = r.motivo_codigo
         WHERE (s.passo = 'limitacao' OR (r.tipo = 'trust' AND {DAS_VENDAS} AND {vendas}))
           AND (r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado') OR r.efeito_pendente_at IS NOT NULL)
        """
    )
