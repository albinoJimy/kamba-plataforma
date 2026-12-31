"""KAM-362: a fotografia do produto que o cliente pode ver, na oferta e na vista da oferta viva.

O dono publica pelo WhatsApp a partir de uma foto, que fica no STO na classe `catalogo` por noventa dias. Ao publicar, o
AGR grava uma copia para mostrar, na classe `produto`, e a oferta guarda a **chave** dela:

    offer_terms.foto_ref          a chave do STO, do tenant da linha e da classe `produto`; nula sem fotografia
    v_oferta_viva.media_ref       a mesma chave, com o contrato da vista em 1.3.0
    agent_replies.media_ref       passa a aceitar tambem a classe `produto`, ao lado da `arte` do KAM-246

**Nao e a foto do dono.** A `catalogo` e a que ele enviou, com os metadados do telefone dele, e nunca sai para um cliente: o
`CHECK` recusa-a nas duas tabelas. **Uma variante nao herda a do pai**: a fotografia do vestido azul a ilustrar o
vermelho enganava quem compra. **Nunca um URL**: um URL assinado expira e leva a assinatura.

O `kamba_app` (o COM) altera a coluna; quem a escreve confere a chave antes, e o `CHECK` e a segunda barreira.

O `downgrade` tira a imagem as respostas que levam a de um produto, porque a restricao antiga nao as aceita: o texto delas
diz tudo sozinho. Os ficheiros ficam no STO, e saem com a loja.
"""

from __future__ import annotations

from alembic import op

revision = "0210"
down_revision = "0208"
branch_labels = None
depends_on = None
fase = "expand"

OFERTAS = "platform.offer_terms"
RESPOSTAS = "platform.agent_replies"
VISTA = "platform.v_oferta_viva"

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def forma_da_chave(classes: str) -> str:
    """A chave do KAM-011, so nestas classes."""
    return f"^t/{_UUID}/{classes}/[0-9]{{4}}/(0[1-9]|1[0-2])/{_UUID}$"


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {OFERTAS} ADD COLUMN foto_ref text CONSTRAINT offer_terms_foto_ref_ck "
        f"CHECK (foto_ref ~ '{forma_da_chave('produto')}' AND split_part(foto_ref, '/', 2) = tenant_id::text)"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.foto_ref IS 'A chave do STO da fotografia que o cliente ve (KAM-362): do tenant "
        "da linha e da classe produto. Nunca a foto que o dono enviou, nem um URL. Nula sem fotografia.'"
    )
    op.execute(f"GRANT UPDATE (foto_ref) ON {OFERTAS} TO kamba_app")
    _restricao_da_resposta("(arte|produto)")
    op.execute(
        f"COMMENT ON COLUMN {RESPOSTAS}.media_ref IS 'A chave do STO da imagem da resposta: a arte do social (KAM-246) ou "
        "a fotografia de um produto (KAM-362). Do tenant da linha; nunca um URL. Nula sem imagem.'"
    )
    op.execute(_vista("CREATE OR REPLACE VIEW", ",\n                 o.foto_ref AS media_ref"))
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.3.0 no KAM-362).'")


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e nada mudava (KAM-050).
    op.execute(f"ALTER TABLE {RESPOSTAS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"UPDATE {RESPOSTAS} SET media_ref = NULL WHERE split_part(media_ref, '/', 3) = 'produto'")
    op.execute(f"ALTER TABLE {RESPOSTAS} FORCE ROW LEVEL SECURITY")
    _restricao_da_resposta("arte")
    op.execute(
        f"COMMENT ON COLUMN {RESPOSTAS}.media_ref IS 'A chave do STO da arte do social que sai como imagem antes do texto "
        "(KAM-246). Do tenant da linha e da classe arte; nunca um URL. Nula sem imagem.'"
    )
    op.execute(f"DROP VIEW {VISTA}")
    op.execute(_vista("CREATE VIEW", ""))
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.2.0 no KAM-389).'")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_app")
    op.execute(f"REVOKE UPDATE (foto_ref) ON {OFERTAS} FROM kamba_app")
    op.execute(f"ALTER TABLE {OFERTAS} DROP COLUMN foto_ref")


def _restricao_da_resposta(classes: str) -> None:
    op.execute(f"ALTER TABLE {RESPOSTAS} DROP CONSTRAINT agent_replies_media_ref_ck")
    op.execute(
        f"ALTER TABLE {RESPOSTAS} ADD CONSTRAINT agent_replies_media_ref_ck "
        f"CHECK (media_ref ~ '{forma_da_chave(classes)}' AND split_part(media_ref, '/', 2) = tenant_id::text) NOT VALID"
    )
    op.execute(f"ALTER TABLE {RESPOSTAS} VALIDATE CONSTRAINT agent_replies_media_ref_ck")


def _vista(criar: str, foto: str) -> str:
    """A vista da `0153`, com a fotografia ou sem ela."""
    return f"""
        {criar} {VISTA}
          WITH (security_invoker = true) AS
          SELECT o.tenant_id,
                 o.sku     AS product_ref,
                 o.sku,
                 o.nome,
                 CASE WHEN o.eixos IS NULL THEN o.preco_minor ELSE r.preco_minor END AS preco_minor,
                 CASE
                   WHEN o.eixos IS NOT NULL THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
                        AND o.preco_valido_ate < now()
                   THEN 'a_partir_de'
                   ELSE o.preco_tipo
                 END     AS preco_tipo,
                 o.stock_modo,
                 (o.estado = 'publicado'
                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL
                  AND (o.eixos IS NULL OR r.preco_tipo IS NOT NULL)
                  AND (o.variante_de IS NULL OR EXISTS (
                         SELECT 1 FROM platform.offer_terms p
                          WHERE p.tenant_id = o.tenant_id AND p.sku = o.variante_de AND p.estado = 'publicado'
                            AND p.deleted_at IS NULL AND p.categoria_restrita IS NULL))) AS publicado,
                 now()   AS lido_em,
                 CASE
                   WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade ELSE r.stock_quantidade END IS NULL
                   THEN 'nao_declarado'
                   WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade - o.stock_reservada
                             ELSE r.stock_quantidade - r.stock_reservada END > 0
                   THEN 'com_stock'
                   ELSE 'esgotado'
                 END     AS stock_nivel,
                 o.variante_de{foto}
            FROM platform.offer_terms o
            LEFT JOIN LATERAL (
                 SELECT s.* FROM platform.resumo_das_variantes(o.tenant_id, o.sku) s WHERE o.eixos IS NOT NULL) r ON true
    """
