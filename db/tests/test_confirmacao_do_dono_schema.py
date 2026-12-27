"""A revisao da confirmacao do dono contra a base (KAM-432).

O que so uma base prova: a que encomendas o prazo e a aceitacao dizem respeito, quem escreve cada
coluna, e a descida que recusa. O percurso com o COM esta em `db/tests_entrada/test_aprovacao.py`.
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
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)
from tests.test_cancelamento_schema import encomenda

#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_confirmacao_do_dono.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
MUDAR = "UPDATE platform.orders_mirror SET {} WHERE id = %s"
AUDITAR = (
    "SELECT platform.audit_append(%s, 'owner', 'dono-1', 'order.owner_decide', 'order', %s, "
    "p_after := '{\"resposta\": \"aceite\"}'::jsonb)"
)


class TestColunas(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.minha = encomenda(self.admin, self.tenant)

    def test_so_tem_prazo_a_que_espera_pela_loja(self) -> None:
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, MUDAR.format("confirmacao_dono_ate = now()"), (self.minha,))
        for estado in ("pendente", "confirmada", "recusada", "expirada"):
            with self.subTest(estado=estado):
                self.admin.execute(
                    MUDAR.format(f"confirmacao_dono = '{estado}', confirmacao_dono_ate = now()"), (self.minha,))

    def test_so_tem_o_instante_a_que_a_loja_aceitou(self) -> None:
        for estado in ("nao_aplicavel", "pendente", "recusada", "expirada"):
            with self.subTest(estado=estado):
                self.assertErroSql(
                    VIOLACAO_DE_CHECK, self.admin,
                    MUDAR.format(f"confirmacao_dono = '{estado}', confirmacao_dono_at = now()"), (self.minha,))
        self.admin.execute(
            MUDAR.format("confirmacao_dono = 'confirmada', confirmacao_dono_at = now()"), (self.minha,))

    def test_o_com_marca_a_aceitacao_e_nao_adia_o_prazo(self) -> None:
        self.admin.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.admin, self.tenant)
        self.admin.execute(
            MUDAR.format("confirmacao_dono = 'confirmada', confirmacao_dono_at = now()"), (self.minha,))
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.admin, MUDAR.format("confirmacao_dono_ate = now()"), (self.minha,))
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
            "SELECT (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'platform' "
            "          AND table_name = 'orders_mirror' AND column_name LIKE 'confirmacao\\_dono\\_a%%'), "
            "  (SELECT pg_get_constraintdef(oid) LIKE '%%order.owner_decide%%' FROM pg_constraint "
            "    WHERE conname = 'audit_log_action')")
        lido = tuple(self.c.fetchone())
        self.conexao.commit()
        return lido

    def test_desce_e_volta(self) -> None:
        self.assertEqual(self.estado(), (2, True))
        alembic_ok("downgrade", ANTES)
        try:
            self.assertEqual(self.estado(), (0, False))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(), (2, True))

    def test_recusa_se_ha_uma_encomenda_com_o_prazo_da_loja(self) -> None:
        tenant = factories.tenant(self.c)
        ident = encomenda(self.c, tenant)
        try:
            self.c.execute(
                MUDAR.format("confirmacao_dono = 'pendente', confirmacao_dono_ate = now()"), (ident,))
            self.conexao.commit()
            corrida = alembic("downgrade", ANTES)
            self.assertNotEqual(corrida.returncode, 0)
            self.assertIn("ha 1 encomenda(s) com o prazo", corrida.stdout + corrida.stderr)
            self.assertEqual(self.estado(), (2, True))
        finally:
            # Uma encomenda, ou um contacto, deixados aqui paravam as descidas dos outros ensaios da suite.
            self.c.execute("DELETE FROM platform.orders_mirror WHERE id = %s", (ident,))
            self.c.execute("DELETE FROM platform.contacts WHERE tenant_id = %s", (tenant,))
            self.conexao.commit()


if __name__ == "__main__":
    unittest.main()
