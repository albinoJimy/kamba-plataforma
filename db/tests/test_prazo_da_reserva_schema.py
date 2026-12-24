"""A revisao do prazo da reserva contra a base (KAM-398).

O que so uma base prova: os limites da decisao 9(a), quem grava e quem le a coluna, e o
`downgrade` que recusa com encomendas com prazo proprio e, sem elas, desce e volta.
"""

from __future__ import annotations

import unittest
import uuid

from tests import base, factories
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, ComBase, alembic, alembic_ok
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_prazo_da_reserva.py"))
ENCOMENDAR = (
    "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
    " prazo_reserva_min) VALUES (%s, %s, %s, 500000, '[]'::jsonb, %s) RETURNING id::text"
)


def _anterior() -> str:
    [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
    return linha.split('"')[1]


class TestPrazoDaReserva(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)

    def _valores(self, prazo: int | None) -> tuple:
        return (self.tenant, self.contacto, uuid.uuid4().hex, prazo)

    def test_de_trinta_minutos_a_setenta_e_duas_horas_ou_nulo(self) -> None:
        for prazo in (None, 30, 1440, 4320):
            with self.subTest(aceite=prazo):
                self.admin.execute(ENCOMENDAR, self._valores(prazo))
        for prazo in (0, 29, 4321, -30):
            with self.subTest(recusado=prazo):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENCOMENDAR, self._valores(prazo))

    def test_a_aplicacao_muda_o_da_loja_dela_e_o_pay_so_o_le(self) -> None:
        self.admin.execute(ENCOMENDAR, self._valores(30))
        mudar = "UPDATE platform.orders_mirror SET prazo_reserva_min = 60 RETURNING prazo_reserva_min"
        outra = factories.tenant(self.admin)
        for papel, tenant, sql, esperado in (
            ("kamba_app", outra, mudar, []),
            ("kamba_app", self.tenant, mudar, [60]),
            ("kamba_pay_encomendas", self.tenant, "SELECT prazo_reserva_min FROM platform.orders_mirror WHERE criado_at <= now()", [60]),
        ):
            with self.subTest(papel=papel, tenant=tenant):
                self.admin.execute(f"SET LOCAL ROLE {papel}")
                factories.contexto(self.admin, tenant)
                self.admin.execute(sql)
                self.assertEqual([x[0] for x in self.admin.fetchall()], esperado)
                self.admin.execute("RESET ROLE")
        self.admin.execute("SET LOCAL ROLE kamba_pay_encomendas")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, mudar)
        self.admin.execute("RESET ROLE")


class TestDowngradeDoPrazo(_ComLinhasGravadas):
    TABELAS = ("orders_mirror", "contacts")

    def test_com_prazos_recusa_e_sem_eles_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        contacto = factories.contacto(c, self.tenant)
        c.execute(ENCOMENDAR, (self.tenant, contacto, uuid.uuid4().hex, 30))
        conexao.commit()
        resultado = alembic("downgrade", _anterior())
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        # Uma encomenda com as 24 h de sempre nao impede a descida.
        c.execute("UPDATE platform.orders_mirror SET prazo_reserva_min = NULL WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        alembic_ok("downgrade", _anterior())
        try:
            c.execute("SELECT count(*) FROM information_schema.columns "
                      "WHERE table_name = 'orders_mirror' AND column_name = 'prazo_reserva_min'")
            self.assertEqual(c.fetchone()[0], 0)
            c.execute("SELECT has_column_privilege('kamba_pay_encomendas', 'platform.orders_mirror', 'criado_at', 'SELECT')")
            self.assertFalse(c.fetchone()[0])
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
