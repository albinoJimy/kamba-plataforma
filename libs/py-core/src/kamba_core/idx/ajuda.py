"""O que se oferece quando a pesquisa nao serve: categorias ou tipos, alternativas e a referencia (KAM-387).

Tres leituras, todas sobre o que **esta** loja tem publicado agora. O tenant e o do contexto, como na
`pesquisa.py`: nenhuma consulta o recebe por parametro. O preco e o stock que o cliente le vem depois,
da leitura viva da tool `get_price_stock`; daqui so sai o que mostrar.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from typing import Any, Final

from kamba_core.catalogo.categorias import OUTRA, categoria_de_produto
from kamba_core.tenant_guard import tx

from .filtros import NOME_DO_TIPO, PREFIXO_DO_TIPO
from .pesquisa import SQL_TECTO, _linha

#: Quantas categorias e quantas alternativas se oferecem (KAM-387, letra do ticket).
MAXIMO_DE_AJUDAS: Final = 3
#: Quantas categorias cabem na resposta a «o que vendem?»: as dez linhas de uma lista, menos a do colega.
MAXIMO_DE_CATEGORIAS: Final = 9

#: O que distingue o texto de um tipo do `id` de uma categoria, no que a `categorias_da_loja` devolve.
MARCA_DE_TIPO: Final = "tipo:"
#: Um tipo que se oferece ao cliente numa lista: so letras, que e a regra dos rotulos. Um com algarismos
#: («Impressoras 3D») procura-se na mesma, e na lista conta pela categoria.
FORMA_DO_TIPO: Final = r"^[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ ,/()&-]{1,59}$"

_DO_TENANT: Final = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
#: Uma loja que deixou de estar activa nao mostra nada, como no `idx.candidatos`.
_ACTIVA: Final = f"EXISTS (SELECT FROM platform.tenants t WHERE t.id = {_DO_TENANT} AND t.estado = 'ativo')"

#: O que a loja tem por vender, do que tem mais produtos para o que tem menos: pelo tipo que ela escreveu
#: (KAM-668) e, num artigo sem ele, pela categoria. A `outra` nao diz nada ao cliente. Um stock por
#: confirmar vende-se, e por isso conta. O texto le-se da ficha, como a loja o escreveu; quem diz que se
#: pode mostrar e o indice, onde uma ficha recusada nao esta.
SQL_CATEGORIAS: Final = f"""
  SELECT g.grupo, (array_agg(g.texto ORDER BY g.texto))[1] AS texto
    FROM (
      SELECT d.product_ref, coalesce(i.tipo, d.categoria_canon) AS grupo, CASE WHEN i.tipo IS NOT NULL THEN r.texto END AS texto
        FROM idx.search_doc d
        JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
        LEFT JOIN platform.offer_terms o ON o.tenant_id = v.tenant_id AND o.sku = v.sku
        LEFT JOIN LATERAL (SELECT regexp_replace(c.linha, '^[^:]*:[[:space:]]*', '') AS texto FROM unnest(o.caracteristicas) AS c(linha)
                            WHERE c.linha ~* '^{NOME_DO_TIPO}[[:space:]]*:' LIMIT 1) r ON true
        LEFT JOIN LATERAL (SELECT t.tipo FROM unnest(d.caracteristicas_canon) AS t(tipo)
                            WHERE starts_with(t.tipo, '{PREFIXO_DO_TIPO}') AND r.texto ~ '{FORMA_DO_TIPO}' LIMIT 1) i ON true
       WHERE d.tenant_id = {_DO_TENANT} AND d.visivel
         AND v.publicado AND v.stock_nivel <> 'esgotado'
         AND {_ACTIVA}
    ) g
   WHERE g.grupo IS NOT NULL AND g.grupo <> '{OUTRA}'
   GROUP BY g.grupo
   ORDER BY count(DISTINCT g.product_ref) DESC, g.grupo
"""

#: Da mesma categoria do artigo, sem ele e sem os esgotados: primeiro os que a loja diz ter, depois
#: os de nome mais parecido, e entre eles os de preco mais perto. A parecenca vai a uma casa decimal:
#: por inteiro, uma letra a mais no nome decidia antes do preco. Uma combinacao (KAM-389) procura pelo
#: documento do produto dela, que e o que existe.
SQL_ALTERNATIVAS: Final = f"""
  WITH a AS (
    SELECT d.product_ref, d.nome_norm, d.categoria_canon, v.preco_minor
      FROM platform.v_oferta_viva v
      JOIN idx.search_doc d ON d.tenant_id = v.tenant_id AND d.product_ref = coalesce(v.variante_de, v.product_ref)
     WHERE v.tenant_id = {_DO_TENANT} AND v.sku = %s AND d.categoria_canon <> '{OUTRA}'
     LIMIT 1
  )
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         0::real AS o_score, v.stock_nivel, v.media_ref
    FROM a
    JOIN idx.search_doc d ON d.tenant_id = {_DO_TENANT} AND d.visivel
     AND d.categoria_canon = a.categoria_canon AND d.product_ref <> a.product_ref
    JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
   WHERE v.publicado AND v.stock_nivel <> 'esgotado'
     AND {_ACTIVA}
   ORDER BY (v.stock_nivel <> 'com_stock'), round(similarity(d.nome_norm, a.nome_norm)::numeric, 1) DESC,
            abs(v.preco_minor - a.preco_minor) ASC NULLS LAST, v.sku
   LIMIT {MAXIMO_DE_AJUDAS}
