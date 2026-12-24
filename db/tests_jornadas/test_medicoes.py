"""As medicoes de `staging` que nao precisam de `staging`, em cada PR (KAM-473; gate G1, so aviso).

Cada ensaio corre o guiao inteiro de um comando de `tools/k3s_staging`, sem uma linha mudada, com o
`kubectl_falso.py` no lugar do `kubectl`. Um guiao novo entra aqui com uma linha em `GUIOES`, ou em `SO_EM_STAGING`
com a razao; sem nenhuma das duas, o primeiro ensaio falha.

**O que isto nao prova**, e continua a medir-se em `staging`: a entrega da Meta, o modelo real, o Chatwoot
real, uma instalacao, e as flags que estao mesmo nos Pods.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
import re
import subprocess
import sys
import unittest

from tests_jornadas.pilha import RAIZ
from tests_jornadas.pilha_da_loja import PilhaDaLoja

import k3s_staging  # noqa: I001  (o `pilha_da_loja` poe `tools/` no caminho)
from k3s_staging import valores

#: Pela ordem em que correm: o `levantamento` deixa o ponto de que as compras precisam.
GUIOES = (
    "levantamento", "entregas", "stock", "definicoes", "carrinho", "cancelar", "consulta", "pagamento",
    "pontos_na_conversa", "reembolsos", "carrinho_guardado",
)
#: Os guioes que so `staging` responde, e porque.
SO_EM_STAGING = {
    "escolhas": "para o `litellm` e le o registo dos Pods",
    "instalacao": "compra enquanto os Pods se trocam",
    "passagem_falhada": "para o Chatwoot",
    "lembretes": "troca o Pod do `com`",
}
#: O sossego antes da limpeza: em `staging` cobre um consumidor atrasado; aqui a base deita-se fora.
SOSSEGO_AQUI = 2
TEMPO_DE_UM_GUIAO = 300

FALSO = RAIZ / "db" / "tests_jornadas" / "kubectl_falso.py"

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
    kubectl = [sys.executable, str(FALSO)]
    base = {nome: os.environ[nome] for nome in ("POSTGRES_USER", "KAMBA_DB_NAME")}
    texto = importlib.import_module(f"k3s_staging.{nome}").guiao("staging", kubectl, {**valores.Configuracao(RAIZ).valores, **base})
    texto = trocar(texto, r"^SOSSEGO = \d+$", f"SOSSEGO = {SOSSEGO_AQUI}")
    if nome == "carrinho_guardado":
        # A espera junto as 08:00 e as 20:00 cobre as voltas de cinco minutos de `staging`; aqui sao de segundos.
        for hora in ("07", "19"):
            texto = trocar(texto, f"'{hora}:40'", f"'{hora}:58'")
    return texto


class Medicoes(unittest.TestCase):
    def test_00_cada_guiao_corre_aqui_ou_diz_porque_nao(self) -> None:
        modulos = {
            m.name: importlib.import_module(f"k3s_staging.{m.name}")
            for m in pkgutil.iter_modules(k3s_staging.__path__) if m.name != "__main__"
        }
        medicoes = {nome for nome, m in modulos.items() if hasattr(m, "MEDICAO") and hasattr(m, "guiao")}
        self.assertEqual(medicoes, {*GUIOES, *SO_EM_STAGING})

    def test_00_um_pedido_desconhecido_ao_kubectl_falha(self) -> None:
        feito = subprocess.run(
            [sys.executable, str(FALSO), "-n", "kamba-staging", "scale", "deployment/agr"],
            capture_output=True, text=True, env={**os.environ, "KAMBA_PILHA_DA_LOJA": _PILHA.estado()},
        )
        self.assertEqual(feito.returncode, 64)
        self.assertIn("scale", feito.stderr)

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
