"""A revisao da preparacao da encomenda contra a base (KAM-406).

O que so uma base prova: os passos que se dao, a encomenda que se prepara, o registo de cada
passo com quem o deu, o artigo em falta que prende a encomenda, o isolamento entre lojas e a
descida. O percurso com os processos esta em `db/tests_entrada/test_preparacao.py`.
"""

from __future__ import annotations

import json
import re
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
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

PREPARACOES, REGISTO, FALTAS = (
    f"platform.{t}" for t in ("order_preparations", "order_preparation_log", "order_missing_items"))
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_preparacao_da_encomenda.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
LINHAS = json.dumps([{"sku": "a", "nome": "A", "qty": 1, "preco_minor": "100"}])
COMECAR = (
    f"INSERT INTO {PREPARACOES} (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
    "VALUES (%s, %s, now() + interval '1 day', 'loja', 'dono', 'dono-1')"
)
FALTAR = (
    f"INSERT INTO {FALTAS} (tenant_id, order_id, linhas, valor_minor, actor_kind, actor_id) "
    "VALUES (%s, %s, %s::jsonb, 100, 'dono', 'dono-1')"
)
AVANCAR = (
    f"UPDATE {PREPARACOES} SET estado = %s, version = version + %s, causa = 'loja', actor_kind = 'dono', "
    "actor_id = 'dono-2' WHERE order_id = %s"
)


