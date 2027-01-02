"""A camada de resposta da pesquisa: candidatos do indice e oferta viva (§6.3).

E o que corre **dentro** da tool `search_products` (no AGR, `search_catalog`):
o `idx.candidatos` da a ordem, a `platform.v_oferta_viva` (KAM-051) da o `sku`,
o nome, o preco e o modo do preco no instante da pergunta. **O indice nao e fonte
de nenhum numero** (ADR-007): o `max_preco_minor` filtra a oferta viva, nunca o
indice.

## O tenant vem do contexto, e so dele

A consulta **nao tem parametro de tenant**. O `p_tenant` do `idx.candidatos` e o
`tenant_id` do *join* leem-se do `app.tenant_id` da transaccao, que o
`tenant_guard.tx` define — o mesmo valor que a RLS das tres relacoes le. Nao ha
por onde um tenant chegar do texto da pergunta, dos argumentos da tool ou de um
segundo parametro esquecido: o unico tenant que esta consulta conhece e o da
transaccao, e a transaccao so tem um. O ensaio de isolamento muta exactamente
esta ligacao (`db/tests_produtos/test_indice.py`, `TestResposta`).

## O stock e o alvo

* **`disponivel`** le-se do `stock_nivel` da vista (KAM-390): `False` esgotado,
  `True` com stock, e **`None`** — «nao sei» — quando o dono nao declarou
  quantidade nenhuma.
* **Os esgotados** passam para o fim com `esgotados_no_fim`: com tres disponiveis
  nao saem, e com menos completam a resposta, que e o que o §6.3 manda («se o
  filtro vivo deixar menos de 3, oferece os indisponiveis»). **Menos o que casa
  melhor com a pergunta**, que fica no lugar dele: quem pede um artigo pelo nome
  ouve «sem stock», e o carrinho nao leva outro produto por ele.
* **O `alvo_preco_minor`** («250 mil» sem verbo, §5.2) so desempata: a ordem
  manda o `o_score`, e o alvo entra depois dele, pela distancia ao preco.

## Os filtros do pedido (KAM-386)

Com `com_filtros`, a marca, a categoria e as caracteristicas que a loja tem escritas saem do texto
(`kamba_core.idx.filtros`) e filtram com o preco. **Um filtro que esvazia larga-se** e o resto da
pergunta responde: a `Procura.largados` di-lo, e quem chama avisa o cliente. Larga-se o menos
possivel, e primeiro o que menos importa: as caracteristicas, a categoria, a marca, o preco, e so
no fim o produto pedido.

## A pergunta passa pela normalizacao PT-AO (KAM-062)

O texto do cliente passa pelos nove passos do §5.1
(`kamba_core.idx.normalizacao`), com o lexico e o vocabulario do tenant lidos
**na mesma transaccao** e com o mesmo contexto (`kamba_core.idx.lexico`). As
restricoes de preco que o cliente disse saem do texto e filtram a **oferta
viva** — o `max_preco_minor` e o `min_preco_minor` —, nunca o indice. Um tecto
dado pelo chamador e um tecto dito pelo cliente somam-se pelo mais apertado.
Uma moeda estrangeira nao filtra nada: a conversao nao e nossa, e o AGR
pergunta.
## O modo hibrido e uma tentativa, e o lexical e o chao (KAM-063)

Com uma `ConsultaVectorial`, o `procurar` le primeiro, numa transaccao curta, o
modelo dos vectores do tenant; so com **um** modelo pede o vector da pergunta
(`kamba_core.idx.embeddings`), **fora** de qualquer transaccao, e volta a ler o
modelo na transaccao da pesquisa antes de usar o vector. Sem ela, sem vectores
no indice, com a porta a negar, com o texto sensivel, com o tecto de 1,5 s
passado ou com dois modelos no tenant, o `p_qvec` vai nulo: e o modo lexical do
§6.5 — *fail closed* para o dado — e o cliente nao ve erro nenhum. O `modo` da
`Procura` diz qual correu.
"""

from __future__ import annotations

import base64
import binascii
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Final

from kamba_core.tenant_guard import tx

from . import lexico as lexico_mod
from .filtros import PREFIXO_DO_TIPO, Filtros, Produto, enumeradas, extrair, negadas, tsquery
from .embeddings import SQL_MODELOS_DO_INDICE, ConsultaVectorial, modelo_do_indice
from .normalizacao import SEPARADOR_OR, Normalizacao, normalizar
from .numeros import MAXIMO_BIGINT

#: O que fica para a pesquisa quando o vector da pergunta gasta o seu prazo, em
#: ms. **Proposta.** O tecto de uma tool `read` e 2 s (§6.5 do `docs/tecnica/02`)
#: e o do embedding 1,5 s (criterio 3 do KAM-063): com esta reserva os dois
#: cabem, e um tecto menor encolhe o embedding e nao a pesquisa.
RESERVA_DA_PESQUISA_MS: Final = 500