"""

#: KAM-641. Os mais baratos da loja, a quem so disse quanto quer gastar, ou «o mais barato». So os que
#: tem preco e se vendem. O tecto aplica-se depois: se o mais barato nao cabe, nenhum cabe.
SQL_PELO_PRECO: Final = f"""
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         0::real AS o_score, v.stock_nivel, v.media_ref
    FROM idx.search_doc d
    JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
   WHERE d.tenant_id = {_DO_TENANT} AND d.visivel
     AND v.publicado AND v.stock_nivel <> 'esgotado' AND v.preco_minor > 0
     AND {_ACTIVA}
   ORDER BY v.preco_minor, v.sku
   LIMIT {MAXIMO_DE_AJUDAS}
"""

#: A referencia que o cliente escreveu, igual a que a loja deu ao artigo.
SQL_POR_REFERENCIA: Final = f"""
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         1::real AS o_score, v.stock_nivel, v.media_ref
    FROM platform.v_oferta_viva v
   WHERE v.tenant_id = {_DO_TENANT} AND v.publicado AND lower(v.sku) = ANY(%s::text[])
     AND {_ACTIVA}
   ORDER BY array_position(%s::text[], lower(v.sku))
   LIMIT {MAXIMO_DE_AJUDAS}
"""

#: O mesmo, e tambem pelo codigo de barras e pela referencia sem os hifenes (KAM-385). De cada coisa
#: escrita fica so o que casa melhor: com «a-1» e «a1» na loja, «a-1» mostra a primeira. O codigo
#: compara-se em catorze algarismos, que e a forma do indice unico da `0149`. Le-se da `offer_terms`,
#: com a RLS de quem le, porque a vista e o que se pode citar ao cliente, e o codigo nao se cita.
SQL_POR_CODIGO: Final = f"""
  WITH m AS (
    SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em, v.stock_nivel, v.media_ref, d.ordem,
           CASE WHEN lower(v.sku) = d.dita THEN 0
                WHEN lpad(o.codigo_barras, 14, '0') = d.codigo THEN 1 ELSE 2 END AS grau
      FROM platform.v_oferta_viva v
      JOIN platform.offer_terms o ON o.tenant_id = v.tenant_id AND o.sku = v.sku
      JOIN unnest(%s::text[], %s::text[], %s::text[]) WITH ORDINALITY AS d(dita, junta, codigo, ordem)
        ON lower(v.sku) = d.dita OR lpad(o.codigo_barras, 14, '0') = d.codigo
           OR replace(lower(v.sku), '-', '') = d.junta
           OR ltrim(replace(v.sku, '-', ''), '0') = ltrim(d.codigo, '0')
     WHERE v.tenant_id = {_DO_TENANT} AND v.publicado AND {_ACTIVA}
  ), n AS (SELECT m.*, min(grau) OVER (PARTITION BY ordem) AS melhor FROM m)
  SELECT n.sku, n.product_ref, n.nome, n.preco_minor, n.preco_tipo, n.lido_em, 1::real AS o_score, n.stock_nivel,
         n.media_ref
    FROM n
   WHERE grau = melhor
   GROUP BY 1, 2, 3, 4, 5, 6, 8, 9
   ORDER BY min(ordem), n.sku
   LIMIT {MAXIMO_DE_AJUDAS}
