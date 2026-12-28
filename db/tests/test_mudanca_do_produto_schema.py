"""A accao `product.update` do registo de auditoria: a descida e a guarda dela (KAM-454).

A escrita da linha mede-se pelo COM de producao, em `tests_entrada/test_importacao.py`.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
from tests.base import alembic, alembic_ok, em_head, exigir_base_descartavel
from tests.test_contacto_da_encomenda import _limpar

#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_registo_da_mudanca_do_produto.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)


class TestDowngrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    def setUp(self) -> None:
        self.conexao = ligacao.ligar("admin")
        self.addCleanup(self.conexao.close)
        self.c = self.conexao.cursor()

    def aceita(self) -> bool:
        self.c.execute(
            "SELECT pg_get_constraintdef(oid) LIKE '%product.update%' FROM pg_constraint WHERE conname = 'audit_log_action'"
        )
        (sim,) = self.c.fetchone()
        self.conexao.commit()
        return bool(sim)

    def test_desce_e_volta(self) -> None:
        self.assertTrue(self.aceita())
        alembic_ok("downgrade", ANTES)
        try:
            self.assertFalse(self.aceita())
        finally:
            alembic_ok("upgrade", "head")
        self.assertTrue(self.aceita())

    def test_recusa_se_ha_linhas_dela(self) -> None:
        tenant = str(uuid.uuid4())
        self.c.execute("SELECT set_config('app.tenant_id', %s, false)", (tenant,))
        try:
            self.c.execute(
                "SELECT platform.audit_append(%s::uuid, 'owner', 'dono-1', 'product.update', 'offer_terms', 'ARR-5', "
                "NULL, sha256(convert_to('nome=Arroz', 'UTF8')))",
                (tenant,),
            )
            self.conexao.commit()
            corrida = alembic("downgrade", ANTES)
            self.assertNotEqual(corrida.returncode, 0)
            self.assertIn("ha 1 linha(s) de auditoria da mudanca", corrida.stdout + corrida.stderr)
            self.assertTrue(self.aceita())
        finally:
            _limpar(self.c, tenant)
            self.conexao.commit()


if __name__ == "__main__":
    unittest.main()