#: Os dois modos do §6.5, com os nomes da metrica `idx_mode`.
MODO_HIBRIDO: Final = "hibrido"
MODO_LEXICAL: Final = "lexical"

#: O limiar do `pg_trgm` por transaccao (§6.2, nota i). **Proposta**, igual ao
#: `db/indice.py` `LIMIAR_DE_PALAVRA`. O KAM-064 varreu-o em `dev`
#: (`eval/search/reports/1.0.0.md`): 0,40 fica a frente de 0,45 em todas as
#: metricas, por uma a duas consultas de 197 sinteticas escritas por uma so
#: pessoa, com o mesmo falso-positivo; 0,35 sobe-o de 17,6% para 29,4%. Fica
#: 0,45 ate ao *dataset* 2.0.0, com consultas reais reescritas (plano de
#: recalibracao, `docs/evidencia/KAM-064.md` §3).
LIMIAR_DE_PALAVRA: Final = 0.45

#: Quantas linhas a resposta devolve (§6.3, `LIMIT 3`).
LIMITE_DA_RESPOSTA: Final = 3

#: A fonte de todos os numeros da resposta. Constante do contrato (§6.3).
FONTE: Final = "registo"

#: Os nove campos do contrato de saida, pela ordem do §6.3.
CAMPOS_DO_CONTRATO: Final = (
    "sku",
    "product_ref",
    "nome",
    "preco_minor",
    "preco_tipo",
    "disponivel",
    "fonte",
    "lido_em",
    "media_ref",
)

#: O `disponivel` de cada `stock_nivel` da vista. O que nao esta aqui e «nao sei».
DISPONIVEL: Final = {"com_stock": True, "esgotado": False}

#: O limiar, **local a transaccao** (`is_local = true`): morre no `COMMIT`.
SQL_LIMIAR: Final = """
  SELECT set_config('pg_trgm.word_similarity_threshold', %s, true)
"""

#: A consulta do §6.3, com quatro diferencas: o tenant e o do contexto e nao um
#: parametro; a vista e a `platform.v_oferta_viva` do KAM-051 (o `com.` do
#: documento e ilustrativo); o stock ordena em vez de filtrar (`ESGOTADOS_NO_FIM`); e
#: a ordem acaba no `v.sku`,
#: para que dois candidatos com o mesmo score e o mesmo preco saiam sempre pela
#: mesma ordem. O `NULLS LAST` ja e a omissao de um `ASC` e esta escrito pela
#: razao do `test_oferta_viva.py`: o `sob_consulta` tem `preco_minor` nulo, e um
#: `DESC` futuro invertia-o em silencio.
#:
#: Parametros: `p_q_norm`, `p_q_or`, `p_qvec` (texto `[...]` ou nulo), o
#: `max_preco_minor` duas vezes, o `min_preco_minor` duas vezes (nulo = sem
#: filtro) e o `alvo_preco_minor` (nulo = sem alvo).
#:
#: KAM-386: a ultima condicao e para o `idx` ligado e o `agr` por ligar. Um documento escrito com a
#: ficha so serve aqui pelo **nome** ou pela marca: pela descricao, «quero comprar uma bicicleta»
#: punha no carrinho o capacete «para bicicleta». Sem ficha (a coluna nula), nada muda.
SQL_RESPOSTA: Final = """
  SELECT v.sku, c.o_product_ref AS product_ref, v.nome, v.preco_minor,
         v.preco_tipo, v.lido_em, c.o_score, v.stock_nivel, v.media_ref
    FROM (SELECT %s::text AS q_norm, %s::text AS q_or, %s::halfvec AS qvec) p
   CROSS JOIN LATERAL idx.candidatos(NULLIF(current_setting('app.tenant_id', true), '')::uuid,
                                     p.q_norm, p.q_or, p.qvec) c
    JOIN idx.search_doc d ON d.doc_id = c.o_doc_id
    JOIN platform.v_oferta_viva v
      ON v.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
     AND v.product_ref = c.o_product_ref
   WHERE v.publicado
     AND (%s::bigint IS NULL OR v.preco_minor <= %s::bigint)
     AND (%s::bigint IS NULL OR v.preco_minor >= %s::bigint)
     AND (d.caracteristicas_canon IS NULL OR c.o_rk_sem IS NOT NULL OR c.o_rk_tri IS NOT NULL
          OR ts_filter(d.fts, '{a}') @@ websearch_to_tsquery('idx.kamba_pt', p.q_or))
   ORDER BY c.o_score DESC, abs(v.preco_minor - %s::bigint) ASC NULLS LAST,
            v.preco_minor ASC NULLS LAST, v.sku
   LIMIT 3
"""

#: O primeiro termo da ordem com os esgotados no fim (KAM-390): `false` < `true`. O
#: melhor candidato nao desce, esgotado ou nao.
ESGOTADOS_NO_FIM: Final = "(v.stock_nivel = 'esgotado' AND v.o_score < m.melhor)"

