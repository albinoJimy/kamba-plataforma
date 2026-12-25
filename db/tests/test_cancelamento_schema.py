"""A revisao do cancelamento da encomenda contra a base (KAM-399).

O que so uma base prova: um pedido por decidir de cada vez, a decisao por inteiro, o isolamento
entre lojas, a aresta nova e a descida que recusa. O percurso com os processos esta em
`db/tests_entrada/test_cancelamento.py`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

PEDIDOS = "platform.order_cancel_requests"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_cancelamento_da_encomenda.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
PEDIR = f"INSERT INTO {PEDIDOS} (tenant_id, order_id) VALUES (%s, %s)"
DECIDIR = f"UPDATE {PEDIDOS} SET decisao = %s, decidido_at = now(), decidido_por = 'dono:x' WHERE order_id = %s"


def encomenda(cursor, tenant: str) -> str:
    cursor.execute(
        "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
        "  entrega_modo) VALUES (%s, %s, gen_random_uuid()::text, 100, '[{\"sku\": \"a\"}]'::jsonb, 'levantamento') "
        "RETURNING id::text", (tenant, factories.contacto(cursor, tenant)))
    return cursor.fetchone()[0]


class TestPedidos(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant, self.outra = factories.tenant(self.admin), factories.tenant(self.admin)
        self.minha = encomenda(self.admin, self.tenant)

    def test_um_por_decidir_de_cada_vez_e_outro_depois_da_recusa(self) -> None:
        self.admin.execute(PEDIR, (self.tenant, self.minha))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, PEDIR, (self.tenant, self.minha))
        self.admin.execute(DECIDIR, ("recusado", self.minha))
        self.admin.execute(PEDIR, (self.tenant, self.minha))

    def test_a_decisao_diz_se_por_inteiro(self) -> None:
        self.admin.execute(PEDIR, (self.tenant, self.minha))
        for sql in (
            "decisao = 'aceite'",
            "decisao = 'aceite', decidido_at = now()",
            "decidido_at = now(), decidido_por = 'dono:x'",
            "decisao = 'talvez', decidido_at = now(), decidido_por = 'dono:x'",
            "decisao = 'aceite', decidido_at = now(), decidido_por = ''",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {PEDIDOS} SET {sql} WHERE order_id = %s", (self.minha,))
        self.admin.execute(DECIDIR, ("aceite", self.minha))

    def test_a_loja_do_lado_nao_le_nem_escreve(self) -> None:
        dela = encomenda(self.admin, self.outra)
        self.admin.execute(PEDIR, (self.tenant, self.minha))
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        for contexto, n in ((self.tenant, 1), (self.outra, 0), (None, 0)):
            with self.subTest(contexto=contexto):
                factories.contexto(self.admin, contexto)
                self.admin.execute(f"SELECT count(*) FROM {PEDIDOS}")
                self.assertEqual(self.admin.fetchone()[0], n)
        factories.contexto(self.admin, self.tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, PEDIR, (self.outra, dela))
        # Uma encomenda de outra loja nao se cancela em nome desta.
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, PEDIR, (self.tenant, dela))
        for sql in (f"UPDATE {PEDIDOS} SET order_id = order_id", f"UPDATE {PEDIDOS} SET pedido_at = now()", f"DELETE FROM {PEDIDOS}"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self.admin.execute("RESET ROLE")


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

    def estado(self) -> tuple:
        self.c.execute(
            "SELECT to_regclass(%s) IS NOT NULL, "
            "  (SELECT count(*) FROM platform.order_state_graph WHERE de = 'aguarda_pagamento' AND para = 'cancelada'), "
            "  (SELECT versao_max FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = 'order.exception')",
            (PEDIDOS,))
        lido = tuple(self.c.fetchone())
        self.conexao.commit()
        return lido

    def test_desce_e_volta(self) -> None:
        self.assertEqual(self.estado(), (True, 1, 4))
        alembic_ok("downgrade", ANTES)
        try:
            self.assertEqual(self.estado(), (False, 0, 3))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(), (True, 1, 4))

    def test_recusa_se_ha_pedidos(self) -> None:
        tenant = factories.tenant(self.c)
        ident = encomenda(self.c, tenant)
        self.c.execute(PEDIR, (tenant, ident))
        self.conexao.commit()
        try:
            corrida = alembic("downgrade", ANTES)
            self.assertNotEqual(corrida.returncode, 0)
            self.assertIn("ha 1 pedido(s) de cancelamento", corrida.stdout + corrida.stderr)
            self.assertEqual(self.estado(), (True, 1, 4))
        finally:
            # Uma encomenda, ou um contacto, deixados aqui paravam as descidas dos outros ensaios da suite.
            self.c.execute(f"DELETE FROM {PEDIDOS} WHERE order_id = %s", (ident,))
            self.c.execute("DELETE FROM platform.orders_mirror WHERE id = %s", (ident,))
            self.c.execute("DELETE FROM platform.contacts WHERE tenant_id = %s", (tenant,))
            self.conexao.commit()


if __name__ == "__main__":
    unittest.main()
