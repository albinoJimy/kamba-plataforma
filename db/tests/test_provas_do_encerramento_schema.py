"""A revisao das provas do encerramento contra a base (KAM-248).

O que so uma base prova, e por isso este ficheiro existe:

1. **A forma**: as oito colunas (a `acertado_at` e do KAM-339, `0102`), e as restricoes que recusam uma prova fora da
   lista, um HMAC fora da forma e tentativas negativas.
2. **A RLS**: um tenant nao le nem muda o desafio de outro como `kamba_app`, e
   nao o escreve no tenant de outro.
3. **As concessoes**: o `kamba_app` nao apaga (marca o `usado_at`); o
   `kamba_batch` apaga e so le o `tenant_id`. E as tres a que a revisao da o
   `DELETE` do lote (decisao do fundador de 2026-12-09, P4 = A).
4. **O `downgrade`** para a revisao anterior, lida da revisao, e de volta: a
   tabela sai, e das concessoes nas tres sai so o que a revisao deu.
"""

from __future__ import annotations

import re
from pathlib import Path

import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic_ok,
    em_head,
)

RAIZ = Path(__file__).resolve().parents[2]
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_provas_do_encerramento.py"))

PROVA = "platform.offboarding_prova"
HMAC_HEX = "c" * 64
#: As tres a que a revisao da o `DELETE` do lote, e se lhes da o `SELECT (tenant_id)`.
TRES = (
    ("platform.onboarding_otp", True),
    ("platform.painel_revogacao", True),
    ("platform.onboarding_guia", False),
)