#: A consulta do §6.3 com esse termo. O `melhor` le-se das linhas ja filtradas (um
#: produto por publicar que casasse melhor fazia descer o que o cliente ve em
#: primeiro) e **antes** do keyset, e por isso e o mesmo em todas as paginas.
SQL_COM_ESGOTADOS_NO_FIM: Final = f"""
  WITH v AS ({SQL_RESPOSTA.split("   ORDER BY", 1)[0]}  )
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         v.o_score, v.stock_nivel, v.media_ref, {ESGOTADOS_NO_FIM} AS no_fim
    FROM v CROSS JOIN (SELECT max(o_score) AS melhor FROM v) m
   WHERE true
   ORDER BY {ESGOTADOS_NO_FIM}, v.o_score DESC, abs(v.preco_minor - %s::bigint) ASC NULLS LAST,
            v.preco_minor ASC NULLS LAST, v.sku
   LIMIT 3
"""

#: Os filtros, pelo que custa larga-los. A soma dos que um candidato falha ordena os conjuntos a
#: largar: a menor de todas e o que se larga.
LARGAVEIS: Final = {"caracteristicas": 1, "categoria": 2, "marca": 4, "preco": 8, "produto": 16}

#: O `p_k` com filtros. **Proposta**: os que a pergunta traz filtram-se depois do `idx.candidatos`,
#: e com 40 uma loja com muitas camisas cortava a azul antes de a ver.
#: shortcut: numa loja com mais de 200 produtos a casar com a mesma palavra, o que o filtro pede
#: pode ficar de fora. Reve-se quando uma loja passar os 2 000 produtos.
CANDIDATOS_COM_FILTROS: Final = 200

#: A primeira palavra do nome do artigo, como o indice a escreve. Quem pede «óleo de palma» quer o «Óleo de palma»,
#: mesmo que a loja lhe tenha posto o tipo «Mercearia» e a outro o tipo «Óleos» (KAM-668).
PRIMEIRA_DO_NOME: Final = (
    "coalesce(substring(translate(lower(v.nome), 'áàâãäéèêëíìîïóòôõöúùûüçñ', 'aaaaaeeeeiiiiooooouuuucn')"
    " from '[[:alnum:]]+'), '')"
)

#: A consulta do §6.3 com os filtros do pedido (KAM-386). Uma so ida a base: cada candidato leva a
#: soma do que falha, e ficam os da menor. Um filtro que nao se pediu vai nulo e nao falha. Um
#: produto sem categoria escrita nao falha a categoria: chegou aqui pelas palavras dela. Quando o
#: que falha e o preco, o `o_score` passa a ser a distancia ao pedido: o mais perto vem primeiro, e o
#: cursor leva-a.
SQL_COM_FILTROS: Final = f"""
  WITH c AS (
    SELECT v.sku, c.o_product_ref AS product_ref, v.nome, v.preco_minor,
           v.preco_tipo, v.lido_em, c.o_score, v.stock_nivel, v.media_ref,
           GREATEST(COALESCE(v.preco_minor, {MAXIMO_BIGINT}) - %s::bigint,
                    %s::bigint - COALESCE(v.preco_minor, 0), 0) AS fora_do_preco,
           CASE WHEN d.fts @@ to_tsquery('idx.kamba_pt', %s) IS FALSE
                  OR NOT COALESCE(d.caracteristicas_canon, '{{}}') @> %s::text[] THEN 1 ELSE 0 END
         + CASE WHEN d.categoria_canon <> %s::text THEN 2 ELSE 0 END
         + CASE WHEN d.fts @@ to_tsquery('idx.kamba_pt', %s) IS FALSE THEN 4 ELSE 0 END
         + CASE WHEN d.fts @@ to_tsquery('idx.kamba_pt', %s) IS FALSE
                  OR EXISTS (SELECT FROM unnest(d.caracteristicas_canon) AS t(tipo)
                              WHERE starts_with(t.tipo, '{PREFIXO_DO_TIPO}') AND t.tipo <> ALL (%s::text[])
                                AND {PRIMEIRA_DO_NOME} <> ALL (%s::text[]))
                THEN 16 ELSE 0 END AS falha
      FROM idx.candidatos(NULLIF(current_setting('app.tenant_id', true), '')::uuid,
                          %s, %s, %s::halfvec, {CANDIDATOS_COM_FILTROS}) c
      JOIN idx.search_doc d ON d.doc_id = c.o_doc_id
      JOIN platform.v_oferta_viva v
        ON v.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
       AND v.product_ref = c.o_product_ref
     WHERE v.publicado
  ), p AS (SELECT c.*, falha + CASE WHEN fora_do_preco > 0 THEN 8 ELSE 0 END AS soma FROM c),
  v AS (
    SELECT sku, product_ref, nome, preco_minor, preco_tipo, lido_em, stock_nivel, media_ref, soma,
           CASE WHEN fora_do_preco > 0 THEN (-fora_do_preco)::real ELSE o_score END AS o_score
      FROM p WHERE soma = (SELECT min(soma) FROM p)
  )
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         v.o_score, v.stock_nivel, v.media_ref, {ESGOTADOS_NO_FIM} AS no_fim, v.soma
    FROM v CROSS JOIN (SELECT max(o_score) AS melhor FROM v) m
   WHERE true
   ORDER BY {ESGOTADOS_NO_FIM}, v.o_score DESC, abs(v.preco_minor - %s::bigint) ASC NULLS LAST,
            v.preco_minor ASC NULLS LAST, v.sku
   LIMIT 3
"""

