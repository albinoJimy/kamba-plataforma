"""A leitura das definicoes de uma loja (KAM-425).

A gemea de `packages/core-ts/src/definicoes/leitura.ts`, com os mesmos casos
(`policy/definicoes_da_loja.casos.json`):

    sem linha, ou valor nulo               a omissao do catalogo
    valor gravado que o catalogo aceita    esse valor
    valor gravado que ja nao aceita        a omissao, e `fora_do_catalogo=True`
    a base falha                           levanta

Corre na transaccao de quem chama, ja com o tenant no contexto (`tenant_guard`),
e nao tem cache.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from ..tenant_guard import normalizar_tenant
from .catalogo import CATALOGO, Definicao, Valor

#: A versao mais alta de cada chave pedida. Os parametros sao `(chaves, tenant)`.
SQL_LER_DEFINICOES: Final = """
  SELECT k.chave, s.versao, s.valor
    FROM unnest(%s::text[]) AS k(chave)
    CROSS JOIN LATERAL (
      SELECT versao, valor
        FROM platform.tenant_settings
       WHERE tenant_id = %s::uuid AND chave = k.chave
       ORDER BY versao DESC
       LIMIT 1
    ) s
"""


class _Resultado(Protocol):
    linhas: Sequence[Mapping[str, object]]


class ClienteSql(Protocol):
    """O `ClienteSql` do `kamba_core.ten`: uma ligacao, com o contexto do tenant."""

    def executar(self, sql: str, parametros: Sequence[object] = ()) -> _Resultado: ...


@dataclass(frozen=True)
class DefinicaoDaLoja:
    """Uma definicao, como vale para a loja agora."""

    chave: str
    #: O que se aplica: o da loja, ou a omissao.
    valor: Valor
    #: A versao da ultima linha gravada, ou 0.
    versao: int
    #: `True` se o valor foi escolhido pela loja.
    da_loja: bool
    #: `True` se ha um valor gravado que o catalogo ja nao aceita.
    fora_do_catalogo: bool


def resolver(definicao: Definicao, versao: int, gravado: object) -> DefinicaoDaLoja:
    """O que vale, dada a ultima linha da definicao (`versao` 0 e `None` sem linha)."""
    da_loja = definicao.aceita(gravado)
    return DefinicaoDaLoja(
        chave=definicao.chave,
        valor=gravado if da_loja else definicao.omissao,  # type: ignore[arg-type]
        versao=versao,
        da_loja=da_loja,
        fora_do_catalogo=gravado is not None and not da_loja,
    )


def ler_definicoes(
    bd: ClienteSql, tenant_id: object, definicoes: Sequence[Definicao] = CATALOGO
) -> tuple[DefinicaoDaLoja, ...]:
    """As definicoes pedidas (todas, por omissao), pela ordem em que se pedem."""
    tenant = normalizar_tenant(tenant_id)
    linhas = bd.executar(SQL_LER_DEFINICOES, ([d.chave for d in definicoes], tenant)).linhas
    por_chave = {str(linha["chave"]): linha for linha in linhas}
    saida = []
    for definicao in definicoes:
        linha = por_chave.get(definicao.chave)
        saida.append(resolver(definicao, 0 if linha is None else int(str(linha["versao"])),
                              None if linha is None else linha["valor"]))
    return tuple(saida)
