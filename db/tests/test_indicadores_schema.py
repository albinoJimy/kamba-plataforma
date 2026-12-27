"""A revisao dos indicadores contra a base (KAM-412).

O que so uma base prova: o «nao se sabe» por inteiro, as contas que nao podem existir, o que cada
papel le e escreve, o isolamento das duas tabelas, e a descida. As contas estao em
`db/tests_entrada/test_indicadores.py`.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    ComBase,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

AGREGADO, PROCURA = "dat.agg_tenant_dia", "dat.procura_dia"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_indicadores_de_vendas.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
JANELA = {
    "dia": "2026-12-01", "dias": 7, "pedidos_criados": 3, "clientes_pedido": 2, "pedidos_pagos": 1, "clientes_pago": 1,
    "pedidos_cancelados": 1, "pedidos_expirados": 1, "gmv_pago_minor": 100, "pago_mediana_s": 60,
}
CARRINHOS = {
    "carrinhos": 2, "carrinhos_itens": 3, "carrinhos_encomendados": 1, "carrinhos_abandonados": 1, "clientes_carrinho": 1,
    "carrinhos_desde": "2026-11-01",
}


class TestIndicadores(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)

    def inserir(self, **muda) -> tuple[str, tuple]:
        valores = {"tenant_id": self.tenant, **JANELA, **muda}
        return (f"INSERT INTO {AGREGADO} ({', '.join(valores)}) VALUES ({', '.join(['%s'] * len(valores))})",
                tuple(valores.values()))

    def papel(self, nome: str, tenant: str | None = None) -> None:
        self.admin.execute("RESET ROLE")
        self.admin.execute(f"SET LOCAL ROLE {nome}")
        factories.contexto(self.admin, tenant)

    def test_uma_janela_diz_o_que_nao_se_sabe_por_inteiro(self) -> None:
        self.admin.execute(*self.inserir())
        self.admin.execute(*self.inserir(dias=30, **CARRINHOS))
        for muda in (
            {"dias": 2}, {"conversas": 1}, {"consultas": 1, "consultas_desde": "2026-11-01"},
            {**CARRINHOS, "carrinhos_abandonados": None}, {"pedidos_criados": -1}, {"gmv_pago_minor": -1},
            {"pedidos_criados": 2}, {"clientes_pago": 3}, {"pago_mediana_s": None}, {"pedidos_pagos": 0, "clientes_pago": 0},
            {"devolvido_minor": -1}, {"pedidos_devolvidos": -1},
        ):
            with self.subTest(muda=muda):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, *self.inserir(dia="2026-12-02", **muda))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, *self.inserir(tenant_id=str(uuid.uuid4())))

    def test_uma_palavra_so_de_algarismos_ou_com_espacos_nao_se_guarda(self) -> None:
        sql = f"INSERT INTO {PROCURA} (tenant_id, dia, tipo, chave) VALUES (%s, '2026-12-01', %s, %s)"
        for tipo, chave in (("termo", "arroz"), ("termo", "t-shirt"), ("termo", "5kg"), ("produto", "SKU 1/2")):
            self.admin.execute(sql, (self.tenant, tipo, chave))
        for tipo, chave in (("termo", "923456789"), ("termo", "ana maria"), ("termo", "Ana"), ("termo", "ab"),
                            ("termo", "a" * 25), ("termo", "a@b.ao"), ("produto", ""), ("cliente", "arroz")):
            with self.subTest(tipo=tipo, chave=chave):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, sql, (self.tenant, tipo, chave))

    def test_as_duas_tabelas_nao_dizem_de_quem_foi(self) -> None:
        self.admin.execute(
            "SELECT array_agg(column_name::text ORDER BY ordinal_position) FROM information_schema.columns "
            "WHERE table_schema = 'dat' AND table_name = 'procura_dia'")
        self.assertEqual(self.admin.fetchone()[0], ["tenant_id", "dia", "tipo", "chave", "vezes"])

    def test_a_aplicacao_le_as_da_sua_loja_e_so_conta_o_que_se_procurou(self) -> None:
        self.admin.execute(*self.inserir())
        outra = factories.tenant(self.admin)
        contar = (f"INSERT INTO {PROCURA} (tenant_id, dia, tipo, chave) VALUES (%s, '2026-12-01', 'termo', 'arroz') "
                  "ON CONFLICT (tenant_id, dia, tipo, chave) DO UPDATE SET vezes = procura_dia.vezes + 1")
        self.papel("kamba_app", self.tenant)
        for _ in range(2):
            self.admin.execute(contar, (self.tenant,))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, contar, (outra,))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, *self.inserir(dias=1))
        for sql in (
            f"UPDATE {AGREGADO} SET pedidos_pagos = 0", f"DELETE FROM {AGREGADO}", f"DELETE FROM {PROCURA}",
            f"UPDATE {PROCURA} SET chave = 'ana'",
            f"INSERT INTO {PROCURA} (tenant_id, dia, tipo, chave, vezes) VALUES ('{self.tenant}', '2026-12-01', 'termo', 'oleo', 9)",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        for quem, esperado in ((self.tenant, (1, 2)), (outra, (0, None)), (None, (0, None))):
            with self.subTest(quem=quem):
                factories.contexto(self.admin, quem)
                self.admin.execute(f"SELECT (SELECT count(*) FROM {AGREGADO}), (SELECT sum(vezes) FROM {PROCURA})")
                self.assertEqual(tuple(self.admin.fetchone()), esperado)
        self.admin.execute("RESET ROLE")

    def test_a_volta_nao_le_o_que_o_cliente_escreveu(self) -> None:
        self.papel("kamba_batch")
        self.admin.execute("SELECT tenant_id, contact_id, canal, criado_at FROM platform.agent_messages")
        self.admin.execute("SELECT contact_id, linhas, estado, criado_at, expira_at FROM platform.saved_carts")
        for sql in ("SELECT texto FROM platform.agent_messages", f"INSERT INTO {PROCURA} (tenant_id, dia, tipo, chave) "
                    f"VALUES ('{self.tenant}', '2026-12-01', 'termo', 'arroz')"):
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

    def test_desce_e_volta(self) -> None:
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        c = conexao.cursor()
        alembic_ok("downgrade", ANTES)
        try:
            c.execute("SELECT to_regclass(%s) IS NULL AND to_regclass(%s) IS NULL "
                      "AND NOT has_column_privilege('kamba_batch', 'platform.agent_messages', 'criado_at', 'SELECT') "
                      "AND NOT has_column_privilege('kamba_batch', 'platform.saved_carts', 'linhas', 'SELECT')",
                      (AGREGADO, PROCURA))
            self.assertTrue(c.fetchone()[0])
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
