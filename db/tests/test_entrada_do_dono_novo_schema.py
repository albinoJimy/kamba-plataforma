"""A revisao da entrada do dono novo: a busca, o numero cifrado, a descida e a volta (KAM-545).

A troca feita pelo codigo que a faz, e quem entra depois dela, mede-se em
`packages/core-ts/tests_bd/dono.bd.test.ts`; o caminho inteiro, com os processos, em
`../tests_integracao/test_documentos_da_loja.py`. Aqui fica o que e da base.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import PRIVILEGIO_INSUFICIENTE, ComBase, alembic_ok, em_head

RAIZ = Path(__file__).resolve().parents[2]
#: Por *glob* e nao pelo numero: o numero da-se na integracao.
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_entrada_do_dono_novo.py"))
BUSCA = "SELECT id::text, tenant_id::text FROM platform.registo_casos_do_dono(%s)"


def _hmac() -> str:
    return uuid.uuid4().hex * 2


class TestEntradaDoDonoNovo(ComBase):
    """Cada ensaio numa transaccao que se desfaz, como administrador, e os papeis por `SET LOCAL ROLE`."""

    def setUp(self) -> None:
        super().setUp()
        self.c = self.ligar("admin").cursor()

    def _loja(self, telefone: str, fase: str = "activo") -> tuple[str, str]:
        tenant = factories.tenant(self.c)
        self.c.execute(
            "INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, "
            "nif_enc, nif_hmac, phone_enc, phone_hmac) VALUES (gen_random_uuid(), %s, %s, 'convite', 'Loja', 'mercearia', "
            "'\\x01', decode(%s, 'hex'), '\\x01', decode(%s, 'hex')) RETURNING id::text",
            (tenant, fase, _hmac(), telefone),
        )
        return self.c.fetchone()[0], str(tenant)

    def _troca(self, tenant: str, telefone: str, dias: int = 0, estado: str = "feita", cifra: bytes | None = b"\x01") -> str:
        contacto = factories.contacto(self.c, tenant)
        self.c.execute(
            "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, "
            "contact_id, decidido_at, telefone_enc) VALUES (%s, %s, %s, true, now(), %s, %s, "
            "CASE WHEN %s IN ('pedida', 'pendente') THEN NULL ELSE now() - make_interval(days => %s) END, %s) RETURNING change_id::text",
            (tenant, f"troca:{uuid.uuid4()}", telefone, estado, contacto, estado, dias, cifra),
        )
        return self.c.fetchone()[0]

    def _buscar(self, telefone: str, papel: str = "kamba_app") -> list[tuple[str, str]]:
        self.c.execute("SAVEPOINT papel")
        self.c.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.c, None)
        self.c.execute(BUSCA, (telefone,))
        linhas = [tuple(l) for l in self.c.fetchall()]
        self.c.execute("ROLLBACK TO SAVEPOINT papel")
        return linhas

    def test_so_entra_quem_e_o_dono_hoje(self) -> None:
        registo, segundo, terceiro = _hmac(), _hmac(), _hmac()
        loja = self._loja(registo)
        self.assertEqual(self._buscar(registo), [loja])
        for estado in ("pendente", "cancelada"):
            troca = self._troca(loja[1], segundo, estado=estado, cifra=b"\x01" if estado == "pendente" else None)
            self.assertEqual((self._buscar(registo), self._buscar(segundo)), ([loja], []), estado)
            self.c.execute("DELETE FROM platform.owner_phone_changes WHERE change_id = %s", (troca,))
        self._troca(loja[1], segundo, dias=9)
        self.assertEqual((self._buscar(registo), self._buscar(segundo)), ([], [loja]))
        self._troca(loja[1], terceiro, dias=2)
        self.assertEqual([self._buscar(t) for t in (registo, segundo, terceiro)], [[], [], [loja]])

    def test_o_mesmo_numero_em_duas_lojas_da_as_duas_e_um_registo_morto_nao_conta(self) -> None:
        numero = _hmac()
        propria, trocada = self._loja(numero), self._loja(_hmac())
        self._troca(trocada[1], numero)
        self.assertEqual(sorted(self._buscar(numero)), sorted([propria, trocada]))
        morta = self._loja(_hmac(), fase="abandonado")
        self._troca(morta[1], numero)
        self.assertEqual(sorted(self._buscar(numero)), sorted([propria, trocada]))

    def test_so_o_kamba_app_procura_e_a_variavel_fica_desligada(self) -> None:
        for papel in ("kamba_batch", "kamba_identity", "kamba_audit", "kamba_agr"):
            with self.subTest(papel=papel):
                self.c.execute("SAVEPOINT recusa")
                self.c.execute(f"SET LOCAL ROLE {papel}")
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.c, BUSCA, (_hmac(),))
                self.c.execute("ROLLBACK TO SAVEPOINT recusa")
        loja = self._loja(_hmac())
        self._troca(loja[1], _hmac())
        self.c.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.c, None)
        self.c.execute("SELECT set_config('app.registo_busca', 'on', true)")
        self.c.execute("SELECT count(change_id) FROM platform.owner_phone_changes")
        self.assertEqual(self.c.fetchone()[0], 0, "ligada a mao, a variavel nao abre as trocas de ninguem")
        self.c.execute(BUSCA, (_hmac(),))
        self.c.execute("SELECT current_setting('app.registo_busca', true)")
        self.assertEqual(self.c.fetchone()[0], "off")

    def test_o_codigo_anterior_cancela_sem_saber_do_numero_cifrado(self) -> None:
        """Numa instalacao os dois correm ao mesmo tempo: um `CHECK` sobre a coluna recusava-lhe o cancelamento."""
        _, tenant = self._loja(_hmac())
        troca = self._troca(tenant, _hmac(), estado="pendente")
        self.c.execute("SET LOCAL ROLE kamba_identity")
        factories.contexto(self.c, tenant)
        self.c.execute("UPDATE platform.owner_phone_changes SET estado = 'cancelada', decidido_at = now() WHERE change_id = %s", (troca,))
        self.assertEqual(self.c.rowcount, 1)


class TestDowngradeDaEntradaDoDonoNovo(ComBase):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta."""

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _objectos(self) -> tuple[int, ...]:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            conta = []
            for sql in (
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'owner_phone_changes' AND column_name = 'telefone_enc'",
                "SELECT count(*) FROM pg_proc WHERE proname = 'registo_casos_do_dono'",
                "SELECT count(*) FROM pg_policies WHERE tablename = 'owner_phone_changes' AND policyname = 'registo_busca'",
                "SELECT count(*) FROM pg_indexes WHERE indexname IN ('owner_phone_changes_feitas_idx', 'owner_phone_changes_telefone_idx')",
                "SELECT count(*) FROM information_schema.column_privileges WHERE table_name = 'owner_phone_changes' AND grantee = 'kamba_app' AND privilege_type = 'SELECT'",
                "SELECT count(*) FROM information_schema.columns WHERE table_name = 'onboarding_otp' AND column_name = 'destinos'",
            ):
                c.execute(sql)
                conta.append(int(c.fetchone()[0]))
            return tuple(conta)
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        self.assertEqual(self._objectos(), (1, 1, 1, 2, 6, 1))
        achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
        assert achado is not None
        alembic_ok("downgrade", achado.group(1))
        try:
            self.assertEqual(self._objectos(), (0, 0, 0, 0, 0, 0))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._objectos(), (1, 1, 1, 2, 6, 1))


if __name__ == "__main__":
    unittest.main()
