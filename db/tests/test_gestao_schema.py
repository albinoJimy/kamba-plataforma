"""A revisao do painel de gestao contra a base (KAM-411).

O que so uma base prova: a forma de uma correccao, uma proposta de cada vez, o isolamento entre lojas,
a cobranca prolongada que o servico de pagamentos nao expira, e a descida que recusa. O percurso com
os processos esta em `db/tests_entrada/test_gestao_das_vendas.py`.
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
from tests.test_cancelamento_schema import encomenda

CORRECCOES = "platform.order_corrections"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_painel_de_gestao.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
PROPOR = (
    f"INSERT INTO {CORRECCOES} (tenant_id, order_id, tipo, motivo, estado, linhas, entrega_modo, entrega_minor, "
    "  total_minor, currency, actor_kind, actor_id) VALUES (%s, %s, 'versao_nova', 'outro', 'proposta', "
    "  '[{\"sku\": \"a\"}]'::jsonb, 'levantamento', 0, 100, 'AOA', 'dono', 'dono-1')"
)
DEVOLVER = (
    f"INSERT INTO {CORRECCOES} (tenant_id, order_id, tipo, motivo, estado, valor_minor, currency, pedido_evento_id, "
    "  actor_kind, actor_id) VALUES (%s, %s, 'reembolso_parcial', 'outro', 'pedida', 10, 'AOA', gen_random_uuid(), "
    "  'dono', 'dono-1')"
)


class TestCorreccoes(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant, self.outra = factories.tenant(self.admin), factories.tenant(self.admin)
        self.minha = encomenda(self.admin, self.tenant)

    def test_uma_proposta_de_cada_vez_e_outra_depois_de_resolvida(self) -> None:
        self.admin.execute(PROPOR, (self.tenant, self.minha))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, PROPOR, (self.tenant, self.minha))
        # Um reembolso parcial nao e uma proposta, e pode haver varios.
        for _ in range(2):
            self.admin.execute(DEVOLVER, (self.tenant, self.minha))
        self.admin.execute(f"UPDATE {CORRECCOES} SET estado = 'recusada', resolvida_at = now() WHERE estado = 'proposta'")
        self.admin.execute(PROPOR, (self.tenant, self.minha))

    def test_cada_tipo_diz_se_por_inteiro(self) -> None:
        self.admin.execute(PROPOR, (self.tenant, self.minha))
        self.admin.execute(DEVOLVER, (self.tenant, self.minha))
        for tipo, sql in (
            ("versao_nova", "linhas = NULL"),
            ("versao_nova", "linhas = '[]'::jsonb"),
            ("versao_nova", "total_minor = NULL"),
            ("versao_nova", "valor_minor = 1"),
            ("versao_nova", "estado = 'pedida'"),
            ("versao_nova", "estado = 'recusada'"),
            ("versao_nova", "resolvida_at = now()"),
            ("versao_nova", "estado = 'aceite', resolvida_at = now()"),
            ("versao_nova", f"nova_order_id = '{self.minha}'"),
            ("versao_nova", "motivo = 'porque sim'"),
            ("reembolso_parcial", "valor_minor = 0"),
            ("reembolso_parcial", "valor_minor = NULL"),
            ("reembolso_parcial", "pedido_evento_id = NULL"),
            ("reembolso_parcial", "estado = 'aceite', resolvida_at = now()"),
            ("reembolso_parcial", "total_minor = 1"),
        ):
            with self.subTest(tipo=tipo, sql=sql):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {CORRECCOES} SET {sql} WHERE tipo = %s", (tipo,))

    def test_a_loja_do_lado_nao_le_nem_escreve(self) -> None:
        dela = encomenda(self.admin, self.outra)
        self.admin.execute(PROPOR, (self.tenant, self.minha))
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        for contexto, n in ((self.tenant, 1), (self.outra, 0), (None, 0)):
            with self.subTest(contexto=contexto):
                factories.contexto(self.admin, contexto)
                self.admin.execute(f"SELECT count(*) FROM {CORRECCOES}")
                self.assertEqual(self.admin.fetchone()[0], n)
        factories.contexto(self.admin, self.tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, PROPOR, (self.outra, dela))
        # A encomenda de outra loja nao se corrige em nome desta, nem e a que nasce de uma correccao.
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, PROPOR, (self.tenant, dela))
        self.assertErroSql(
            VIOLACAO_DE_FK, self.admin,
            f"UPDATE {CORRECCOES} SET estado = 'aceite', resolvida_at = now(), nova_order_id = %s", (dela,))
        for sql in (f"UPDATE {CORRECCOES} SET total_minor = 1", f"UPDATE {CORRECCOES} SET linhas = linhas", f"DELETE FROM {CORRECCOES}"):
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
            "  (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'platform' "
            "      AND table_name = 'orders_mirror' AND column_name = 'prolongada_ate'), "
            "  pg_get_functiondef('platform.cobranca_manual_em_conversa(uuid)'::regprocedure) LIKE '%%prolongada_ate%%', "
            "  pg_get_functiondef('platform.abrir_caso_de_reembolso(uuid, uuid, text, bigint, text, uuid)'::regprocedure) "
            "    LIKE '%%correccao_da_loja%%', "
            "  (SELECT versao_max FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = 'order.exception')",
            (CORRECCOES,))
        lido = tuple(self.c.fetchone())
        self.conexao.commit()
        return lido

    def test_desce_e_volta(self) -> None:
        self.assertEqual(self.estado(), (True, 1, True, True, 5))
        alembic_ok("downgrade", ANTES)
        try:
            self.assertEqual(self.estado(), (False, 0, False, False, 4))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(), (True, 1, True, True, 5))

    def test_recusa_se_ha_o_que_so_ela_explica(self) -> None:
        tenant = factories.tenant(self.c)
        ident = encomenda(self.c, tenant)
        try:
            for sql, valores, frase in (
                (PROPOR, (tenant, ident), "ha 1 correccao(oes) de encomendas, 0"),
                ("UPDATE platform.orders_mirror SET prolongada_ate = now() WHERE id = %s", (ident,), "0 correccao(oes) de encomendas, 1"),
            ):
                with self.subTest(frase=frase):
                    self.c.execute(sql, valores)
                    self.conexao.commit()
                    corrida = alembic("downgrade", ANTES)
                    self.assertNotEqual(corrida.returncode, 0)
                    self.assertIn(frase, corrida.stdout + corrida.stderr)
                    self.assertEqual(self.estado(), (True, 1, True, True, 5))
                    self.c.execute(f"DELETE FROM {CORRECCOES} WHERE order_id = %s", (ident,))
                    self.conexao.commit()
        finally:
            # Uma encomenda, ou um contacto, deixados aqui paravam as descidas dos outros ensaios da suite.
            self.c.execute(f"DELETE FROM {CORRECCOES} WHERE order_id = %s", (ident,))
            self.c.execute("DELETE FROM platform.orders_mirror WHERE id = %s", (ident,))
            self.c.execute("DELETE FROM platform.contacts WHERE tenant_id = %s", (tenant,))
            self.conexao.commit()


if __name__ == "__main__":
    unittest.main()