class TestProvasDoEncerramento(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()

    def _tenant(self) -> str:
        return factories.tenant(self.admin)

    def _como(self, papel: str, tenant: str | None) -> None:
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.admin, tenant)

    def _de_volta(self) -> None:
        self.admin.execute("ROLLBACK TO SAVEPOINT papel")

    def _inserir(self, tenant: str, prova: str = "otp", segredo: str = HMAC_HEX) -> None:
        self.admin.execute(
            f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) "
            "VALUES (%s, %s, %s, now() + interval '10 minutes')",
            (tenant, prova, segredo),
        )

    # ------------------------------------------------------------ a forma

    def test_as_colunas_sao_as_oito(self) -> None:
        self.assertEqual(
            self.consultar(
                "SELECT column_name::text, data_type::text, is_nullable::text "
                "FROM information_schema.columns "
                "WHERE table_schema = 'platform' AND table_name = 'offboarding_prova' "
                "ORDER BY ordinal_position"
            ),
            [
                ("tenant_id", "uuid", "NO"),
                ("prova", "text", "NO"),
                ("segredo_hmac", "text", "NO"),
                ("expira_at", "timestamp with time zone", "NO"),
                ("tentativas", "integer", "NO"),
                ("usado_at", "timestamp with time zone", "YES"),
                ("criado_at", "timestamp with time zone", "NO"),
                ("acertado_at", "timestamp with time zone", "YES"),
            ],
        )

    def test_as_restricoes_recusam_o_que_esta_fora(self) -> None:
        tenant = self._tenant()
        casos = (
            ("prova fora da lista", "INSERT INTO platform.offboarding_prova "
             "(tenant_id, prova, segredo_hmac, expira_at) VALUES (%s, 'sms', %s, now())", (tenant, HMAC_HEX)),
            ("o codigo em claro", "INSERT INTO platform.offboarding_prova "
             "(tenant_id, prova, segredo_hmac, expira_at) VALUES (%s, 'otp', '123456', now())", (tenant,)),
            ("hexadecimal em maiusculas", "INSERT INTO platform.offboarding_prova "
             "(tenant_id, prova, segredo_hmac, expira_at) VALUES (%s, 'otp', %s, now())", (tenant, "C" * 64)),
            ("tentativas negativas", "INSERT INTO platform.offboarding_prova "
             "(tenant_id, prova, segredo_hmac, expira_at, tentativas) VALUES (%s, 'email', %s, now(), -1)",
             (tenant, HMAC_HEX)),
        )
        for nome, sql, parametros in casos:
            with self.subTest(caso=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, sql, parametros)

    def test_um_desafio_por_prova_e_por_tenant(self) -> None:
        tenant = self._tenant()
        self._inserir(tenant, "otp")
        self._inserir(tenant, "email")
        self.assertErroSql("23505", self.admin,
                           f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) "
                           "VALUES (%s, 'otp', %s, now())", (tenant, HMAC_HEX))
        self.assertErroSql("23503", self.admin,
                           f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) "
                           "VALUES (gen_random_uuid(), 'otp', %s, now())", (HMAC_HEX,))

    # ------------------------------------------------------------ a RLS

    def test_um_tenant_nao_le_nem_muda_o_desafio_de_outro(self) -> None:
        a, b = self._tenant(), self._tenant()
        self._como("kamba_app", a)
        self._inserir(a)
        self.admin.execute(f"SELECT count(*) FROM {PROVA} WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.fetchone()[0], 1)
        factories.contexto(self.admin, b)
        self.admin.execute(f"SELECT count(*) FROM {PROVA} WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.fetchone()[0], 0, "com o contexto de outro tenant, zero")
        self.admin.execute(f"UPDATE {PROVA} SET tentativas = 9 WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.rowcount, 0, "e nao muda o desafio de outro")
        factories.contexto(self.admin, None)
        self.admin.execute(f"SELECT count(*) FROM {PROVA} WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.fetchone()[0], 0, "sem contexto, zero")
        factories.contexto(self.admin, a)
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.admin,
            f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) VALUES (%s, 'otp', %s, now())",
            (b, HMAC_HEX),
        )
        self._de_volta()

    # ------------------------------------------------------------ as concessoes

    def test_a_aplicacao_nao_apaga_marca_se_usado(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        self._inserir(tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"DELETE FROM {PROVA} WHERE tenant_id = %s", (tenant,))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin,
                           f"UPDATE {PROVA} SET prova = 'email' WHERE tenant_id = %s", (tenant,))
        self.admin.execute(
            f"UPDATE {PROVA} SET usado_at = now(), tentativas = tentativas + 1 WHERE tenant_id = %s", (tenant,))
        self.assertEqual(self.admin.rowcount, 1)
        self._de_volta()

    def test_o_lote_apaga_e_so_le_o_tenant(self) -> None:
        a, b = self._tenant(), self._tenant()
        self._inserir(a)
        self._inserir(b)
        self._como("kamba_batch", None)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin,
                           f"SELECT segredo_hmac FROM {PROVA} WHERE tenant_id = %s", (a,))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin,
                           f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) "
                           "VALUES (%s, 'email', %s, now())", (a, HMAC_HEX))
        self.admin.execute(f"DELETE FROM {PROVA} WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.rowcount, 1, "so a do tenant encerrado")
        self._de_volta()
        self.admin.execute(f"SELECT count(*) FROM {PROVA} WHERE tenant_id = %s", (b,))
        self.assertEqual(self.admin.fetchone()[0], 1)

    def test_as_tres_sem_caminho_ganham_o_delete_do_lote(self) -> None:
        """KAM-248, decisao do fundador de 2026-12-09 (P4 = A): «a purga apaga»."""
        for tabela, so_o_tenant in TRES:
            with self.subTest(tabela=tabela):
                self.assertTrue(self._pode("kamba_batch", tabela, "DELETE"))
                self.assertTrue(self._pode_coluna("kamba_batch", tabela, "tenant_id"))
                # O desafio e as revogacoes: so o `tenant_id`. O guia: a tabela, da `0090`.
                self.assertEqual(self._pode("kamba_batch", tabela, "SELECT"), not so_o_tenant)

    def _pode(self, papel: str, tabela: str, privilegio: str) -> bool:
        return self.consultar("SELECT has_table_privilege(%s, %s, %s)", (papel, tabela, privilegio))[0][0]

    def _pode_coluna(self, papel: str, tabela: str, coluna: str) -> bool:
        return self.consultar(
            "SELECT has_column_privilege(%s, %s, %s, 'SELECT')", (papel, tabela, coluna))[0][0]


def _anterior() -> str:
    """O `down_revision` da revisao, lido dela: muda na integracao, e o ensaio segue-o."""
    achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
    assert achado is not None
    return achado.group(1)


class TestDowngradeDasProvasDoEncerramento(ComBase):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta.

    **Nao exige `em_head()` no meio**, pela licao do KAM-089: com outra revisao
    por cima, o Alembic desce-a primeiro.
    """

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _estado(self) -> tuple:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute("SELECT to_regclass('platform.offboarding_prova') IS NOT NULL")
            existe = c.fetchone()[0]
            privilegios = []
            for tabela, _ in TRES:
                c.execute(
                    "SELECT has_table_privilege('kamba_batch', %s, 'DELETE'), "
                    "has_table_privilege('kamba_batch', %s, 'SELECT'), "
                    "has_column_privilege('kamba_batch', %s, 'tenant_id', 'SELECT')",
                    (tabela, tabela, tabela),
                )
                privilegios.append(tuple(c.fetchone()))
            return existe, tuple(privilegios)
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        alembic_ok("downgrade", _anterior())
        try:
            # Sem a tabela, e o lote como estava: nada no desafio nem nas revogacoes, e
            # o `SELECT` da `0090` no guia, que nao e desta revisao e fica.
            self.assertEqual(
                self._estado(),
                (False, ((False, False, False), (False, False, False), (False, True, True))),
            )
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(
            self._estado(),
            (True, ((True, False, True), (True, False, True), (True, True, True))),
        )
