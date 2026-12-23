"""As definicoes da loja (KAM-425): o catalogo e a leitura comum em Python."""

from __future__ import annotations

from .catalogo import CATALOGO, SILENCIO_DO_DONO, VERSAO, Booleano, Definicao, Escolha, Inteiro, Valor
from .leitura import SQL_LER_DEFINICOES, ClienteSql, DefinicaoDaLoja, ler_definicoes, resolver

__all__ = [
    "CATALOGO",
    "SILENCIO_DO_DONO",
    "SQL_LER_DEFINICOES",
    "VERSAO",
    "Booleano",
    "ClienteSql",
    "Definicao",
    "DefinicaoDaLoja",
    "Escolha",
    "Inteiro",
    "Valor",
    "ler_definicoes",
    "resolver",
]
