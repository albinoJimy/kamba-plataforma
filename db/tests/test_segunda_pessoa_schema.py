"""A revisao da segunda pessoa da loja contra a base (KAM-433): os `CHECK`, o indice e a descida.

O percurso mede-se em `db/tests_agr/test_registo_da_segunda.py` e em
`packages/core-ts/tests_bd/segunda_pessoa.bd.test.ts`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import ligacao
from tests import factories
from tests.base import (
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic_ok,
)

TABELA = "platform.payment_confirmer_requests"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_segunda_pessoa_da_loja.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
INSERIR = f"INSERT INTO {TABELA} (tenant_id, codigo_resumo, estado, prazo, contact_id) VALUES (%s, %s, %s, now(), %s)"
RESUMO = "0" * 64


class TestSegundaPessoa(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)

    def test_o_codigo_em_claro_e_o_pedido_sem_ninguem_recusam_se(self) -> None:
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, "7KQ4M2XD", "pedido", None))
        for estado in ("provado", "em_espera", "activo"):
            with self.subTest(estado=estado):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, RESUMO, estado, None))
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, RESUMO, "aprovado", self.contacto))

    def test_um_pedido_vivo_por_loja_e_o_contacto_e_da_mesma(self) -> None:
        for estado in ("activo", "cancelado", "expirado", "em_espera"):
            self.admin.execute(INSERIR, (self.tenant, RESUMO, estado, self.contacto))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR, (self.tenant, RESUMO, "pedido", None))
        outra = factories.tenant(self.admin)
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, INSERIR, (outra, RESUMO, "provado", self.contacto))


class TestADescida(ComBase):
    """Sem sementes: uma transaccao aberta sobre a tabela prendia o `DROP`."""

    def test_desce_e_volta(self) -> None:
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        c = conexao.cursor()
        alembic_ok("downgrade", ANTES)
        try:
            c.execute("SELECT to_regclass(%s) IS NULL", (TABELA,))
            self.assertTrue(c.fetchone()[0])
            c.execute("SELECT count(*) FROM pg_proc WHERE proname LIKE 'confirmador%%'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
