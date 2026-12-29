"""Corre a suite do gate 8 e falha se algum teste for saltado.

    python correr_suite.py <tests|tests_identidade|tests_isolamento|tests_eventos
                            |tests_eventos_consumo|tests_eventos_carga
                            |tests_auditoria_carga|tests_ten
                            |tests_entrada
                            |tests_entrada_carga
                            |tests_chr>

O `python -m unittest` sai com 0 quando todos os testes sao **saltados**. E o
trinco da suite (`tests/base.py`) levanta `SkipTest` quando a base nao se chama
`*_gate8` — o comportamento certo para quem corre os testes a mao contra a base
errada, e o comportamento errado para um gate: uma variavel de ambiente mal
posta fazia o gate 8 passar verde sem ter aplicado uma unica migracao.

Num gate, saltar e falhar. Este corredor aplica isso: sai com 1 se houver
falhas, erros, **qualquer** teste saltado, ou zero testes descobertos.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

DB = Path(__file__).resolve().parent


class DetalheNaHora(unittest.TextTestResult):
    """Escreve cada falha quando ela acontece, alem da lista do fim.

    A lista do fim perde-se quando o `gate_bd` corta a suite por tempo: ficava um `FAIL` sem o porque.
    O prefixo nao e `FAIL:`, que o `mutacoes.py` conta.
    """

    def _na_hora(self, lista: list) -> None:
        teste, detalhe = lista[-1]
        self.stream.writeln(f"\n--- detalhe de {self.getDescription(teste)}\n{detalhe}")
        self.stream.flush()

    def addFailure(self, test, err) -> None:  # noqa: N802
        super().addFailure(test, err)
        self._na_hora(self.failures)

    def addError(self, test, err) -> None:  # noqa: N802
        super().addError(test, err)
        self._na_hora(self.errors)

    def addSubTest(self, test, subtest, err) -> None:  # noqa: N802
        antes = len(self.failures), len(self.errors)
        super().addSubTest(test, subtest, err)
        for lista, quantas in zip((self.failures, self.errors), antes):
            if len(lista) > quantas:
                self._na_hora(lista)


#: O que sai quando so correu o modulo pedido, e verde: nunca 0, para um gate nao passar com um pedaco.
SO_UM_MODULO = 3


def _com_o_modulo_a_frente(suite: unittest.TestSuite, modulo: str) -> list | None:
    """Os modulos da suite, com `modulo` em primeiro. `None` se ela nao o tem."""
    partes = list(suite)
    do_modulo = [p for p in partes if f"{modulo}." in _primeiro_id(p)]
    if not do_modulo:
        return None
    return do_modulo + [p for p in partes if p not in do_modulo]


def _primeiro_id(parte) -> str:
    while isinstance(parte, unittest.TestSuite):
        dentro = list(parte)
        if not dentro:
            return ""
        # Uma classe sem ensaios da uma suite vazia: procura-se na seguinte.
        parte = next((d for d in dentro if _primeiro_id(d)), None)
    return parte.id() if parte is not None else ""


def main() -> int:
    sys.path.insert(0, str(DB))
    directorio = sys.argv[1] if len(sys.argv) > 1 else "tests"
    if directorio not in (
        "tests",
        "tests_identidade",
        "tests_isolamento",
        "tests_eventos",
        "tests_eventos_consumo",
        "tests_eventos_carga",
        "tests_auditoria_carga",
        "tests_ten",
        "tests_entrada",
        "tests_entrada_carga",
        "tests_chr",
        # KAM-015: a saida de canal.
        "tests_outbound",
        # KAM-019: a passagem a humano.
        "tests_handoff",
        # KAM-020: a midia recebida.
        "tests_media",
        # KAM-018: os modos da conversa e o silenciamento do bot.
        "tests_modos",
        # KAM-115: o aviso ao dono por canal alternativo.
        "tests_avisos",
        # KAM-025: a tranca por conversa, quem tem a palavra, e a repeticao.
        "tests_agr",
        # KAM-047: a agenda da vertical Servicos, com as mil tentativas
        # paralelas do criterio 1.
        "tests_servicos",
        # KAM-043: o preco opaco, o stock nao-garantido e os dois CHECK que
        # so o motor recusa.
        "tests_produtos",
        # KAM-053: o ledger append-only, a porta unica de escrita e a cadeia de
        # hashes.
        "tests_pagamentos",
        # KAM-044: as encomendas — o grafo, o CAS por versao, o registo
        # append-only e a autenticidade de `paga`.
        "tests_encomendas",
        # KAM-198: o processo de lote do onboarding — o ciclo da fila, o
        # screening como `kamba_app` e a quota entre processos.
        "tests_lote",
        # KAM-335: o gate 5 — cada servico como processo, contra a base e a
        # fila reais.
        "tests_integracao",
        # KAM-346: as jornadas do cliente pela pilha inteira (gate G1).
        "tests_jornadas",
    ):
        print(f"suite desconhecida: {directorio!r}", file=sys.stderr)
        return 2
    suite = unittest.defaultTestLoader.discover(
        start_dir=str(DB / directorio), top_level_dir=str(DB)
    )
    # So a prova por mutacao os poe: o modulo que costuma apanhar a mutacao corre antes dos outros, e a linha
    # de base dele corre-o sozinho, para um modulo que cai sem mutacao nao contar como «apanhada».
    a_frente = os.environ.get("KAMBA_MODULO_A_FRENTE", "")
    so_ele = os.environ.get("KAMBA_SO_O_DA_FRENTE") == "1"
    if a_frente:
        partes = _com_o_modulo_a_frente(suite, a_frente)
        if partes is None:
            print(f"a suite {directorio!r} nao tem o modulo {a_frente!r}", file=sys.stderr)
            return 2
        suite = unittest.TestSuite(partes[:1] if so_ele else partes)
    # So no G1: a saida das outras suites e lida pela prova por mutacao, que corta nas primeiras linhas.
    classe = DetalheNaHora if directorio == "tests_jornadas" else None
    # So na prova por mutacao: a um gate interessam todas as falhas, a ela a primeira.
    primeira = os.environ.get("KAMBA_PARAR_NA_PRIMEIRA") == "1"
    resultado = unittest.TextTestRunner(verbosity=2, resultclass=classe, failfast=primeira).run(suite)

    if resultado.testsRun == 0:
        print("gate de BD: nenhum teste foi descoberto.", file=sys.stderr)
        return 1
    if resultado.skipped:
        print(
            f"gate de BD: {len(resultado.skipped)} teste(s) saltado(s). Num gate, "
            "saltar e falhar:",
            file=sys.stderr,
        )
        for teste, razao in resultado.skipped[:5]:
            print(f"  - {teste}: {razao}", file=sys.stderr)
        return 1
    if not resultado.wasSuccessful():
        return 1
    return SO_UM_MODULO if a_frente and so_ele else 0


if __name__ == "__main__":
    sys.exit(main())
