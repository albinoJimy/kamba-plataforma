"""A revisao que conta desde a decisao desce e volta (KAM-542).

Troca um trecho do texto que o PostgreSQL da da vista. Que a hora conta bem mede-se em
`packages/core-ts/tests_bd/recurso.bd.test.ts`.
"""

from __future__ import annotations

import re
from pathlib import Path

import ligacao
from tests.base import ComBase, alembic_ok, em_head

VERSOES = Path(__file__).resolve().parents[1] / "migrations" / "versions"
REVISAO = next(VERSOES.glob("*_limitacao_por_aplicar.py"))


class TestLimitacaoPorAplicar(ComBase):
    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _vista(self) -> str:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute("SELECT pg_get_viewdef('platform.v_limitacoes_por_decidir'::regclass)")
            return c.fetchone()[0]
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        # O numero da anterior le-se da revisao: muda na integracao.
        anterior = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)[1]
        nova = self._vista()
        self.assertIn("review_decision_log", nova)
        alembic_ok("downgrade", anterior)
        try:
            antiga = self._vista()
        finally:
            alembic_ok("upgrade", "head")
        self.assertIn("r.efeito_pendente_at < (now()", antiga)
        self.assertNotIn("review_decision_log", antiga)
        self.assertEqual(self._vista(), nova)
