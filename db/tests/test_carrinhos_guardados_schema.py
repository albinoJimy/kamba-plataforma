"""A revisao dos carrinhos guardados contra a base (KAM-393).

O que so uma base prova: um aberto por contacto, os estados que se dizem por inteiro, o
que cada papel pode mudar, e a descida. O percurso com os processos esta em
`db/tests_entrada/test_carrinho_guardado.py`.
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

TABELA = "platform.saved_carts"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_carrinhos_guardados.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
LINHAS = '[{"sku": "a", "qty": 1, "preco_minor": "100"}]'
INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, contact_id, draft_id, linhas, total_minor, expira_at) "
    "VALUES (%s, %s, 'd1', %s::jsonb, %s, now() + interval '7 days') RETURNING saved_cart_id::text"
)


class TestCarrinhosGuardados(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)

    def carrinho(self) -> str:
        self.admin.execute(INSERIR, (self.tenant, self.contacto, LINHAS, 100))
        return self.admin.fetchone()[0]

    def test_um_aberto_por_contacto_e_os_fechados_que_forem_precisos(self) -> None:
        for _ in range(2):
            ident = self.carrinho()
            self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR, (self.tenant, self.contacto, LINHAS, 100))
            self.admin.execute(
                f"UPDATE {TABELA} SET estado = 'substituido', fechado_at = now() WHERE saved_cart_id = %s", (ident,))
        self.carrinho()

    def test_um_carrinho_tem_de_uma_a_dez_linhas_e_um_total(self) -> None:
        onze = "[" + ",".join('{"sku": "a", "qty": 1}' for _ in range(11)) + "]"
        for linhas, total in (("[]", 1), ("{}", 1), (onze, 1), (LINHAS, -1)):
            with self.subTest(linhas=linhas[:20], total=total):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, self.contacto, linhas, total))

    def test_o_contacto_e_da_loja_do_carrinho(self) -> None:
        outra = factories.tenant(self.admin)
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, INSERIR, (outra, self.contacto, LINHAS, 1))

    def test_cada_estado_diz_o_que_aconteceu(self) -> None:
        ident = self.carrinho()
        for sql in (
            "estado = 'largado'",
            "fechado_at = now()",
            "estado = 'encomendado', fechado_at = now()",
            "estado = 'largado', fechado_at = now(), order_id = gen_random_uuid()",
            "estado = 'esquecido', fechado_at = now()",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {TABELA} SET {sql} WHERE saved_cart_id = %s", (ident,))
        self.assertErroSql(
            VIOLACAO_DE_FK, self.admin,
            f"UPDATE {TABELA} SET estado = 'encomendado', fechado_at = now(), order_id = gen_random_uuid() "
            "WHERE saved_cart_id = %s", (ident,))

    def test_a_aplicacao_nao_muda_de_quem_e_nem_ve_a_outra_loja(self) -> None:
        self.carrinho()
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.admin, self.tenant)
        for coluna in ("tenant_id = tenant_id", "contact_id = contact_id", "criado_at = criado_at"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {TABELA} SET {coluna}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"DELETE FROM {TABELA}")
        factories.contexto(self.admin, str(uuid.uuid4()))
        self.admin.execute(f"SELECT count(*) FROM {TABELA}")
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
