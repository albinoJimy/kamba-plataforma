"""A marca de acerto nas provas do encerramento contra a base (KAM-339).

O que so uma base prova, e por isso este ficheiro existe:

1. **O `kamba_app` nao escreve a marca**: nem `UPDATE` nem `INSERT` da
   `acertado_at`, no proprio tenant e no contexto de outro (`42501`).
2. **A funcao e a unica escritora**: consome a ligacao so com o OTP do tenant
   ja consumido, marca as duas linhas, e nao marca outro tenant.
3. **So o `kamba_app` a executa.**
4. **O limite escrito**: quem emite as provas reemite a ligacao com um resumo
   seu e marca-a pela funcao. Se este ensaio ficar vermelho, o limite fechou-se
   e o canon deixa de o dever dizer.
5. **O `downgrade`** para a revisao anterior, lida da revisao, e de volta.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import ligacao
from tests import factories
from tests.base import PRIVILEGIO_INSUFICIENTE, ComBase, alembic_ok, em_head

RAIZ = Path(__file__).resolve().parents[2]
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_marca_de_acerto.py"))

PROVA = "platform.offboarding_prova"
OTP_HMAC = "c" * 64
TOKEN = "token-de-ensaio"
RESUMO = hashlib.sha256(TOKEN.encode()).hexdigest()
ACERTAR = "SELECT platform.offboarding_acertar(%s, %s, now())"


class TestMarcaDeAcerto(ComBase):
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

    def _emitir(self, tenant: str) -> None:
        """As duas provas por usar, como as emite o `ProvasNaBase`."""
        for prova, segredo in (("otp", OTP_HMAC), ("email", RESUMO)):
            self.admin.execute(
                f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at, tentativas) "
                "VALUES (%s, %s, %s, now() + interval '10 minutes', 0)",
                (tenant, prova, segredo),
            )

    def _marcas(self, tenant: str) -> dict[str, bool]:
        factories.contexto(self.admin, tenant)
        self.admin.execute(
            f"SELECT prova, acertado_at IS NOT NULL FROM {PROVA} WHERE tenant_id = %s", (tenant,))
        return dict(self.admin.fetchall())

    def _acertar(self, tenant: str, resumo: str = RESUMO) -> bool:
        self.admin.execute(ACERTAR, (tenant, resumo))
        return self.admin.fetchone()[0]

    # ------------------------------------------------- o kamba_app nao a escreve

    def test_o_kamba_app_nao_escreve_a_marca_no_seu_tenant_nem_no_de_outro(self) -> None:
        a, b = self._tenant(), self._tenant()
        factories.contexto(self.admin, a)
        self._emitir(a)
        for contexto in (a, b):
            with self.subTest(contexto="proprio" if contexto == a else "outro"):
                self._como("kamba_app", contexto)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.admin,
                    f"UPDATE {PROVA} SET acertado_at = now() WHERE tenant_id = %s", (a,))
                self._de_volta()
                self._como("kamba_app", contexto)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.admin,
                    f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at, acertado_at) "
                    "VALUES (%s, 'otp', %s, now(), now())", (contexto, OTP_HMAC))
                self._de_volta()
                # A emissao do `ProvasNaBase` com a marca no `DO UPDATE`.
                self._como("kamba_app", contexto)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.admin,
                    f"INSERT INTO {PROVA} (tenant_id, prova, segredo_hmac, expira_at) "
                    "VALUES (%s, 'otp', %s, now()) ON CONFLICT (tenant_id, prova) "
                    "DO UPDATE SET acertado_at = now()", (a, OTP_HMAC))
                self._de_volta()
        self.assertEqual(self._marcas(a), {"otp": False, "email": False})

    # ------------------------------------------------- a funcao

    def test_a_funcao_marca_as_duas_so_com_o_otp_consumido_e_uma_vez(self) -> None:
        tenant = self._tenant()
        factories.contexto(self.admin, tenant)
        self._emitir(tenant)
        self._como("kamba_app", tenant)
        self.assertFalse(self._acertar(tenant), "com o OTP por usar, a ligacao nao se consome")
        self.admin.execute(f"UPDATE {PROVA} SET usado_at = now() WHERE tenant_id = %s AND prova = 'otp'", (tenant,))
        self.assertFalse(self._acertar(tenant, "d" * 64), "o resumo errado nao consome")
        self.assertTrue(self._acertar(tenant))
        self.assertFalse(self._acertar(tenant), "uso unico")
        self.assertEqual(self._marcas(tenant), {"otp": True, "email": True})
        self._de_volta()

    def test_a_ligacao_vencida_nao_se_consome(self) -> None:
        tenant = self._tenant()
        factories.contexto(self.admin, tenant)
        self._emitir(tenant)
        self.admin.execute(
            f"UPDATE {PROVA} SET usado_at = now(), expira_at = now() - interval '1 second' "
            "WHERE tenant_id = %s", (tenant,))
        self.admin.execute(f"UPDATE {PROVA} SET usado_at = NULL WHERE tenant_id = %s AND prova = 'email'", (tenant,))
        self._como("kamba_app", tenant)
        self.assertFalse(self._acertar(tenant))
        self._de_volta()
        self.assertEqual(self._marcas(tenant), {"otp": False, "email": False})

    def test_a_funcao_nao_marca_outro_tenant(self) -> None:
        a, b = self._tenant(), self._tenant()
        factories.contexto(self.admin, b)
        self._emitir(b)
        self.admin.execute(f"UPDATE {PROVA} SET usado_at = now() WHERE tenant_id = %s AND prova = 'otp'", (b,))
        # Corre sob a RLS do contexto de quem chama: com o contexto de A, B nao se ve.
        self._como("kamba_app", a)
        self.assertFalse(self._acertar(b))
        self._de_volta()
        self.assertEqual(self._marcas(b), {"otp": False, "email": False})

    def test_so_o_kamba_app_executa_a_funcao(self) -> None:
        funcao = "platform.offboarding_acertar(uuid, text, timestamptz)"
        papeis = ("kamba_app", "kamba_batch", "kamba_identity", "kamba_audit", "public")
        self.assertEqual(
            {p: self.consultar("SELECT has_function_privilege(%s, %s, 'EXECUTE')", (p, funcao))[0][0]
             for p in papeis},
            {"kamba_app": True, "kamba_batch": False, "kamba_identity": False,
             "kamba_audit": False, "public": False},
        )

    # ------------------------------------------------- o limite escrito

    def test_o_limite_quem_emite_as_provas_marca_as_pela_funcao(self) -> None:
        """O `kamba_app` emite: reescreve a ligacao com um resumo seu e chama a funcao.

        E o limite que o dicionario (§3.77) e a `0102` escrevem. Fecha-lo pede que
        as provas nao as emita o `kamba_app`, decisao do fundador.
        """
        tenant = self._tenant()
        factories.contexto(self.admin, tenant)
        self._emitir(tenant)
        self._como("kamba_app", tenant)
        meu = hashlib.sha256(b"um token do atacante").hexdigest()
        self.admin.execute(
            f"UPDATE {PROVA} SET segredo_hmac = %s WHERE tenant_id = %s AND prova = 'email'", (meu, tenant))
        self.admin.execute(f"UPDATE {PROVA} SET usado_at = now() WHERE tenant_id = %s AND prova = 'otp'", (tenant,))
        self.assertTrue(self._acertar(tenant, meu))
        self.assertEqual(self._marcas(tenant), {"otp": True, "email": True})
        self._de_volta()


def _anterior() -> str:
    """O `down_revision` da revisao, lido dela: muda na integracao, e o ensaio segue-o."""
    achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
    assert achado is not None
    return achado.group(1)


class TestDowngradeDaMarcaDeAcerto(ComBase):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta."""

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _estado(self) -> tuple[bool, bool]:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'platform' "
                "AND table_name = 'offboarding_prova' AND column_name = 'acertado_at'), "
                "to_regprocedure('platform.offboarding_acertar(uuid, text, timestamptz)') IS NOT NULL"
            )
            return tuple(c.fetchone())
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        alembic_ok("downgrade", _anterior())
        try:
            self.assertEqual(self._estado(), (False, False))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._estado(), (True, True))