"""

#: Com letras e um algarismo: «cam-001», «nk270az». Sem algarismo pode ser uma palavra («t-shirt»), e
#: mostrar so o artigo com essa referencia escondia os outros.
_COM_FORMA: Final = re.compile(r"(?=[^a-z]*[a-z])(?=\D*\d)[a-z0-9][a-z0-9\-_./]{2,62}[a-z0-9]", re.ASCII)
#: So algarismos nao se distinguem de um preco nem de um telefone: tem de vir a palavra antes, ou sozinhos.
_DITA: Final = re.compile(
    r"\b(?:ref|refer[eê]ncia|c[oó]digo|sku)\b\.?\s*(?:n\.?\s*[oº]\.?\s*|:\s*|[eé]\s+)?([a-z0-9][a-z0-9\-_./]{1,62}[a-z0-9])"
)
_SOZINHA_NA_MENSAGEM: Final = re.compile(r"[a-z0-9][a-z0-9\-_./]{1,62}[a-z0-9]", re.ASCII)
#: Quantas se procuram de uma vez. *Proposta*.
_MAXIMO_DE_REFERENCIAS: Final = 5


def referencias(texto: str) -> tuple[str, ...]:
    """O que numa frase pode ser a referencia de um artigo, em minusculas."""
    texto = texto.lower()
    ditas = [m[1] for m in _DITA.finditer(texto)]
    if so_uma_referencia(texto) and not ditas:
        ditas.append(texto.strip().strip(".,;:!?«»\"'"))
    ditas += [p for p in (q.strip(".,;:!?()«»\"'") for q in texto.split()) if _COM_FORMA.fullmatch(p)]
    return tuple(dict.fromkeys(ditas))[:_MAXIMO_DE_REFERENCIAS]


#: Algarismos seguidos, com um separador pelo meio, como vem por baixo das barras. Um «+» antes e um
#: telefone, e uma letra um IBAN; o «x» de «2x4006381333931» e da quantidade.
_ALGARISMOS: Final = re.compile(r"(?:(?<![\w+])|(?<=\dx))\d+(?:[ \u00a0.\-]{1,2}\d+)*", re.ASCII | re.IGNORECASE)
#: Os comprimentos de um codigo de barras (GTIN), os mesmos do `CHECK` da `0149`.
_COMPRIMENTOS: Final = (8, 12, 13, 14)
#: Um telefone de Angola com o indicativo tem doze algarismos, e um em cada dez acerta no controlo.
_TELEFONE: Final = re.compile(r"0{0,2}2449\d{8}", re.ASCII)
#: O que fica no lugar de um codigo de barras, com os algarismos em letras. Ver o `marcar_codigos`.
CODIGO_MARCADO: Final = "gtin"
_EM_LETRAS: Final = str.maketrans("0123456789", "abcdefghij")


def _e_codigo(algarismos: str) -> bool:
    """Se tem a forma de um: da direita para a esquerda, os pesos do controlo sao 1 e 3."""
    return (
        len(algarismos) in _COMPRIMENTOS
        and algarismos.strip("0") != ""
        and not _TELEFONE.fullmatch(algarismos)
        and sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(reversed(algarismos))) % 10 == 0
    )


def _codigos(texto: str, *, tambem_errados: bool = False) -> Iterator[tuple[int, int, str]]:
    """`(inicio, fim, algarismos)` de cada um, pela ordem do texto.

    Um grupo com os algarismos todos e o codigo, e o do lado e uma quantidade: «24 036000291452».
    Repartido, so conta se os grupos o derem inteiro, tirando uma quantidade numa das pontas: juntar
    quaisquer grupos achava codigos em datas, em valores e num IBAN. Com `tambem_errados`, um numero de
    doze ou mais algarismos conta com o controlo errado: foi mal copiado, e nao e uma quantidade.
    """
    for sequencia in _ALGARISMOS.finditer(texto):
        grupos = [(sequencia.start() + g.start(), sequencia.start() + g.end(), g[0]) for g in re.finditer(r"\d+", sequencia[0])]
        if any(len(g) >= _COMPRIMENTOS[0] for _i, _f, g in grupos):
            yield from (
                g for g in grupos
                if _e_codigo(g[2]) or (tambem_errados and len(g[2]) >= 12 and not _TELEFONE.fullmatch(g[2]))
            )
            continue
        for parte in (grupos, grupos[1:], grupos[:-1]):
            junto = "".join(g for _i, _f, g in parte)
            if _e_codigo(junto) and (len(junto) > _COMPRIMENTOS[0] or [len(g) for _i, _f, g in parte] == [4, 4]):
                yield parte[0][0], parte[-1][1], junto
                break


def codigos_de_barras(texto: str) -> tuple[str, ...]:
    """Os codigos de barras que uma frase pode dizer, em catorze algarismos.

    So a forma, como na referencia: quem pergunta confirma na loja.
    """
    codigos = (escrito.zfill(_COMPRIMENTOS[-1]) for _i, _f, escrito in _codigos(texto))
    return tuple(dict.fromkeys(codigos))[:_MAXIMO_DE_REFERENCIAS]


def marcar_codigos(texto: str) -> str:
    """O texto com uma palavra no lugar de cada codigo de barras, para as leituras por regras.

    Um codigo nomeia um artigo, e so com algarismos lia-se como uma quantidade ou nao se via: «quero 2
    do 4006381333931» comprava duas do artigo que estava a vista. Um valor redondo («12500000») fica.
    """
    partes, ate = [], 0
    for inicio, fim, junto in _codigos(texto, tambem_errados=True):
        if len(junto) > _COMPRIMENTOS[0] or not junto.endswith("00"):
            partes += [texto[ate:inicio], f" {CODIGO_MARCADO}{junto.translate(_EM_LETRAS)} "]
            ate = fim
    return "".join([*partes, texto[ate:]])


def so_uma_referencia(texto: str) -> bool:
    """Se a mensagem pode ser a referencia de um artigo, e mais nada: «CAM-001», «ref. stg-cabo», «12345».

    So a forma: um telefone tambem a tem. Quem pergunta confirma que o artigo existe.
    """
    texto = texto.strip().strip(".,;:!?«»\"'").lower()
    return bool(_DITA.fullmatch(texto) or (_SOZINHA_NA_MENSAGEM.fullmatch(texto) and re.search(r"[\d\-]", texto)))


def tipo_da_loja(grupo: str) -> str | None:
    """O texto do tipo, de um `tipo:{texto}` bem formado; `None` do resto.

    >>> tipo_da_loja("tipo:Portáteis"), tipo_da_loja("electronica"), tipo_da_loja("tipo:5000 Kz")
    ('Portáteis', None, None)
    """
    texto = grupo.removeprefix(MARCA_DE_TIPO)
    return texto if texto != grupo and re.fullmatch(FORMA_DO_TIPO, texto) else None


def _ler(conexao: Any, tenant: object, tecto_ms: int, sql: str, parametros: Sequence[Any] = ()) -> list[Any]:
    with tx(conexao, tenant) as cursor:
        cursor.execute(SQL_TECTO, (str(max(1, int(tecto_ms))),))
        cursor.execute(sql, tuple(parametros))
        return list(cursor.fetchall())


def categorias_da_loja(
    conexao: Any, tenant: object, texto: str, *, tecto_ms: int, maximo: int = MAXIMO_DE_AJUDAS
) -> tuple[str, ...]:
    """O que a loja tem por vender: `tipo:{texto}`, com o texto dela (KAM-668), ou o `id` da categoria de quem nao o tem.

    Primeiro a categoria do que o cliente escreveu, se a loja a tiver.

    Tres depois de uma pesquisa falhada, e todas as que cabem a quem pergunta o que se vende (KAM-670).
    """
    lidas = _ler(conexao, tenant, tecto_ms, SQL_CATEGORIAS)
    pares = [(linha["grupo"], linha["texto"]) if hasattr(linha, "keys") else tuple(linha) for linha in lidas]
    ids = [f"{MARCA_DE_TIPO}{texto}" if texto else grupo for grupo, texto in pares]
    pedida = categoria_de_produto(texto)
    ids.sort(key=lambda c: c != pedida)  # estavel: as outras ficam pela ordem da consulta
    return tuple(ids[:maximo])


def alternativas(conexao: Any, tenant: object, sku: str, *, tecto_ms: int) -> tuple[dict[str, Any], ...]:
    """Ate tres artigos por vender da categoria do `sku`, no contrato do §6.3."""
    return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_ALTERNATIVAS, (sku,)))


def pelo_preco(
    conexao: Any, tenant: object, tecto_minor: int | None, *, tecto_ms: int
) -> tuple[tuple[dict[str, Any], ...], bool]:
    """`(ate tres artigos, do mais barato para cima, se cabem no tecto)`. Sem nenhum que caiba, os mais baratos."""
    lidos = tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_PELO_PRECO))
    cabem = tuple(a for a in lidos if tecto_minor is None or a["preco_minor"] <= tecto_minor)
    return (cabem, True) if cabem else (lidos, False)


def por_referencia(
    conexao: Any, tenant: object, texto: str, *, tecto_ms: int, com_codigo: bool = False
) -> tuple[dict[str, Any], ...]:
    """Os artigos publicados cuja referencia o texto diz, pela ordem em que a diz, ou nada.

    Com `com_codigo` (KAM-385), primeiro os do codigo de barras, e a referencia sem olhar aos hifenes.
    """
    ditas = referencias(texto)
    if com_codigo:
        codigos = codigos_de_barras(texto)
        # Uma loja que use o codigo de barras como referencia tem-no no `sku`.
        procuradas = [(None, None, c) for c in codigos] + [(d, d.replace("-", ""), None) for d in ditas]
        if not procuradas:
            return ()
        colunas = [list(coluna) for coluna in zip(*procuradas, strict=True)]
        return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_POR_CODIGO, colunas))
    if not ditas:
        return ()
    return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_POR_REFERENCIA, (list(ditas), list(ditas))))


__all__ = [
    "CODIGO_MARCADO",
    "MARCA_DE_TIPO",
    "MAXIMO_DE_AJUDAS",
    "MAXIMO_DE_CATEGORIAS",
    "alternativas",
    "categorias_da_loja",
    "codigos_de_barras",
    "marcar_codigos",
    "por_referencia",
    "referencias",
    "so_uma_referencia",
    "tipo_da_loja",
]
