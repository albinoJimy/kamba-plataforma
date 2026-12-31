"""Os artigos da loja de que uma mensagem fala, para nao se esconderem a quem a classifica (KAM-604).

O detector troca por `PESSOA_1` o que lhe parece um nome, e «quero o Oraimo» perdia o artigo.

**Nao se entrega o catalogo inteiro**, como a `PortaDeCatalogo` do KAM-112 faria: ela protege cada palavra dos nomes, e
uma loja com um «Vestido Rosa» deixava seguir a Rosa de «e para entregar a Rosa». Aqui a palavra que tambem e nome de
pessoa so vale com o nome do artigo escrito por inteiro.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any, Final, NamedTuple

from kamba_core import tenant_guard

from .privacidade.catalogo import COMPRIMENTO_MINIMO
from .privacidade.dicionarios import APELIDOS, NOMES_PROPRIOS, dobrar

#: Ordem estavel, para que o tecto corte sempre pelo mesmo sitio.
SQL_NOMES: Final = "SELECT nome FROM platform.v_oferta_viva WHERE tenant_id = %s AND publicado ORDER BY sku LIMIT %s"
#: shortcut: 5000 artigos por loja, e acima disso o nome volta a poder esconder-se; reve-se no KAM-109.
MAXIMO: Final = 5_000
#: Um artigo novo demora ate cinco minutos a deixar de se esconder. *Proposta*.
VALIDADE_S: Final = 300.0
#: Depois de uma falha espera-se antes de voltar a base: a mensagem segue, com o nome escondido.
ESPERA_DA_FALHA_S: Final = 30.0

_PALAVRA: Final = re.compile(r"\w+")
_DE_PESSOA: Final = frozenset(NOMES_PROPRIOS) | frozenset(APELIDOS)


def _palavras(texto: str) -> list[str]:
    return _PALAVRA.findall(dobrar(texto))


class Ditos(NamedTuple):
    """O que a mensagem diz dos artigos. So num nome inteiro nem um lugar se esconde: «Cerveja Luanda»."""

    inteiros: tuple[str, ...] = ()
    soltas: tuple[str, ...] = ()


NENHUM: Final = Ditos()


class NomesDosArtigos:
    """`ditos(tenant_id, texto)`: sincrona, e quem chama ja esta fora do ciclo de eventos."""

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        *,
        aviso: Callable[[], None] | None = None,
        relogio: Callable[[], float] = time.monotonic,
    ) -> None:
        self._abrir = abrir_ligacao
        self._aviso = aviso
        self._relogio = relogio
        #: `tenant_id -> (ate quando vale, nomes inteiros, palavras que nao sao nome de ninguem)`.
        self._lidos: dict[str, tuple[float, tuple[str, ...], frozenset[str]]] = {}

    def ditos(self, tenant_id: str, texto: str) -> Ditos:
        if not tenant_id:
            return NENHUM
        _, inteiros, soltas = self._da_loja(tenant_id)
        palavras = _palavras(texto)
        corrido = f" {' '.join(palavras)} "
        return Ditos(
            tuple(n for n in inteiros if f" {n} " in corrido), tuple(sorted(soltas.intersection(palavras)))
        )

    def _da_loja(self, tenant_id: str) -> tuple[float, tuple[str, ...], frozenset[str]]:
        agora = self._relogio()
        guardado = self._lidos.get(tenant_id)
        if guardado is not None and agora < guardado[0]:
            return guardado
        try:
            partidos = [_palavras(nome) for nome in self._ler(tenant_id)]
        except Exception:  # noqa: BLE001 — um nome escondido a mais nao para a conversa
            if self._aviso is not None:
                self._aviso()
            # O que se leu antes ainda serve.
            novo = (agora + ESPERA_DA_FALHA_S, *(guardado[1:] if guardado else ((), frozenset())))
        else:
            novo = (
                agora + VALIDADE_S,
                tuple(" ".join(p) for p in partidos if p),
                frozenset(w for p in partidos for w in p if len(w) >= COMPRIMENTO_MINIMO) - _DE_PESSOA,
            )
        self._lidos[tenant_id] = novo
        return novo

    def _ler(self, tenant_id: str) -> list[str]:
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(SQL_NOMES, (tenant_id, MAXIMO))
                return [str(linha[0]) for linha in cursor.fetchall()]
        finally:
            try:
                ligacao.close()
            except Exception:  # noqa: BLE001 — a leitura ja aconteceu
                pass


__all__ = ["Ditos", "MAXIMO", "NENHUM", "NomesDosArtigos", "SQL_NOMES", "VALIDADE_S"]