class TestPreparacao(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant, self.outra = factories.tenant(self.admin), factories.tenant(self.admin)

    def encomenda(self, meio: str | None = "numerario_loja", tenant: str | None = None, espera: bool = True) -> str:
        """Uma encomenda a espera do pagamento, com o meio que o cliente escolheu."""
        tenant = tenant or self.tenant
        self.admin.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
            "  meio_pagamento, entrega_modo) VALUES (%s, %s, %s, 100, %s::jsonb, %s, %s) RETURNING id::text",
            (tenant, factories.contacto(self.admin, tenant), uuid.uuid4().hex, LINHAS, meio,
             "entrega" if meio == "numerario_entrega" else "levantamento"))
        ident = self.admin.fetchone()[0]
        if espera:
            self.admin.execute(
                "UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1, "
                "expira_at = now() + interval '1 day' WHERE id = %s", (ident,))
        return ident

    def preparar(self, *estados: str) -> str:
        ident = self.encomenda()
        self.admin.execute(COMECAR, (self.tenant, ident))
        for estado in estados:
            self.admin.execute(AVANCAR, (estado, 1, ident))
        return ident

    def recusa(self, sql: str, valores: tuple, restricao: str) -> None:
        """Falha pela restricao com este nome: tres do gatilho dao o mesmo SQLSTATE."""
        self.assertIn(restricao, self.falha(sql, valores))

    def falha(self, sql: str, valores: tuple) -> str:
        self.admin.execute("SAVEPOINT recusa")
        try:
            with self.assertRaises(pg8000.dbapi.DatabaseError) as capturado:
                self.admin.execute(sql, valores)
        finally:
            self.admin.execute("ROLLBACK TO SAVEPOINT recusa")
        return str(capturado.exception)

    # ------------------------------------------------------------- os passos

    def test_so_se_da_um_passo_de_cada_vez_e_para_a_frente(self) -> None:
        for ate, para, passo in (
            ((), "em_preparacao", 1),
            ((), "em_conferencia", 0),
            ((), "em_conferencia", 2),
            (("em_conferencia",), "em_preparacao", 1),
            (("pronta",), "em_conferencia", 1),
            (("em_conferencia", "pronta"), "em_preparacao", 1),
        ):
            with self.subTest(ate=ate, para=para, passo=passo):
                self.recusa(AVANCAR, (para, passo, self.preparar(*ate)), "order_preparations_passo_ck")

    def test_uma_preparacao_comeca_no_principio(self) -> None:
        sql = COMECAR.replace("(tenant_id,", "(estado, tenant_id,").replace("VALUES (", "VALUES ('pronta', ")
        self.recusa(sql, (self.tenant, self.encomenda()), "order_preparations_passo_ck")

    def test_so_se_prepara_a_paga_ou_a_que_se_paga_em_dinheiro(self) -> None:
        for meio, espera in ((None, True), ("transferencia", True), ("multicaixa_express", True), ("numerario_loja", False)):
            with self.subTest(meio=meio, espera=espera):
                self.recusa(COMECAR, (self.tenant, self.encomenda(meio, espera=espera)), "order_preparations_encomenda_ck")
        for meio in ("numerario_loja", "numerario_entrega"):
            self.admin.execute(COMECAR, (self.tenant, self.encomenda(meio)))

    def test_uma_encomenda_expirada_a_meio_nao_avanca(self) -> None:
        ident = self.preparar()
        self.admin.execute(
            "UPDATE platform.orders_mirror SET estado = 'expirada', version = version + 1 WHERE id = %s", (ident,))
        self.recusa(AVANCAR, ("em_conferencia", 1, ident), "order_preparations_encomenda_ck")

    def test_cada_passo_fica_no_registo_com_quem_o_deu(self) -> None:
        ident = self.preparar("em_conferencia", "pronta")
        # Mudar o prazo a mao nao e um passo.
        self.admin.execute(f"UPDATE {PREPARACOES} SET estado = estado WHERE order_id = %s", (ident,))
        self.admin.execute(
            f"SELECT version, de, para, causa, actor_kind, actor_id FROM {REGISTO} WHERE order_id = %s ORDER BY version", (ident,))
        self.assertEqual([tuple(l) for l in self.admin.fetchall()], [
            (1, None, "em_preparacao", "loja", "dono", "dono-1"),
            (2, "em_preparacao", "em_conferencia", "loja", "dono", "dono-2"),
            (3, "em_conferencia", "pronta", "loja", "dono", "dono-2"),
        ])

    # ------------------------------------------------------ o artigo em falta

    def test_uma_falta_por_resolver_de_cada_vez_e_prende_a_pronta(self) -> None:
        ident = self.preparar("em_conferencia")
        self.admin.execute(FALTAR, (self.tenant, ident, LINHAS))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, FALTAR, (self.tenant, ident, LINHAS))
        self.recusa(AVANCAR, ("pronta", 1, ident), "order_preparations_falta_ck")
        # O reembolso so pedido ainda a prende: a loja nao o tratou.
        resolver = f"UPDATE {FALTAS} SET resolucao = %s, resolvida_at = now(), resolvida_por = 'x' WHERE order_id = %s"
        escolher = (
            f"UPDATE {FALTAS} SET resolucao = %s, resolvida_at = now(), resolvida_por = 'x', escolha = %s, "
            "escolhida_at = now() WHERE order_id = %s")
        self.admin.execute(escolher, ("pedir_reembolso", "pedir_reembolso", ident))
        self.recusa(AVANCAR, ("pronta", 1, ident), "order_preparations_falta_ck")
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, FALTAR, (self.tenant, ident, LINHAS))
        self.admin.execute(resolver, ("loja_resolveu", ident))
        self.admin.execute(FALTAR, (self.tenant, ident, LINHAS))
        self.admin.execute(escolher, ("seguir_sem_ele", "seguir_sem_ele", ident))
        self.admin.execute(AVANCAR, ("pronta", 1, ident))

    def test_uma_falta_diz_se_por_inteiro(self) -> None:
        ident = self.preparar()
        for linhas in ("[]", "{}"):
            self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, FALTAR, (self.tenant, ident, linhas))
        self.admin.execute(FALTAR, (self.tenant, ident, LINHAS))
        for sql in (
            "resolucao = 'seguir_sem_ele'",
            "resolvida_at = now(), resolvida_por = 'x'",
            "resolucao = 'esquecer', resolvida_at = now(), resolvida_por = 'x'",
            "devolvida_at = now(), devolvida_por = 'x'",
            "resolucao = 'loja_resolveu', resolvida_at = now(), resolvida_por = 'x', devolvida_at = now(), devolvida_por = 'x'",
            "resolucao = 'seguir_sem_ele', resolvida_at = now(), resolvida_por = 'x', devolvida_at = now()",
            "resolucao = 'seguir_sem_ele', resolvida_at = now(), resolvida_por = 'x', escolha = 'seguir_sem_ele'",
            "resolucao = 'pedir_reembolso', resolvida_at = now(), resolvida_por = 'x', escolha = 'seguir_sem_ele', escolhida_at = now()",
            "resolucao = 'loja_resolveu', resolvida_at = now(), resolvida_por = 'x', escolha = 'loja_resolveu', escolhida_at = now()",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {FALTAS} SET {sql} WHERE order_id = %s", (ident,))

    def test_a_escolha_do_cliente_fica_quando_a_loja_resolve_de_outra_forma(self) -> None:
        ident = self.preparar()
        self.admin.execute(FALTAR, (self.tenant, ident, LINHAS))
        self.admin.execute(
            f"UPDATE {FALTAS} SET resolucao = 'pedir_reembolso', resolvida_at = now(), resolvida_por = 'cliente:x', "
            "escolha = 'pedir_reembolso', escolhida_at = now() WHERE order_id = %s", (ident,))
        self.admin.execute(f"UPDATE {FALTAS} SET resolucao = 'loja_resolveu' WHERE order_id = %s", (ident,))

    def test_so_falta_um_artigo_ao_que_se_esta_a_preparar(self) -> None:
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, FALTAR, (self.tenant, self.encomenda(), LINHAS))

    # ----------------------------------------------------------- o isolamento

    def test_a_loja_do_lado_nao_le_nem_escreve(self) -> None:
        minha, dela = self.preparar("em_conferencia"), self.encomenda(tenant=self.outra)
        self.admin.execute(FALTAR, (self.tenant, minha, LINHAS))
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        for contexto, quantas in ((self.tenant, (1, 2, 1)), (self.outra, (0, 0, 0)), (None, (0, 0, 0))):
            factories.contexto(self.admin, contexto)
            for tabela, n in zip((PREPARACOES, REGISTO, FALTAS), quantas, strict=True):
                with self.subTest(contexto=contexto, tabela=tabela):
                    self.admin.execute(f"SELECT count(*) FROM {tabela}")
                    self.assertEqual(self.admin.fetchone()[0], n)
        factories.contexto(self.admin, self.tenant)
        registar = (
            f"INSERT INTO {REGISTO} (tenant_id, order_id, para, version, causa, actor_kind, actor_id) "
            "VALUES (%s, %s, 'pronta', 9, 'loja', 'dono', 'x')")
        for sql, valores in ((COMECAR, (self.outra, dela)), (FALTAR, (self.outra, dela, LINHAS)), (registar, (self.outra, dela))):
            with self.subTest(sql=sql[:50]):
                self.assertIn("row-level security", self.falha(sql, valores))
        # Uma encomenda de outra loja nao se prepara em nome desta.
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, COMECAR, (self.tenant, dela))
        for sql in (
            f"UPDATE {PREPARACOES} SET prazo_at = now()", f"UPDATE {REGISTO} SET actor_id = 'x'", f"UPDATE {FALTAS} SET linhas = linhas",
            f"DELETE FROM {PREPARACOES}", f"DELETE FROM {REGISTO}", f"DELETE FROM {FALTAS}",
        ):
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
            for objecto in (PREPARACOES, REGISTO, FALTAS):
                c.execute("SELECT to_regclass(%s) IS NULL", (objecto,))
                self.assertTrue(c.fetchone()[0], objecto)
            c.execute("SELECT count(*) FROM pg_proc WHERE proname LIKE 'order\\_preparations\\_%%'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
