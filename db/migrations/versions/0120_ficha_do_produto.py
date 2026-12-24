"""Ficha do produto: descricao, caracteristicas e garantia na oferta (KAM-388).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## As colunas

Quatro na `offer_terms`, todas opcionais: `descricao` (300 caracteres), ate dez
`caracteristicas` com a forma `Nome: valor`, `garantia` (80) e a `ficha_origem`,
que diz quem escreveu a ficha. A ingestao do Catalogo AI nunca escreve por cima
do que o dono corrigiu: o `dono` fica, mesmo que ele apague tudo. Os tectos sao
*proposta*, e a soma (700) deixa folga nos 1024 caracteres do corpo de uma
mensagem com botoes.

Uma tabela a parte pedia outra RLS, outra exportacao e outra purga para tres
textos que so existem com o produto.

## O texto sai tal e qual ao cliente

O `CHECK` recusa um numero de nove digitos (seja qual for o separador, como a
guarda de saida do AGR), moeda e o que parece um endereco de Internet: o preco
vem sempre do backend, e um contacto nao se poe num produto. Uma linha por
texto, sem os caracteres com que o WhatsApp formata.

## A descida

**Recusa** se o dono ja escreveu alguma ficha. O que veio da ingestao continua na
`catalog_ingestion`, e perde-se so aqui.

## Numero

Provisorio: a `0120` e do KAM-406 e a `0121` do KAM-394, e quem fundir depois
renumera.
"""

from __future__ import annotations

from alembic import op

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None
# So acrescenta colunas com omissao: a versao anterior da aplicacao nao as conhece.
fase = "expand"

OFERTAS = "platform.offer_terms"

_LETRAS = "0-9A-Za-zÀ-ÖØ-öø-ÿ"

COLUNAS = ("descricao", "caracteristicas", "garantia", "ficha_origem")


def upgrade() -> None:
    # Aqui e nao no modulo: o gate 3b so segue constantes literais.
    # O resto de uma linha. Sem `*`, `_`, `~` nem acento grave, que o WhatsApp le como formatacao.
    resto = f"{_LETRAS} .,;:/''’()ºª°&%+\"²³½!?–-"
    nome = f"[{_LETRAS}][{_LETRAS} .,/()ºª-]{{0,23}}"
    linha = f"{nome}: [{_LETRAS}][{resto}]{{0,59}}"
    # Nove digitos sem uma letra pelo meio, um ponto colado a uma letra, moeda, ou um numero a
    # seguir a «preco» e «custa». Igual ao `NUNCA` do COM, com os intervalos por extenso: as
    # classes do PostgreSQL contam o `º` e o `ª` como letra, e as do COM nao.
    letra = "A-Za-zÀ-ÖØ-öø-ÿºª"
    nunca = (
        f"  | $|([0-9][^{_LETRAS}]*){{9}}|//|[{_LETRAS}ºª][.][a-z]"
        f"|(^|[^{letra}])(kzs?|akz|aoa|usd|eur|euros?|d[oóOÓ]lar(es)?|kwanzas?)([^{letra}]|$)"
        f"|(^|[^{letra}])(pre[cçCÇ]o|custam?)[^0-9]{{0,15}}[0-9]"
    )
    op.execute(
        f"""
        ALTER TABLE {OFERTAS}
          ADD COLUMN descricao text,
          ADD COLUMN caracteristicas text[] NOT NULL DEFAULT '{{}}'::text[],
          ADD COLUMN garantia text,
          ADD COLUMN ficha_origem text
            CONSTRAINT offer_terms_ficha_origem_ck CHECK (ficha_origem IN ('ingestao', 'dono')),
          ADD CONSTRAINT offer_terms_descricao_ck
            CHECK (descricao ~ '^[{_LETRAS}][{resto}]{{0,254}}[{resto}]{{0,45}}$' AND descricao !~* '{nunca}'),
          ADD CONSTRAINT offer_terms_garantia_ck
            CHECK (garantia ~ '^[{_LETRAS}][{resto}]{{0,79}}$' AND garantia !~* '{nunca}'),
          ADD CONSTRAINT offer_terms_caracteristicas_ck
            -- A letra entre duas linhas separa os algarismos delas.
            CHECK (cardinality(caracteristicas) <= 10
                   AND array_position(caracteristicas, NULL) IS NULL
                   AND (cardinality(caracteristicas) = 0
                        OR (array_to_string(caracteristicas, chr(10))
                              ~ '^{linha}(\\n{linha})*$'
                            AND array_to_string(caracteristicas, ' x ') !~* '{nunca}'))),
          ADD CONSTRAINT offer_terms_ficha_tamanho_ck
            CHECK (char_length(coalesce(descricao, '')) + char_length(coalesce(garantia, ''))
                   + char_length(array_to_string(caracteristicas, ' ')) <= 700),
          ADD CONSTRAINT offer_terms_ficha_com_origem_ck
            CHECK (ficha_origem IS NOT NULL
                   OR (descricao IS NULL AND garantia IS NULL AND cardinality(caracteristicas) = 0))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.descricao IS "
        "'A ficha do produto (KAM-388): texto publico da loja, sem preco, contacto nem endereco de Internet.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.ficha_origem IS "
        "'Quem escreveu a ficha (KAM-388). A ingestao nao escreve por cima de dono, mesmo com a ficha vazia.'"
    )
    op.execute(f"GRANT UPDATE ({', '.join(COLUNAS)}) ON {OFERTAS} TO kamba_app")


def downgrade() -> None:
    """Desce, e **recusa** se o dono ja escreveu fichas."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(
            f"SELECT count(*) FROM {OFERTAS} WHERE ficha_origem = 'dono' "
            "AND (descricao IS NOT NULL OR garantia IS NOT NULL OR cardinality(caracteristicas) > 0)"
        )
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {OFERTAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0120 recusado: ha {linhas} produto(s) com a ficha escrita pelo dono, e sem as "
            "colunas ela perde-se. Exporte-as antes de descer."
        )
    op.execute(f"REVOKE UPDATE ({', '.join(COLUNAS)}) ON {OFERTAS} FROM kamba_app")
    op.execute(
        f"""
        ALTER TABLE {OFERTAS}
          DROP CONSTRAINT offer_terms_ficha_com_origem_ck,
          DROP CONSTRAINT offer_terms_ficha_tamanho_ck,
          DROP CONSTRAINT offer_terms_caracteristicas_ck,
          DROP CONSTRAINT offer_terms_garantia_ck,
          DROP CONSTRAINT offer_terms_descricao_ck,
          DROP COLUMN ficha_origem,
          DROP COLUMN garantia,
          DROP COLUMN caracteristicas,
          DROP COLUMN descricao
        """
    )
