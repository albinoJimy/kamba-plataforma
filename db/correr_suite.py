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

import sys
import unittest
from pathlib import Path

DB = Path(__file__).resolve().parent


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
    resultado = unittest.TextTestRunner(verbosity=2).run(suite)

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
    return 0 if resultado.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
