"""O que se sugere a quem acabou de juntar um artigo ao carrinho (KAM-413).

Primeiro o que na loja se comprou com esse artigo, e depois o que e da mesma categoria. So le dados
**desta** loja: o tenant e o do contexto, e nenhuma consulta o recebe por parametro. O preco e o stock que
o cliente le vem depois, da leitura viva da tool `get_price_stock`; daqui so sai o que mostrar.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any, Final

from kamba_core.catalogo.categorias import OUTRA
from kamba_core.definicoes import ler_definicoes
from kamba_core.definicoes.catalogo import CARRINHO_SUGERIR
from kamba_core.tenant_guard import tx

from .ajuda import _ACTIVA, _DO_TENANT
from .pesquisa import SQL_TECTO, _linha

#: Quantos produtos se sugerem (letra do ticket).
MAXIMO_DE_SUGESTOES: Final = 3

#: Quantas pessoas diferentes tem de ter comprado os dois, ou um artigo, para isso pesar no que se mostra.
#: Com menos, a sugestao dizia o que uma pessoa comprou, e nao o que costuma ir junto. *Proposta*.
MINIMO_DE_PESSOAS: Final = 3

#: Que compras contam: as mais recentes, e so destes dias. *Proposta*.
DIAS_DAS_COMPRAS: Final = 180
MAXIMO_DE_COMPRAS: Final = 1_000

#: Os parametros sao o `sku` que se juntou e os do carrinho. Uma combinacao (KAM-389) conta pelo produto dela,
#: no carrinho, nas compras e no que se sugere. Um `sob_consulta` nao vai a carrinho, e nao se sugere. As
#: compras do dono, o de agora e os de antes, e as de ensaio nao sao de clientes, e duas fichas fundidas sao uma
#: pessoa: as regras dos indicadores (`SQL_PESSOAS` e `SQL_CALCULAR`, KAM-412).
SQL_SUGESTOES: Final = f"""
  WITH RECURSIVE a AS (
    SELECT coalesce(o.variante_de, o.sku) AS ref, o.preco_minor, d.categoria_canon AS categoria
      FROM platform.offer_terms o
      LEFT JOIN idx.search_doc d ON d.tenant_id = o.tenant_id AND d.product_ref = coalesce(o.variante_de, o.sku)
     WHERE o.tenant_id = {_DO_TENANT} AND o.sku = %s
  ), cadeia(de, para, passos) AS (
    SELECT contact_id, merged_into, 1 FROM platform.contacts
     WHERE tenant_id = {_DO_TENANT} AND merged_into IS NOT NULL
    UNION ALL
    SELECT k.de, c.merged_into, k.passos + 1
      FROM cadeia k JOIN platform.contacts c ON c.tenant_id = {_DO_TENANT} AND c.contact_id = k.para
     WHERE c.merged_into IS NOT NULL AND k.passos < 16
  ), fundidos AS MATERIALIZED (
    SELECT DISTINCT ON (de) de, para FROM cadeia ORDER BY de, passos DESC
  ), da_casa AS MATERIALIZED (
    SELECT coalesce(f.para, x.contact_id) AS contact_id
      FROM (SELECT owner_contact_id AS contact_id FROM platform.tenants
             WHERE id = {_DO_TENANT} AND owner_contact_id IS NOT NULL
            UNION SELECT contact_id FROM platform.contacts
             WHERE tenant_id = {_DO_TENANT} AND papel_mudou_at IS NOT NULL
            UNION SELECT contact_id FROM platform.conversations WHERE tenant_id = {_DO_TENANT} AND is_test) x
      LEFT JOIN fundidos f ON f.de = x.contact_id
  ), compras AS MATERIALIZED (
    SELECT o.id, coalesce(f.para, o.contact_id) AS contact_id, o.lines_snapshot
      FROM platform.orders_mirror o LEFT JOIN fundidos f ON f.de = o.contact_id
     WHERE o.tenant_id = {_DO_TENANT} AND o.deleted_at IS NULL
       AND o.paga_at > now() - make_interval(days => {DIAS_DAS_COMPRAS})
       AND o.estado NOT IN ('cancelada', 'reembolso_pendente', 'em_disputa', 'reembolsada')
       AND NOT EXISTS (SELECT FROM da_casa c WHERE c.contact_id = coalesce(f.para, o.contact_id))
     ORDER BY o.criado_at DESC
     LIMIT {MAXIMO_DE_COMPRAS}
  ), linhas AS MATERIALIZED (
    SELECT DISTINCT c.id, c.contact_id, coalesce(o.variante_de, l.linha ->> 'sku') AS ref
      FROM compras c
     CROSS JOIN LATERAL jsonb_array_elements(c.lines_snapshot) AS l(linha)
      LEFT JOIN platform.offer_terms o ON o.tenant_id = {_DO_TENANT} AND o.sku = l.linha ->> 'sku'
  ), vendidos AS (
    SELECT ref, count(DISTINCT contact_id) AS pessoas
      FROM linhas GROUP BY ref HAVING count(DISTINCT contact_id) >= {MINIMO_DE_PESSOAS}
  ), juntos AS (
    SELECT l.ref, count(DISTINCT l.contact_id) AS pessoas
      FROM linhas l
     WHERE l.id IN (SELECT x.id FROM linhas x JOIN a ON a.ref = x.ref)
     GROUP BY l.ref HAVING count(DISTINCT l.contact_id) >= {MINIMO_DE_PESSOAS}
  )
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em,
         0::real AS o_score, v.stock_nivel, v.media_ref
    FROM a
    JOIN idx.search_doc d ON d.tenant_id = {_DO_TENANT} AND d.visivel
    JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
    LEFT JOIN juntos j ON j.ref = d.product_ref
    LEFT JOIN vendidos n ON n.ref = d.product_ref
   WHERE v.publicado AND v.stock_nivel <> 'esgotado' AND v.preco_tipo <> 'sob_consulta'
     AND (j.ref IS NOT NULL OR (d.categoria_canon = a.categoria AND a.categoria <> '{OUTRA}'))
     AND d.product_ref NOT IN (
       SELECT coalesce(o.variante_de, o.sku) FROM platform.offer_terms o
        WHERE o.tenant_id = {_DO_TENANT} AND o.sku = ANY(%s::text[]))
     AND {_ACTIVA}
   ORDER BY (j.ref IS NULL), j.pessoas DESC NULLS LAST, (v.stock_nivel <> 'com_stock'),
            n.pessoas DESC NULLS LAST, abs(v.preco_minor - a.preco_minor) ASC NULLS LAST, v.sku
   LIMIT {MAXIMO_DE_SUGESTOES}
