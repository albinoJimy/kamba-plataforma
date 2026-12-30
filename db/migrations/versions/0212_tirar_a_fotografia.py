"""KAM-606: o dono tira a fotografia de um produto, e a copia sai do armazenamento.

    offer_terms.fotos_retiradas      as chaves que o dono tirou; nunca mais voltam a `foto_ref`
    offer_terms.foto_por_apagar_at   desde quando ha um ficheiro delas por apagar; nula sem nenhum

A chave de uma copia sai da foto que o dono enviou (KAM-362), e carregar outra vez no botao antigo do WhatsApp grava a mesma
copia na mesma chave. Por isso guardam-se as que ele tirou: uma dessas nao volta a vista, e o ficheiro apaga-se outra
vez (o lote repete-as todas uma vez por dia, porque a copia pode voltar sem o COM o saber). Uma foto nova tem outra chave, e mostra-se.

O `kamba_app` (o COM) marca; o `kamba_batch` (o `onboarding-lote`) apaga o ficheiro e tira a marca.

O `downgrade` perde as marcas. A fotografia continua fora da vista, porque a `foto_ref` ja esta nula, mas um ficheiro
ainda por apagar fica no STO ate a loja sair, e o botao antigo volta a mostra-la.
"""

from __future__ import annotations

from alembic import op

revision = "0212"
down_revision = "0211"
branch_labels = None
depends_on = None
fase = "expand"

OFERTAS = "platform.offer_terms"
COLUNAS = ("fotos_retiradas", "foto_por_apagar_at")

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_CHAVE = f"t/{_UUID}/produto/[0-9]{{4}}/(0[1-9]|1[0-2])/{_UUID}"


def upgrade() -> None:
    # So copias, porque o lote apaga o que aqui estiver. O tenant da chave confere-o a porta do armazenamento.
    op.execute(
        f"ALTER TABLE {OFERTAS} "
        "ADD COLUMN fotos_retiradas text[] NOT NULL DEFAULT '{}' CONSTRAINT offer_terms_fotos_retiradas_ck "
        f"CHECK (array_position(fotos_retiradas, NULL) IS NULL AND array_to_string(fotos_retiradas || ''::text, ' ') ~ '^({_CHAVE} )*$'), "
        "ADD COLUMN foto_por_apagar_at timestamptz"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.fotos_retiradas IS 'As chaves das fotografias que o dono tirou (KAM-606). Nenhuma "
        "volta a foto_ref, e os ficheiros delas apagam-se.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.foto_por_apagar_at IS 'Desde quando ha um ficheiro das fotos_retiradas por apagar "
        "(KAM-606). Nula sem nenhum.'"
    )
    op.execute(f"GRANT UPDATE ({', '.join(COLUNAS)}) ON {OFERTAS} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE ({', '.join(COLUNAS)}) ON {OFERTAS} FROM kamba_app")
    op.execute(f"ALTER TABLE {OFERTAS} " + ", ".join(f"DROP COLUMN {c}" for c in reversed(COLUNAS)))
