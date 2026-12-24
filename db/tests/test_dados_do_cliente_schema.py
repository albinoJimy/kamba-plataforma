"""A revisao dos dados do cliente contra a base (KAM-394).

O que so uma base prova: que estado vai com que campo, uma linha por contacto e campo, o
que cada papel ve, e a descida. A cifra esta em `packages/core-ts/tests_bd/`, e o percurso
com os processos em `db/tests_entrada/test_dados_do_cliente.py`.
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
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

TABELA = "platform.contact_details"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_dados_do_cliente.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, contact_id, campo, estado, valor_enc, dek_id) "
    "VALUES (%s, %s, %s, %s, %s, %s)"
)


class TestDadosDoCliente(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)
        self.dek = factories.dek(self.admin, self.tenant, self.contacto)

    def linha(self, campo: str, estado: str = "dado", **outros) -> tuple:
        dado = estado == "dado"
        valores = {"valor": b"\x01" if dado else None, "dek": self.dek if dado else None, **outros}
        return (self.tenant, self.contacto, campo, estado, valores["valor"], valores["dek"])

    def test_cada_campo_so_aceita_os_estados_dele(self) -> None:
        for campo, estado in (("numero", "whatsapp"), ("segundo_contacto", "saltado"),
                              ("email", "saltado"), ("observacoes", "saltado"), ("nif", "dado")):
            with self.subTest(aceita=(campo, estado)):
                self.admin.execute(INSERIR, self.linha(campo, estado))
        for campo, estado in (("nome", "saltado"), ("nif", "saltado"), ("numero", "saltado"),
                              ("nome", "whatsapp"), ("morada", "dado"), ("nome", "recusado")):
            with self.subTest(recusa=(campo, estado)):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, self.linha(campo, estado))

    def test_um_dado_leva_a_cifra_e_a_chave_e_o_resto_nenhuma(self) -> None:
        for linha in (self.linha("nome", valor=None), self.linha("nome", dek=None),
                      self.linha("email", "saltado", valor=b"\x01"), self.linha("email", "saltado", dek=self.dek)):
            with self.subTest(linha=linha[2:]):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, linha)

    def test_uma_linha_por_contacto_e_campo(self) -> None:
        self.admin.execute(INSERIR, self.linha("nome"))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR, self.linha("nome"))

    def test_as_observacoes_presas_a_uma_encomenda_deixam_lugar_as_seguintes(self) -> None:
        self.admin.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
            "VALUES (%s, %s, %s, 500000, '[]'::jsonb) RETURNING id::text",
            (self.tenant, self.contacto, uuid.uuid4().hex),
        )
        encomenda = self.admin.fetchone()[0]
        self.admin.execute(INSERIR, self.linha("observacoes"))
        prender = f"UPDATE {TABELA} SET order_id = %s WHERE order_id IS NULL AND campo = %s"
        self.admin.execute(prender, (encomenda, "observacoes"))
        self.admin.execute(INSERIR, self.linha("observacoes"))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, prender, (encomenda, "observacoes"))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, prender, (str(uuid.uuid4()), "observacoes"))
        self.admin.execute(INSERIR, self.linha("nome"))
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, prender, (encomenda, "nome"))

    def test_nao_se_cifra_com_a_chave_de_outra_loja(self) -> None:
        outra = factories.tenant(self.admin)
        de_fora = factories.dek(self.admin, outra, factories.contacto(self.admin, outra))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, INSERIR, self.linha("nome", dek=de_fora))

    def test_a_aplicacao_prende_as_observacoes_e_nao_ve_mais_nada(self) -> None:
        self.admin.execute(INSERIR, self.linha("observacoes"))
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.admin, self.tenant)
        self.admin.execute(f"SELECT campo FROM {TABELA}")
        self.assertEqual([tuple(linha) for linha in self.admin.fetchall()], [("observacoes",)])
        for sql in (f"SELECT valor_enc FROM {TABELA}", f"SELECT estado FROM {TABELA}",
                    f"DELETE FROM {TABELA}", f"UPDATE {TABELA} SET valor_enc = NULL",
                    f"INSERT INTO {TABELA} (tenant_id) VALUES (gen_random_uuid())"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        factories.contexto(self.admin, str(uuid.uuid4()))
        self.admin.execute(f"SELECT count(campo) FROM {TABELA}")
        self.assertEqual(self.admin.fetchone()[0], 0)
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
            c.execute("SELECT to_regclass(%s) IS NULL", (TABELA,))
            self.assertTrue(c.fetchone()[0])
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
