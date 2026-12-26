"""O que se oferece quando a pesquisa nao serve: categorias, alternativas e a referencia (KAM-387).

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

from .pesquisa import SQL_TECTO, _linha

#: Quantas categorias e quantas alternativas se oferecem (KAM-387, letra do ticket).
MAXIMO_DE_AJUDAS: Final = 3

_DO_TENANT: Final = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"
#: Uma loja que deixou de estar activa nao mostra nada, como no `idx.candidatos`.
_ACTIVA: Final = f"EXISTS (SELECT FROM platform.tenants t WHERE t.id = {_DO_TENANT} AND t.estado = 'ativo')"

#: As categorias com alguma coisa por vender, da que tem mais produtos para a que tem menos. A
#: `outra` nao diz nada ao cliente. Um stock por confirmar pela loja vende-se, e por isso conta.
SQL_CATEGORIAS: Final = f"""
  SELECT d.categoria_canon AS categoria
    FROM idx.search_doc d
    JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
   WHERE d.tenant_id = {_DO_TENANT} AND d.visivel
     AND d.categoria_canon IS NOT NULL AND d.categoria_canon <> '{OUTRA}'
     AND v.publicado AND v.stock_nivel <> 'esgotado'
     AND {_ACTIVA}
   GROUP BY d.categoria_canon
   ORDER BY count(DISTINCT d.product_ref) DESC, d.categoria_canon
"""

#: Da mesma categoria do artigo, sem ele e sem os esgotados: primeiro os que a loja diz ter, depois
#: os de nome mais parecido, e entre eles os de preco mais perto. A parecenca vai a uma casa decimal:
#: por inteiro, uma letra a mais no nome decidia antes do preco.
SQL_ALTERNATIVAS: Final = f"""
  WITH a AS (
    SELECT d.product_ref, d.nome_norm, d.categoria_canon, v.preco_minor
      FROM platform.v_oferta_viva v
      JOIN idx.search_doc d ON d.tenant_id = v.tenant_id AND d.product_ref = v.product_ref
     WHERE v.tenant_id = {_DO_TENANT} AND v.sku = %s AND d.categoria_canon <> '{OUTRA}'
     LIMIT 1
  )
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         0::real AS o_score, v.stock_nivel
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