#: O primeiro termo da ordem quando os esgotados nao vao para o fim: falso para todos.
_NUNCA_NO_FIM: Final = "(v.o_score IS NULL)"

#: O maior `limite` que a avaliacao pode pedir: o `p_k` por omissao do
#: `idx.candidatos` (§6.2). Acima dele a lista ja vem cortada pela funcao.
LIMITE_MAXIMO: Final = 40

#: A paginacao «ver mais» do §6.3 (KAM-356, calibracao assinada pelo fundador a
#: 2026-12-16): cada pagina tem **cinco** ofertas e o total nunca passa de
#: **quinze** (tres paginas). Ficam dentro do `LIMITE_MAXIMO` do tecto do SQL.
LIMITE_DA_PAGINA: Final = 5
LIMITE_DO_TOTAL: Final = 15

#: O keyset da paginacao (KAM-356), injectado antes do `ORDER BY` quando ha
#: cursor. **So as linhas a seguir ao cursor** na ordenacao total do §6.3. E uma
#: comparacao de linha uniforme: nega o `o_score` (para o `DESC` virar `>`) e
#: troca cada `NULL` pela sentinela `MAXIMO_BIGINT` (o `NULLS LAST` poe o nulo por
#: ultimo, que e o maior). O termo `abs(preco - alvo)` reconstroi-se do `alvo` do
#: turno — e por isso os tres campos `(o_score, preco_minor, sku)` do cursor
#: bastam, mesmo com o desempate do alvo no meio. O `o_score` compara-se como
#: `real`, que e o tipo que o `idx.candidatos` devolve (`db/indice.py`): o cursor
#: leva o texto curto do float4, que como `real` volta ao mesmo valor, e como
#: `double precision` era outro numero, e a ultima linha de cada pagina voltava
#: na seguinte (990 repeticoes em 1000 paginas no `db/desempenho_indice.py`).
KEYSET_DA_PAGINA: Final = """     AND (-c.o_score,
          COALESCE(abs(v.preco_minor - %s::bigint), %s::bigint),
          COALESCE(v.preco_minor, %s::bigint), v.sku)
        > (%s::real, %s::bigint, %s::bigint, %s::text)
"""


def sql_resposta(
    limite: int = LIMITE_DA_RESPOSTA,
    *,
    com_keyset: bool = False,
    esgotados_no_fim: bool = False,
    com_filtros: bool = False,
) -> str:
    """O `SQL_RESPOSTA` com outro `LIMIT` (avaliacao, KAM-064) e/ou keyset (KAM-356).

    A resposta ao cliente sao tres linhas (§6.3) e e sempre o `SQL_RESPOSTA`,
    o mesmo objecto. O executor do `golden_search` pede dez, para o
    `recall@10`, pela **mesma** consulta: a ordem e total (acaba no `sku`), e as
    tres primeiras de dez sao as tres da resposta. Com `com_keyset`, a consulta
    ganha o predicado da paginacao antes do `ORDER BY`. Com `esgotados_no_fim`
    (KAM-390), a ordem **e** o keyset ganham o mesmo primeiro termo. A de `com_filtros`
    (KAM-386) tem-no sempre.
    """
    if isinstance(limite, bool) or not isinstance(limite, int) or not 1 <= limite <= LIMITE_MAXIMO:
        raise ValueError(f"limite fora de 1..{LIMITE_MAXIMO}: {limite!r}")
    if com_filtros:
        sql = SQL_COM_FILTROS
    else:
        sql = SQL_COM_ESGOTADOS_NO_FIM if esgotados_no_fim else SQL_RESPOSTA
    if com_keyset:
        keyset = KEYSET_DA_PAGINA
        if esgotados_no_fim or com_filtros:
            keyset = keyset.replace("(-c.o_score", f"({ESGOTADOS_NO_FIM}, -v.o_score", 1)
            keyset = keyset.replace("> (%s::real", "> (%s::boolean, %s::real", 1)
        sql = sql.replace("   ORDER BY", f"{keyset}   ORDER BY", 1)
    if com_filtros and not esgotados_no_fim:
        sql = sql.replace(ESGOTADOS_NO_FIM, _NUNCA_NO_FIM)
    if limite != LIMITE_DA_RESPOSTA:
        sql = sql.replace(f"LIMIT {LIMITE_DA_RESPOSTA}\n", f"LIMIT {limite}\n", 1)
    return sql


