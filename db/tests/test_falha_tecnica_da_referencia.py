"""A subscricao do AGR aceita o `payment.reference_failed` v3 (KAM-343), contra o PostgreSQL.

A revisao muda o `versao_max` de uma linha, e so dessa: sobe para 3, desce para o 1
da `0103` e volta a subir, sem tocar nas outras subscricoes do `agr_vendedor`. Que a
constante `LINHAS` diz o mesmo que o `registry/vendedor.yaml` prova-o o
`services/agr/tests/test_subscricoes_0052.py`.

O numero e o `down_revision` leem-se do ficheiro: sao provisorios.
"""

from __future__ import annotations

import ast
import unittest

from tests import base
from tests.base import alembic_ok, exigir_base_descartavel

SUFIXO = "_falha_tecnica_da_referencia.py"


def _revisao() -> dict[str, object]:
    [ficheiro] = sorted((base.DB / "migrations" / "versions").glob(f"*{SUFIXO}"))
    valores: dict[str, object] = {}
    for no in ast.parse(ficheiro.read_text(encoding="utf-8")).body:
        if isinstance(no, ast.Assign) and len(no.targets) == 1:
            nome = getattr(no.targets[0], "id", None)
            if nome in ("revision", "down_revision", "LINHAS", "ANTES"):
                valores[nome] = ast.literal_eval(no.value)
    return valores


_VALORES = _revisao()
REVISAO = str(_VALORES["revision"])
ANTERIOR = str(_VALORES["down_revision"])
LINHAS = [tuple(linha) for linha in _VALORES["LINHAS"]]  # type: ignore[union-attr]
ANTES = str(_VALORES["ANTES"])


def _consultar(sql: str) -> list[tuple]:
    conexao = base.ligacao.ligar("admin")
    try:
        cursor = conexao.cursor()
        cursor.execute(sql)
        linhas = [tuple(linha) for linha in cursor.fetchall()]
        conexao.commit()
        return linhas
    finally:
        conexao.close()


def _subscricoes() -> set[tuple]:
    return set(
        _consultar(
            "SELECT consumer, tipo, versao_max::text, finalidade, "
            "       CASE WHEN exige_ordem THEN 'true' ELSE 'false' END, activo "
            "  FROM platform.evt_subscricoes"
        )
    )


class TestVersaoDaRecusa(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        base.bootstrap.aplicar()
        alembic_ok("upgrade", "head")

    def tearDown(self) -> None:
        alembic_ok("upgrade", "head")

    def test_sobe_para_3_desce_para_1_e_volta_so_nesta_linha(self) -> None:
        # Desce ate ela: as revisoes de cima tambem trazem subscricoes (KAM-406, KAM-403).
        alembic_ok("downgrade", REVISAO)
        depois = _subscricoes()
        self.assertTrue({(*linha, True) for linha in LINHAS} <= depois)
        alembic_ok("downgrade", ANTERIOR)
        antes = _subscricoes()
        self.assertTrue({(*linha[:2], ANTES, *linha[3:], True) for linha in LINHAS} <= antes)
        # So a nossa linha muda: o resto da tabela e o mesmo nos dois lados.
        nossas = {(linha[0], linha[1]) for linha in LINHAS}
        self.assertEqual(
            {x for x in antes if (x[0], x[1]) not in nossas},
            {x for x in depois if (x[0], x[1]) not in nossas},
        )
        alembic_ok("upgrade", REVISAO)
        self.assertEqual(_subscricoes(), depois)
