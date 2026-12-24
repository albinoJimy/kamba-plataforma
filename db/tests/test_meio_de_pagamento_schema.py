"""A revisao do meio de pagamento contra a base (KAM-400).

O que so uma base prova: os quatro meios e mais nenhum, o numerario na entrega so numa
encomenda para entregar, quem muda e quem le a coluna, e o `downgrade` que recusa com
encomendas com meio e, sem elas, desce e volta.
"""

from __future__ import annotations

import unittest
import uuid

from tests import base, factories
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, ComBase, alembic, alembic_ok
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_meio_de_pagamento.py"))
ENCOMENDAR = (
    "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, entrega_modo, "
    " meio_pagamento) VALUES (%s, %s, %s, 500000, '[]'::jsonb, %s, %s) RETURNING id::text"
)


def _anterior() -> str:
    [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
    return linha.split('"')[1]


class TestMeioDePagamento(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)

    def _valores(self, modo: str, meio: str | None) -> tuple:
        return (self.tenant, self.contacto, uuid.uuid4().hex, modo, meio)

    def _como(self, papel: str, tenant: str, sql: str) -> list:
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.admin, tenant)
        self.admin.execute(sql)
        linhas = [x[0] for x in self.admin.fetchall()]
        self.admin.execute("RESET ROLE")
        self.admin.execute("RELEASE SAVEPOINT papel")
        return linhas

    def test_os_quatro_meios_e_o_da_entrega_so_para_entregar(self) -> None:
        for modo, meio in (("levantamento", None), ("levantamento", "transferencia"), ("levantamento", "multicaixa_express"),
                           ("levantamento", "numerario_loja"), ("entrega", "numerario_entrega"), ("entrega", "numerario_loja")):
            with self.subTest(aceite=(modo, meio)):
                self.admin.execute(ENCOMENDAR, self._valores(modo, meio))
        for modo, meio in (("levantamento", "numerario_entrega"), ("entrega", "cheque"), ("entrega", "")):
            with self.subTest(recusado=(modo, meio)):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENCOMENDAR, self._valores(modo, meio))

    def test_a_aplicacao_muda_o_meio_da_loja_dela_e_o_pay_so_o_le(self) -> None:
        self.admin.execute(ENCOMENDAR, self._valores("levantamento", "transferencia"))
        mudar = "UPDATE platform.orders_mirror SET meio_pagamento = 'multicaixa_express' RETURNING meio_pagamento"
        outra = factories.tenant(self.admin)
        self.assertEqual(self._como("kamba_app", outra, mudar), [])
        self.assertEqual(self._como("kamba_app", self.tenant, mudar), ["multicaixa_express"])
        ler = "SELECT meio_pagamento FROM platform.orders_mirror"
        self.assertEqual(self._como("kamba_pay_encomendas", self.tenant, ler), ["multicaixa_express"])
        self.admin.execute("SET LOCAL ROLE kamba_pay_encomendas")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, mudar)
        self.admin.execute("RESET ROLE")


class TestDowngradeDoMeio(_ComLinhasGravadas):
    TABELAS = ("orders_mirror", "contacts")

    def test_com_encomendas_recusa_e_sem_elas_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        contacto = factories.contacto(c, self.tenant)
        c.execute(ENCOMENDAR, (self.tenant, contacto, uuid.uuid4().hex, "levantamento", "transferencia"))
        conexao.commit()
        resultado = alembic("downgrade", _anterior())
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        c.execute("DELETE FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        alembic_ok("downgrade", _anterior())
        try:
            c.execute("SELECT count(*) FROM information_schema.columns "
                      "WHERE table_name = 'orders_mirror' AND column_name = 'meio_pagamento'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