def codificar_cursor(
    o_score: float, preco_minor: int | None, sku: str, *, no_fim: bool = False
) -> str:
    """O cursor opaco de keyset: o `(o_score, preco_minor, sku)` da ultima linha.

    Um `e` antes do `o_score` diz que a linha e das que passaram para o fim (KAM-390).

    Opaco e nao assinado: o `id` de um *quick-reply* e emitido por nos e o cliente
    nao o edita, e a consulta so ve a oferta viva do proprio tenant (RLS). A
    frescura trata-a o checkpointer, no no do grafo.
    """
    bruto = f"{'e' if no_fim else ''}{float(o_score)!r}|{'' if preco_minor is None else int(preco_minor)}|{sku}"
    return base64.urlsafe_b64encode(bruto.encode()).decode().rstrip("=")


def descodificar_cursor(cursor: str) -> tuple[float, int | None, str, bool] | None:
    """O `(o_score, preco_minor, sku, no_fim)` de um cursor, ou `None` se estiver corrompido.

    Um cursor malformado trata-se como ausente — e o no do grafo transforma isso
    em «a pesquisa expirou» (KAM-356); nunca rebenta a consulta.
    """
    try:
        preenchido = cursor + "=" * (-len(cursor) % 4)
        bruto = base64.urlsafe_b64decode(preenchido.encode()).decode()
        score_s, preco_s, sku = bruto.split("|", 2)
        no_fim = score_s.startswith("e")
        return float(score_s.removeprefix("e")), (int(preco_s) if preco_s else None), sku, no_fim
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None


def _vector(qvec: Sequence[float] | None) -> str | None:
    if qvec is None:
        return None
    return "[" + ",".join(repr(float(x)) for x in qvec) + "]"


def _score(linha: Sequence[Any] | Mapping[str, Any]) -> float:
    bruto = linha["o_score"] if isinstance(linha, Mapping) else linha[6]
    return float(bruto)


def _sku(linha: Sequence[Any] | Mapping[str, Any]) -> str:
    return linha["sku"] if isinstance(linha, Mapping) else linha[0]


def _preco_minor(linha: Sequence[Any] | Mapping[str, Any]) -> int | None:
    bruto = linha["preco_minor"] if isinstance(linha, Mapping) else linha[3]
    return None if bruto is None else int(bruto)


def _nivel(linha: Sequence[Any] | Mapping[str, Any]) -> str | None:
    return linha["stock_nivel"] if isinstance(linha, Mapping) else linha[7]


def _media_ref(linha: Sequence[Any] | Mapping[str, Any]) -> str | None:
    """A fotografia da oferta (KAM-362): a chave do STO, ou nada."""
    return linha.get("media_ref") if isinstance(linha, Mapping) else linha[8]


def _no_fim(linha: Sequence[Any] | Mapping[str, Any]) -> bool:
    """So a consulta com os esgotados no fim traz a coluna."""
    if isinstance(linha, Mapping):
        return bool(linha.get("no_fim"))
    return len(linha) > 9 and bool(linha[9])


def _todas(*condicoes: str | None, recusa: str | None) -> str | None:
    """As condicoes de uma pergunta juntas, e o que ela recusa: `to_tsquery` ou `None`."""
    partes = [f"({c})" for c in condicoes if c] + ([f"!({recusa})"] if recusa else [])
    return " & ".join(partes) or None


def _falha(linha: Sequence[Any] | Mapping[str, Any]) -> int:
    """So a consulta com filtros traz a coluna."""
    return int(linha["soma"] if isinstance(linha, Mapping) else linha[10])