"""


class _DoCursor:
    """O cursor desta transaccao na forma que o `ler_definicoes` pede."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def executar(self, sql: str, parametros: Sequence[object] = ()) -> Any:
        self._cursor.execute(sql, tuple(parametros))
        colunas = [c[0] for c in self._cursor.description]
        return SimpleNamespace(
            linhas=[l if hasattr(l, "keys") else dict(zip(colunas, l, strict=True)) for l in self._cursor.fetchall()]
        )


def sugestoes(conexao: Any, tenant: object, skus: Sequence[str], *, tecto_ms: int) -> tuple[dict[str, Any], ...]:
    """Ate tres produtos para juntar a um carrinho, no contrato do §6.3; nada se a loja as desligou.

    `skus` sao os artigos do carrinho, **com o que se acabou de juntar a frente**.
    """
    if not skus:
        return ()
    inicio = time.monotonic()
    with tx(conexao, tenant) as cursor:
        cursor.execute(SQL_TECTO, (str(max(1, int(tecto_ms))),))
        [sugerir] = ler_definicoes(_DoCursor(cursor), tenant, (CARRINHO_SUGERIR,))
        if not sugerir.valor:
            return ()
        # O tecto e das duas leituras juntas, e nao de cada uma.
        gastos = int((time.monotonic() - inicio) * 1_000)
        cursor.execute(SQL_TECTO, (str(max(1, int(tecto_ms) - gastos)),))
        cursor.execute(SQL_SUGESTOES, (skus[0], list(skus)))
        return tuple(_linha(linha) for linha in cursor.fetchall())


__all__ = ["MAXIMO_DE_SUGESTOES", "MINIMO_DE_PESSOAS", "sugestoes"]