#: A referencia que o cliente escreveu, igual a que a loja deu ao artigo.
SQL_POR_REFERENCIA: Final = f"""
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         1::real AS o_score, v.stock_nivel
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
    SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em, v.stock_nivel, d.ordem,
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
  SELECT n.sku, n.product_ref, n.nome, n.preco_minor, n.preco_tipo, n.lido_em, 1::real AS o_score, n.stock_nivel
    FROM n
   WHERE grau = melhor
   GROUP BY 1, 2, 3, 4, 5, 6, 8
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


#: Algarismos seguidos, com um espaco ou um hifen pelo meio, como vem por baixo das barras. Um «+»
#: antes e um telefone.
_ALGARISMOS: Final = re.compile(r"(?<![\d+])\d+(?:[ \-]\d+)*", re.ASCII)
#: Os comprimentos de um codigo de barras (GTIN), os mesmos do `CHECK` da `0149`.
_COMPRIMENTOS: Final = (8, 12, 13, 14)


def _controlo_certo(codigo: str) -> bool:
    """O algarismo de controlo: da direita para a esquerda, os pesos sao 1 e 3."""
    return sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(reversed(codigo))) % 10 == 0


def codigos_de_barras(texto: str) -> tuple[str, ...]:
    """Os codigos de barras que uma frase pode dizer, em catorze algarismos.

    Cada corrida de grupos seguidos: em «2 5601234567892» o codigo e so o segundo. So a forma, como na
    referencia: quem pergunta confirma na loja.
    """
    codigos = (escrito.zfill(_COMPRIMENTOS[-1]) for _i, _f, escrito in _codigos(texto))
    return tuple(dict.fromkeys(codigos))[:_MAXIMO_DE_REFERENCIAS]


def _codigos(texto: str) -> Iterator[tuple[int, int, str]]:
    """`(inicio, fim, algarismos)` de cada um, pela ordem do texto e os repartidos tambem."""
    for sequencia in _ALGARISMOS.finditer(texto):
        grupos = [(sequencia.start() + g.start(), sequencia.start() + g.end(), g[0]) for g in re.finditer(r"\d+", sequencia[0])]
        for i, (inicio, _f, _g) in enumerate(grupos):
            junto = ""
            for _i, fim, grupo in grupos[i:]:
                junto += grupo
                if len(junto) > _COMPRIMENTOS[-1]:
                    break
                if len(junto) in _COMPRIMENTOS and junto.strip("0") and _controlo_certo(junto):
                    yield inicio, fim, junto


def juntar_codigos(texto: str) -> str:
    """O texto com cada codigo de barras escrito seguido: em «5 601234 567892» o 5 nao e uma quantidade.

    So a partir de doze algarismos: quatro numeros de dois podem dar um codigo de oito por acaso.
    """
    partes, ate = [], 0
    for inicio, fim, junto in _codigos(texto):
        if inicio >= ate and len(junto) >= 12:
            partes += [texto[ate:inicio], junto]
            ate = fim
    return "".join([*partes, texto[ate:]])


def so_uma_referencia(texto: str) -> bool:
    """Se a mensagem pode ser a referencia de um artigo, e mais nada: «CAM-001», «ref. stg-cabo», «12345».

    So a forma: um telefone tambem a tem. Quem pergunta confirma que o artigo existe.
    """
    texto = texto.strip().strip(".,;:!?«»\"'").lower()
    return bool(_DITA.fullmatch(texto) or (_SOZINHA_NA_MENSAGEM.fullmatch(texto) and re.search(r"[\d\-]", texto)))


def _ler(conexao: Any, tenant: object, tecto_ms: int, sql: str, parametros: Sequence[Any] = ()) -> list[Any]:
    with tx(conexao, tenant) as cursor:
        cursor.execute(SQL_TECTO, (str(max(1, int(tecto_ms))),))
        cursor.execute(sql, tuple(parametros))
        return list(cursor.fetchall())


def categorias_da_loja(conexao: Any, tenant: object, texto: str, *, tecto_ms: int) -> tuple[str, ...]:
    """Ate tres categorias com artigos por vender: primeiro a do que o cliente escreveu, se a loja a tiver."""
    lidas = _ler(conexao, tenant, tecto_ms, SQL_CATEGORIAS)
    ids = [linha["categoria"] if hasattr(linha, "keys") else linha[0] for linha in lidas]
    pedida = categoria_de_produto(texto)
    ids.sort(key=lambda c: c != pedida)  # estavel: as outras ficam pela ordem da consulta
    return tuple(ids[:MAXIMO_DE_AJUDAS])


def alternativas(conexao: Any, tenant: object, sku: str, *, tecto_ms: int) -> tuple[dict[str, Any], ...]:
    """Ate tres artigos por vender da categoria do `sku`, no contrato do §6.3."""
    return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_ALTERNATIVAS, (sku,)))


def por_referencia(
    conexao: Any, tenant: object, texto: str, *, tecto_ms: int, com_codigo: bool = False
) -> tuple[dict[str, Any], ...]:
    """Os artigos publicados cuja referencia o texto diz, pela ordem em que a diz, ou nada.

    Com `com_codigo` (KAM-385), tambem os do codigo de barras, e a referencia sem olhar aos hifenes.
    """
    ditas = referencias(texto)
    if com_codigo:
        codigos = codigos_de_barras(texto)
        # Uma loja que use o codigo de barras como referencia tem-no no `sku`.
        procuradas = [(d, d.replace("-", ""), None) for d in ditas] + [(None, None, c) for c in codigos]
        if not procuradas:
            return ()
        colunas = [list(coluna) for coluna in zip(*procuradas, strict=True)]
        return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_POR_CODIGO, colunas))
    if not ditas:
        return ()
    return tuple(_linha(linha) for linha in _ler(conexao, tenant, tecto_ms, SQL_POR_REFERENCIA, (list(ditas), list(ditas))))


__all__ = [
    "MAXIMO_DE_AJUDAS",
    "alternativas",
    "categorias_da_loja",
    "codigos_de_barras",
    "juntar_codigos",
    "por_referencia",
    "referencias",
    "so_uma_referencia",
]
