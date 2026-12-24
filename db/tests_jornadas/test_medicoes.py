"""As medicoes de `staging` que nao precisam de `staging`, em cada PR (KAM-473; gate G1, so aviso).

Cada ensaio corre o guiao inteiro de um comando de `tools/k3s_staging`, sem uma linha mudada, com o
`kubectl_falso.py` no lugar do `kubectl`. Um guiao novo entra aqui com uma linha em `GUIOES`.

**O que isto nao prova**, e continua a medir-se em `staging`: a entrega da Meta, o modelo real, o Chatwoot
real, uma instalacao, e as flags que estao mesmo nos Pods.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest

from tests_jornadas.pilha import RAIZ
from tests_jornadas.pilha_da_loja import PilhaDaLoja

from k3s_staging import (  # noqa: I001  (o `pilha_da_loja` poe `tools/` no caminho)
    cancelar, carrinho, carrinho_guardado, consulta, definicoes, entregas, levantamento, pagamento, pontos_na_conversa, reembolsos,
    stock, valores,
)

#: Pela ordem em que correm: o `levantamento` deixa o ponto de que as compras precisam.
GUIOES = {
    "levantamento": levantamento, "entregas": entregas, "stock": stock, "definicoes": definicoes,
    "carrinho": carrinho, "cancelar": cancelar, "consulta": consulta, "pagamento": pagamento,
    "pontos_na_conversa": pontos_na_conversa, "reembolsos": reembolsos,
    "carrinho_guardado": carrinho_guardado,
}
#: O sossego antes da limpeza: em `staging` cobre um consumidor atrasado; aqui a base deita-se fora.
SOSSEGO_AQUI = 2
TEMPO_DE_UM_GUIAO = 300

_PILHA: PilhaDaLoja | None = None


def setUpModule() -> None:  # noqa: N802
    global _PILHA
    _PILHA = PilhaDaLoja()


def tearDownModule() -> None:  # noqa: N802
    if _PILHA is not None:
        _PILHA.parar()


def trocar(texto: str, padrao: str, novo: str) -> str:
    """Uma adaptacao ao ensaio. Estao todas no `guiao_de`; o resto do guiao corre como em `staging`."""
    texto, trocas = re.subn(padrao, novo, texto, flags=re.M)
    if trocas != 1:
        raise AssertionError(f"um guiao de `staging` mudou: reveja {padrao}")
    return texto


def guiao_de(nome: str) -> str:
    kubectl = [sys.executable, str(RAIZ / "db" / "tests_jornadas" / "kubectl_falso.py")]
    base = {nome: os.environ[nome] for nome in ("POSTGRES_USER", "KAMBA_DB_NAME")}
    texto = GUIOES[nome].guiao("staging", kubectl, {**valores.Configuracao(RAIZ).valores, **base})
    texto = trocar(texto, r"^SOSSEGO = \d+$", f"SOSSEGO = {SOSSEGO_AQUI}")
    if nome == "carrinho_guardado":
        # A espera junto as 08:00 e as 20:00 cobre as voltas de cinco minutos de `staging`; aqui sao de segundos.
        for hora in ("07", "19"):
            texto = trocar(texto, f"'{hora}:40'", f"'{hora}:58'")
    return texto


class Medicoes(unittest.TestCase):
    def correr(self, nome: str) -> None:
        feito = subprocess.run(
            [sys.executable, "-"], input=guiao_de(nome), capture_output=True, text=True,
            timeout=TEMPO_DE_UM_GUIAO, env={**os.environ, "KAMBA_PILHA_DA_LOJA": _PILHA.estado()},
        )
        if feito.returncode != 0:
            self.fail(f"{nome} saiu com {feito.returncode}\n{feito.stdout[-3000:]}\n{feito.stderr[-2000:]}"
                      f"{_PILHA.diagnostico() if os.environ.get('DIAG') else ''}")


def _ensaio(nome: str):
    def correr(self) -> None:
        self.correr(nome)

    correr.__doc__ = f"`k3s_staging {nome.replace('_', '-')}` contra a pilha."
    return correr


for _i, _nome in enumerate(GUIOES, 1):
    setattr(Medicoes, f"test_{_i:02d}_{_nome}", _ensaio(_nome))