def _linha(linha: Sequence[Any] | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(linha, Mapping):
        sku, ref, nome = linha["sku"], linha["product_ref"], linha["nome"]
        preco, tipo, lido = linha["preco_minor"], linha["preco_tipo"], linha["lido_em"]
    else:
        sku, ref, nome, preco, tipo, lido = linha[:6]
    return {
        "sku": sku,
        "product_ref": ref,
        "nome": nome,
        "preco_minor": preco,
        # KAM-630: um preco a zero nao se vende nem se diz. O numero fica, que o cursor precisa dele.
        "preco_tipo": "sob_consulta" if preco == 0 else tipo,
        "disponivel": DISPONIVEL.get(_nivel(linha) or ""),
        "fonte": FONTE,
        "lido_em": lido.isoformat() if hasattr(lido, "isoformat") else lido,
        "media_ref": _media_ref(linha),
    }


#: O tecto do servidor, por transaccao, quando o chamador o da (`SET LOCAL`).
SQL_TECTO: Final = """
  SELECT set_config('statement_timeout', %s, true)
"""


@dataclass(frozen=True)
class Procura:
    """A pergunta normalizada e o que ela encontrou.

    A `normalizacao` leva as perguntas que o AGR tem de fazer
    (`tokens_nao_resolvidos`, `desambiguacoes`, moeda estrangeira); as `linhas`
    sao as do contrato do §6.3, cada uma com o `o_score` ao lado. O `modo` e o
    que **correu**: `hibrido` so quando o vector foi ao `idx.candidatos`.
    """

    normalizacao: Normalizacao | None
    linhas: tuple[tuple[dict[str, Any], float], ...]
    modo: str = MODO_LEXICAL
    #: KAM-356: ha pagina seguinte, e o cursor opaco com que a pedir. So quando
    #: `procurar` corre em modo de paginacao (`pagina=True`); senao `False`/`None`.
    ha_mais: bool = False
    proximo_cursor: str | None = None
    #: KAM-390: por linha, se passou para o fim por estar esgotada. O cursor leva-o.
    no_fim: tuple[bool, ...] = ()
    #: KAM-386: os filtros do pedido que esvaziavam e se largaram, pelos nomes de `LARGAVEIS`.
    largados: tuple[str, ...] = ()
    #: KAM-386: as linhas casam com o produto, a marca, a categoria ou uma caracteristica pedida, e
    #: por isso servem mesmo com um `o_score` baixo.
    casam: bool = False
    #: KAM-386: nenhuma linha tem no nome ou na marca o que o cliente pediu. Mostram-se, e nao se
    #: escolhe uma por ele: quem quer comprar uma bicicleta nao pediu o capacete «para bicicleta».
    so_parecidos: bool = False
    #: KAM-386: os filtros que se leram do pedido.
    filtros: Filtros | None = None
    #: KAM-415: as linhas sao do tipo que o cliente descreveu, e nao das palavras que ele escreveu.
    descrito: bool = False
    #: KAM-668: a loja escreveu o tipo que o cliente pediu, e as linhas sao desse tipo.
    do_tipo: bool = False


def _mais_apertado(a: int | None, b: int | None) -> int | None:
    return b if a is None else a if b is None else min(a, b)


def procurar(
    conexao: Any,
    tenant: object,
    texto: str,
    *,
    origem: str = "texto",
    max_preco_minor: int | None = None,
    qvec: Sequence[float] | None = None,
    limiar: float = LIMIAR_DE_PALAVRA,
    tecto_ms: int | None = None,
    cache: lexico_mod.Cache = lexico_mod.CACHE,
    vectorial: ConsultaVectorial | None = None,
    relogio: Callable[[], float] = time.monotonic,
    limite: int = LIMITE_DA_RESPOSTA,
    cursor_da_pagina: str | None = None,
    pagina: bool = False,
    esgotados_no_fim: bool = False,
    com_filtros: bool = False,
) -> Procura:
    """Normaliza a pergunta (§5.1) e devolve ate tres ofertas publicadas.

    O `limite` so serve a avaliacao do KAM-064 (`sql_resposta`); quem responde
    ao cliente nao o passa.

    Com `pagina=True` corre em modo de paginacao (KAM-356): pede `limite` ofertas
    a seguir ao `cursor_da_pagina` (nenhum = primeira pagina), busca uma a mais
    para saber se ha pagina seguinte, e devolve `ha_mais` e `proximo_cursor` na
    `Procura`. Um `cursor_da_pagina` corrompido conta como ausente (primeira
    pagina), e e o no do grafo que decide «a pesquisa expirou» pela frescura.

    O `tenant` so serve para abrir a transaccao (`tenant_guard.tx`), que recusa
    `None`, vazio e o que nao for UUID antes de tocar na base. Uma pergunta que
    normalizada fique vazia devolve vazio sem consulta: o `websearch_to_tsquery`
    de nada e um aviso, nao uma pesquisa. O `tecto_ms` poe o `statement_timeout`
    **do lado do servidor**, local a transaccao: um tecto so no cliente deixava
    a consulta a correr na base depois de o turno desistir dela. O tempo que o
    vector da pergunta levou **desconta-se** dele: o tecto e da pesquisa toda.

    Com `vectorial`, tenta o modo hibrido (ver a nota do modulo); um `qvec`
    dado explicitamente e usado tal como vem, e serve os ensaios da funcao.
    """
    if isinstance(max_preco_minor, bool) or (
        max_preco_minor is not None and not isinstance(max_preco_minor, int)
    ):
        raise TypeError("max_preco_minor e unidade menor inteira (dicionario §2)")
    # KAM-356: a posicao do keyset decodifica-se **antes** do `with`, que reusa o
    # nome `cursor` para o cursor da DB. Uma a mais do que a pagina, para saber se
    # ha pagina seguinte sem um COUNT (as paginas sao de cinco, abaixo do tecto).
    posicao = descodificar_cursor(cursor_da_pagina) if (pagina and cursor_da_pagina) else None
    limite_sql = min(limite + 1, LIMITE_MAXIMO) if pagina else limite
    modelo_esperado: str | None = None
    pergunta: Normalizacao | None = None
    if qvec is None and vectorial is not None:
        inicio = relogio()
        # Uma transaccao curta para o modelo e para a normalizacao: o vector
        # pede-se **fora** de qualquer transaccao, que nao fica aberta durante a
        # ida ao fornecedor. A normalizacao vem **antes** do vector: uma
        # pergunta que normalizada fica vazia («ate 5000 kz») nao pesquisa nada,
        # e o vector dela era uma transferencia sem uso (achado 4 da revisao).
        with tx(conexao, tenant) as previo:
            previo.execute(SQL_MODELOS_DO_INDICE)
            estado = modelo_do_indice(previo.fetchall())
            lexico, vocabulario = cache.entradas(previo, tenant, a_par_do_indice=com_filtros)
            pergunta = normalizar(
                texto, tenant, origem, lexico=lexico, vocabulario=vocabulario
            )
        if not pergunta.q_norm:
            return Procura(pergunta, ())
        if estado.misturado:
            vectorial.mistura()
        elif estado.modelo is not None:
            # O prazo do vector e o tecto da pesquisa menos a reserva dela,
            # contado **daqui**: a porta e a transaccao de cima ja gastaram.
            prazo = (
                None
                if tecto_ms is None
                else inicio + (tecto_ms - RESERVA_DA_PESQUISA_MS) / 1000
            )
            resultado = vectorial.vector(
                str(tenant), texto, estado.modelo, enviar=pergunta.q_norm, prazo=prazo
            )
            qvec, modelo_esperado = resultado.qvec, resultado.modelo
        if tecto_ms is not None:
            tecto_ms = max(1, int(tecto_ms - (relogio() - inicio) * 1000))
    with tx(conexao, tenant) as cursor:
        if tecto_ms is not None:
            cursor.execute(SQL_TECTO, (str(int(tecto_ms)),))
        if modelo_esperado is not None:
            # O indice pode ter mudado de modelo entre as duas transaccoes: um
            # vector so se compara com vectores do modelo que o gerou.
            cursor.execute(SQL_MODELOS_DO_INDICE)
            if modelo_do_indice(cursor.fetchall()).modelo != modelo_esperado:
                qvec = None
                if vectorial is not None:
                    vectorial.mistura()
        if pergunta is None:
            lexico, vocabulario = cache.entradas(cursor, tenant, a_par_do_indice=com_filtros)
            pergunta = normalizar(
                texto, tenant, origem, lexico=lexico, vocabulario=vocabulario
            )
        if not pergunta.q_norm:
            return Procura(pergunta, ())
        restricoes = pergunta.restricoes
        tecto = _mais_apertado(max_preco_minor, restricoes.max_preco_minor)
        filtros, produto, q_or = Filtros(), Produto(), pergunta.q_or
        if com_filtros:
            conhecidos = cache.conhecidos(cursor, tenant)
            filtros, produto = extrair(
                pergunta, conhecidos, vocabulario, negadas(texto), enumeradas(texto)
            )
            filtros = replace(filtros, max_preco_minor=tecto)
            # Numa loja com tipos, tambem a palavra como ela a escreveu: «portátil» e «Portáteis» tem radicais diferentes.
            do_tipo = produto.palavras if conhecidos.tipos and produto.no_nome else ()
            q_or = SEPARADOR_OR.join(dict.fromkeys((*produto.termos, *do_tipo)))
            com_filtros = filtros.algum or bool(produto.palavras) or bool(produto.tipos)
            if not com_filtros and not produto.desconhecido and qvec is None:
                # «Quero comprar esse»: nao ha nada que procurar, diga uma descricao o que disser.
                return Procura(pergunta, ())
        sql = sql_resposta(
            limite_sql,
            com_keyset=posicao is not None,
            esgotados_no_fim=esgotados_no_fim,
            com_filtros=com_filtros,
        )
        cursor.execute(SQL_LIMIAR, (str(limiar),))
        parametros: list[Any] = [pergunta.q_norm, q_or, _vector(qvec)]
        condicoes: tuple[Any, ...] = ()
        if com_filtros:
            if filtros.categoria is not None:
                # «Que roupa tem?»: a palavra do cliente nao esta no produto, e o id dela esta.
                parametros[1] = SEPARADOR_OR.join(
                    [q_or, *filtros.categoria.split("_")]
                )
            marcas = _todas(tsquery(filtros.marcas, "A"), recusa=tsquery(filtros.sem_marcas, "A"))
            caracteristicas = _todas(
                *(tsquery(g, "AC") for g in filtros.caracteristicas),
                tsquery(produto.e_mais, "A"),
                recusa=tsquery(filtros.sem_caracteristicas, "AC"),
            )
            do_produto = tsquery(produto.palavras, "A" if produto.no_nome else "")
            condicoes = (
                caracteristicas or filtros.com_nao or None, filtros.categoria, marcas,
                do_produto or produto.tipos or None,
            )
            parametros = [
                tecto, restricoes.min_preco_minor, caracteristicas, list(filtros.com_nao),
                filtros.categoria, marcas, do_produto, list(produto.tipos) or None, list(produto.palavras),
                *parametros,
            ]
        else:
            parametros += [tecto, tecto, *(restricoes.min_preco_minor,) * 2]
        if posicao is not None:
            # Os sete parametros do keyset (oito com os esgotados no fim ou os filtros), pela
            # ordem dos `%s` de `KEYSET_DA_PAGINA`. O `alvo` do lado esquerdo e o mesmo do `ORDER BY`;
            # a `dist` do cursor reconstroi-se dele, e um `preco` nulo e a sentinela.
            ks_score, ks_preco, ks_sku, ks_no_fim = posicao
            alvo = restricoes.alvo_preco_minor
            dist = (
                abs(ks_preco - alvo)
                if ks_preco is not None and alvo is not None
                else MAXIMO_BIGINT
            )
            parametros += [
                restricoes.alvo_preco_minor,
                MAXIMO_BIGINT,
                MAXIMO_BIGINT,
                *((ks_no_fim,) if esgotados_no_fim or com_filtros else ()),
                -ks_score,
                dist,
                MAXIMO_BIGINT if ks_preco is None else ks_preco,
                ks_sku,
            ]
        parametros.append(restricoes.alvo_preco_minor)
        cursor.execute(sql, tuple(parametros))
        linhas = cursor.fetchall()
    largados: tuple[str, ...] = ()
    casam = so_parecidos = False
    if com_filtros and linhas:
        # Todas as linhas falham o mesmo: sao as da menor soma.
        falha = _falha(linhas[0])
        largados = tuple(nome for nome, bit in LARGAVEIS.items() if falha & bit)
        if produto.desconhecido:
            # «Geladeira Samsung» numa loja sem geladeiras: ha a marca, e nao o que se pediu.
            largados += ("produto",)
        casam = any(
            condicao is not None and not falha & bit
            for condicao, bit in zip(condicoes, (1, 2, 4, 16), strict=True)
        )
        nomeado = produto.no_nome or bool(filtros.marcas) or bool(produto.tipos)
        so_parecidos = bool(largados) or not nomeado
    ha_mais = False
    proximo: str | None = None
    if pagina:
        # KAM-356: devolve a linha-sonda (a `limite+1`) **sem aparar**. Quem
        # conhece o pontuador e o limiar (`tls/idx.py`) apara pelo limiar e
        # recalcula o `ha_mais`/`proximo_cursor` sobre as ofertas que ficam, para
        # o «ver mais» nunca levar a uma pagina sem ofertas (achado 1 da revisao
        # adversarial: o limiar vive no grafo, a seguir a esta consulta). O
        # `ha_mais`/`proximo_cursor` daqui sao a conta **crua**, para um chamador
        # sem limiar; o `_score` e o `o_score` cru, que e o que o keyset compara.
        mostradas = linhas[:limite]
        ha_mais = len(linhas) > limite
        if mostradas:
            ultima = mostradas[-1]
            proximo = codificar_cursor(
                _score(ultima), _preco_minor(ultima), _sku(ultima),
                no_fim=_no_fim(ultima),
            )
    return Procura(
        pergunta,
        tuple((_linha(linha), _score(linha)) for linha in linhas),
        MODO_LEXICAL if qvec is None else MODO_HIBRIDO,
        ha_mais=ha_mais,
        proximo_cursor=proximo,
        no_fim=tuple(_no_fim(linha) for linha in linhas),
        largados=largados,
        casam=casam,
        so_parecidos=so_parecidos,
        filtros=filtros if com_filtros else None,
        do_tipo=bool(linhas) and bool(produto.tipos) and "produto" not in largados,
    )


def candidatos(
    conexao: Any,
    tenant: object,
    texto: str,
    *,
    max_preco_minor: int | None = None,
    qvec: Sequence[float] | None = None,
    limiar: float = LIMIAR_DE_PALAVRA,
    tecto_ms: int | None = None,
) -> tuple[tuple[dict[str, Any], float], ...]:
    """Ate tres ofertas publicadas, cada uma com o `o_score` do RRF ao lado.

    A linha e a do contrato do §6.3; o `o_score` **nao** entra nela — e da
    ordenacao e do limiar de quem chama (o `retrieve` do AGR, pelo
    `kamba_agr.tls.idx`), e nao diz respeito ao cliente. E o `procurar` sem a
    normalizacao a vista.
    """
    return procurar(
        conexao, tenant, texto,
        max_preco_minor=max_preco_minor, qvec=qvec, limiar=limiar, tecto_ms=tecto_ms,
    ).linhas


def pesquisar(
    conexao: Any,
    tenant: object,
    texto: str,
    *,
    max_preco_minor: int | None = None,
    qvec: Sequence[float] | None = None,
    limiar: float = LIMIAR_DE_PALAVRA,
) -> tuple[dict[str, Any], ...]:
    """Ate tres ofertas publicadas do tenant, no contrato do §6.3 e so nele."""
    return tuple(
        linha
        for linha, _ in candidatos(
            conexao, tenant, texto,
            max_preco_minor=max_preco_minor, qvec=qvec, limiar=limiar,
        )
    )
