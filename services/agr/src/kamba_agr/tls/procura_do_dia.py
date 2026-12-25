"""O que se procurou numa loja, contado por dia (KAM-412).

Uma pesquisa respondida soma um a cada palavra dela **que ja esta no nome de um produto
a venda**, e a cada produto que encontrou, na `dat.procura_dia`.

## O que nunca se grava

O texto do cliente nao sai daqui. Uma palavra que nao esteja no catalogo da loja cai na
propria consulta que grava, e com ela caem o nome, a morada e o telefone de quem escreveu.
Uma palavra so de algarismos cai antes. A linha nao leva contacto, conversa nem turno. A
descricao do produto fica de fora do vocabulario: e texto livre, e cabia la quase tudo.

O preco e nao se saber o que se procurou **e a loja nao tem**: essa palavra e texto do
cliente, e o §10.1 do `docs/tecnica/06` so a deixa sair com cinco pessoas diferentes.

## Uma pesquisa nao falha por isto

Corre depois de a resposta estar pronta, numa transaccao propria com um tecto curto. O que
correr mal perde a contagem, avisa com o nome do erro, e mais nada.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Final

from kamba_core import tenant_guard

from .especificacoes import Pedido

#: So `ligada` a liga. A mesma do COM, do *job* `indicadores` e do painel.
VARIAVEL_DOS_INDICADORES: Final = "KAMBA_INDICADORES"

#: O tecto da escrita, em ms. *Proposta*: ninguem espera mais do que isto por uma contagem.
TECTO_MS: Final = 150

#: Quantas palavras de uma pergunta se contam, as primeiras. *Proposta*: um texto comprido levava a
#: consulta ao tecto (119 ms com 60 palavras e 5 000 produtos), e perdia-se tudo.
MAXIMO_DE_PALAVRAS: Final = 20

#: De 3 a 24 caracteres e com uma letra: «13» e um telefone ficam de fora. Igual ao
#: `procura_dia_chave_ck`.
_PALAVRA: Final = re.compile(r"(?=[^a-z]*[a-z])[a-z0-9-]{3,24}", re.ASCII)

SQL_TECTO: Final = "SELECT set_config('statement_timeout', %s, true), set_config('lock_timeout', %s, true)"

#: As chaves ordenadas: duas pesquisas ao mesmo tempo trancam as linhas pela mesma ordem.
#: O dono a experimentar a loja, e a conversa de ensaio, nao sao procura.
#: Os parametros vao pela ordem: palavras, skus, loja, contacto, contacto.
SQL_CONTAR: Final = """
  INSERT INTO dat.procura_dia AS p (tenant_id, dia, tipo, chave)
  SELECT t.id, (now() AT TIME ZONE 'Africa/Luanda')::date, c.tipo, c.chave
    FROM platform.tenants t
   CROSS JOIN LATERAL (
         SELECT 'termo' AS tipo, w.palavra AS chave
           FROM unnest(%s::text[]) AS w(palavra)
          WHERE to_tsvector('idx.kamba_pt'::regconfig, w.palavra) <> ''::tsvector
            AND EXISTS (
                SELECT 1 FROM idx.search_doc d
                 WHERE d.tenant_id = t.id AND d.visivel
                   AND strpos(concat(' ', d.nome_norm, ' '), concat(' ', w.palavra, ' ')) > 0)
         UNION ALL
         SELECT 'produto', s.sku FROM unnest(%s::text[]) AS s(sku)
   ) c
   WHERE t.id = %s::uuid
     AND t.owner_contact_id IS DISTINCT FROM %s::uuid
     AND NOT EXISTS (
         SELECT 1 FROM platform.conversations v
          WHERE v.tenant_id = t.id AND v.contact_id = %s::uuid AND v.is_test)
   ORDER BY c.tipo, c.chave
  ON CONFLICT (tenant_id, dia, tipo, chave) DO UPDATE SET vezes = p.vezes + 1
"""


def palavras(texto: str) -> list[str]:
    """As palavras da pergunta normalizada que podem ser contadas, uma vez cada."""
    return sorted(list(dict.fromkeys(p for p in texto.split() if _PALAVRA.fullmatch(p)))[:MAXIMO_DE_PALAVRAS])


def contar(pedido: Pedido, texto: str, skus: Iterable[str], aviso: Callable[[str], None]) -> None:
    """Soma a pesquisa ao dia. Nunca levanta: o que correr mal vai para o `aviso`, com o nome do erro."""
    unicos = sorted({s for s in skus if s})
    aceites = palavras(texto)
    if not aceites and not unicos:
        return
    tenant, contacto = pedido.ctx.tenant_id, pedido.ctx.contact_id
    try:
        with tenant_guard.tx(pedido.ligacao, tenant) as cursor:
            cursor.execute(SQL_TECTO, (str(TECTO_MS), str(TECTO_MS)))
            cursor.execute(SQL_CONTAR, (aceites, unicos, tenant, contacto, contacto))
    except Exception as erro:  # noqa: BLE001 — uma contagem perdida nao pode partir a pesquisa
        aviso(type(erro).__name__)


__all__ = ["SQL_CONTAR", "TECTO_MS", "VARIAVEL_DOS_INDICADORES", "contar", "palavras"]
