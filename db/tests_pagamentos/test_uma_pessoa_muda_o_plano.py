"""O plano de uma loja, o nivel dela e o limite do dia, contra a base (KAM-439, `0228`).

O que sobe o nivel mede-se em `packages/core-ts/tests/confianca.test.ts`. Aqui, o que o plano muda: a consola e a funcao
da base, o menor dos dois limites na criacao e na cobranca, e a soma do dia a atravessar a mudanca.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import datetime
import sys
import uuid

from tests import factories
from tests.base import VIOLACAO_DE_CHECK, ConsultaDoTypeScript
from tests.portao import na_base, na_consola
from tests_pagamentos.base import PROVIDER, VALOR
from tests_pagamentos.manual_base import ComConfirmacaoManual
from tests_pagamentos.test_subscricao_e_billing import RAIZ

sys.path.insert(0, str(RAIZ / "tools"))

from kamba_yaml import load_file  # noqa: E402

MUDAR = "SELECT platform.loja_mudar_plano(%s, %s, %s, %s)"
MOTIVO = "a loja passou ao plano pago"
SQL_DO_TECTO = RAIZ / "services" / "com" / "src" / "orders" / "tecto.ts"
#: Kwanzas em centimos: os tres niveis, e o que cada plano deixa.
NIVEIS = {0: 5_000_000, 1: 15_000_000, 2: 50_000_000}


def _do_registo(plano: str) -> dict:
    [direitos] = load_file(RAIZ / "registry" / "plans.yaml")["plans"][plano]["entitlements"]
    assert direitos["modulo"] == "vendedor", direitos
    return dict(direitos["limites"])


class ComPlano(ComConfirmacaoManual):
    def setUp(self) -> None:
        super().setUp()
        # A base desta suite semeia os limites no modulo `pagamentos`; aqui sao os da loja, no `vendedor`.
        self.semente.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        self.semente.execute("UPDATE platform.tenants SET plano = 'free' WHERE id = %s", (self.tenant,))
        factories.entitlement(self.semente, self.tenant, modulo="vendedor", ativo=True,
                              limites=_do_registo("free") | {"prazo_reclamacao_dias": 7})
        self.confirmar(self.cursor, self.tenant)

    def mudar(self, plano: str, motivo: str | None = MOTIVO, quem: str | None = "ana", loja: str | None = None) -> str:
        return na_base(loja or self.tenant, MUDAR, loja or self.tenant, plano, motivo, quem)

    def estado(self) -> tuple[str, dict]:
        self.semente.execute(
            "SELECT t.plano, e.limites FROM platform.tenants t JOIN platform.entitlements e ON e.tenant_id = t.id "
            "WHERE t.id = %s AND e.modulo = 'vendedor'", (self.tenant,))
        plano, limites = self.semente.fetchone()
        return plano, dict(limites)

    def rasto(self) -> list[tuple]:
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log WHERE tenant_id = %s AND entity = 'tenants' "
            "AND action = 'price.update' ORDER BY id", (self.tenant,))
        return [tuple(x) for x in self.semente.fetchall()]


class TestMudarOPlano(ComPlano):
    def test_os_limites_sao_os_do_registo_e_o_que_e_da_loja_fica(self) -> None:
        for plano in ("vendedor", "free"):
            with self.subTest(plano=plano):
                self.assertEqual(self.mudar(plano), "plano_mudado")
                self.assertEqual(self.estado(), (plano, _do_registo(plano) | {"prazo_reclamacao_dias": 7}))
        self.assertEqual(self.rasto(), [("staff", "ana", "price.update", self.tenant)] * 2)

    def test_o_plano_pago_e_o_que_o_fundador_decidiu(self) -> None:
        pago = _do_registo("vendedor")
        self.assertEqual((pago["manual_max_minor"], pago["manual_daily_max_minor"]), (50_000_000, 200_000_000))

    def test_pela_consola_e_diz_quando_falta_a_segunda_pessoa(self) -> None:
        codigo, texto = na_consola("ana", f"plano {self.tenant} vendedor", MOTIVO)
        self.assertEqual((codigo, "mudado" in texto, "FALTA UMA SEGUNDA PESSOA" in texto), (0, True, False), texto)
        codigo, texto = na_consola("ana", f"plano {self.tenant} vendedor", MOTIVO)
        self.assertEqual((codigo, "ja esta nesse plano" in texto), (1, True), texto)
        self.assertEqual(self.mudar("free"), "plano_mudado")
        self.semente.execute("UPDATE platform.payment_confirmers SET ativo = false WHERE contact_id = %s", (self.segundo,))
        codigo, texto = na_consola("ana", f"plano {self.tenant} vendedor", MOTIVO)
        self.assertEqual((codigo, "FALTA UMA SEGUNDA PESSOA" in texto), (0, True), texto)
        codigo, texto = na_consola("ana", f"plano {self.tenant} ouro", MOTIVO)
        self.assertIn("os planos sao", texto)
        self.assertEqual(self.estado()[0], "vendedor")

    def test_o_que_se_recusa_nao_muda_nada(self) -> None:
        antes = self.estado()
        self.assertEqual(self.mudar("free"), "plano_ja_e_esse")
        self.assertEqual(self.mudar("ouro"), "plano_desconhecido")
        self.assertEqual(self.mudar("vendedor", loja=str(uuid.uuid4())), "plano_sem_loja")
        for motivo, quem in (("ok", "ana"), (None, "ana"), ("liguei ao 9 2 3 4 5 6 7 8 9", "ana"), (MOTIVO, None), (MOTIVO, "Ana Maria")):
            with self.subTest(motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                self.mudar("vendedor", motivo, quem)
        self.assertEqual((self.estado(), self.rasto()), (antes, []))

        self.semente.execute("UPDATE platform.entitlements SET ativo = false WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.mudar("vendedor"), "plano_sem_venda")
        self.semente.execute("UPDATE platform.entitlements SET ativo = true WHERE tenant_id = %s", (self.tenant,))
        self.semente.execute("UPDATE platform.tenants SET plano = 'catalogo' WHERE id = %s", (self.tenant,))
        self.assertEqual(self.mudar("vendedor"), "plano_de_outro_modulo")
        self.semente.execute("UPDATE platform.tenants SET plano = 'free', estado = 'encerrado' WHERE id = %s", (self.tenant,))
        self.assertEqual(self.mudar("vendedor"), "plano_sem_loja")
        self.assertEqual((self.estado(), self.rasto()), (antes, []))

    def test_quem_paga_mensalidade_nao_volta_ao_plano_gratuito(self) -> None:
        self.assertEqual(self.mudar("vendedor"), "plano_mudado")
        self.semente.execute("INSERT INTO platform.subscriptions (tenant_id, plano) VALUES (%s, 'vendedor')", (self.tenant,))
        self.addCleanup(self.semente.execute, "DELETE FROM platform.subscriptions WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.mudar("free"), "plano_com_mensalidade")
        self.assertEqual(self.estado()[0], "vendedor")
        self.semente.execute("UPDATE platform.subscriptions SET estado = 'cancelada' WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.mudar("free"), "plano_mudado")

    def test_a_loja_do_lado_nao_muda(self) -> None:
        vizinha = self.criar_tenant()
        factories.entitlement(self.semente, vizinha, modulo="vendedor", ativo=True, limites=_do_registo("free"))
        self.assertEqual(self.mudar("vendedor"), "plano_mudado")
        self.semente.execute("SELECT limites FROM platform.entitlements WHERE tenant_id = %s", (vizinha,))
        self.assertEqual(dict(self.semente.fetchone()[0]), _do_registo("free"))


class TestOMenorDosDois(ComPlano):
    """Criar e cobrar medem o mesmo: o menor entre o plano e o nivel."""

    def no_nivel(self, nivel: int) -> None:
        # Ao 2 so se chega com a visita confirmada (KAM-677).
        if nivel == 2:
            self.semente.execute(
                "INSERT INTO platform.store_visit (tenant_id, estado, visitada_em, morada, o_que_viu, registada_por, confirmada_por, "
                "confirmada_nota, confirmada_em) VALUES (%s, 'confirmada', '2027-01-01', 'Rua do Ensaio', 'loja aberta', 'ana', 'rui', "
                "'vi as fotografias', now())", (self.tenant,))
            # Uma loja no 2 recusa o `downgrade` da 0235, e os ensaios que descem a base sao de outros ficheiros.
            self.addCleanup(
                self.semente.execute, "UPDATE platform.trust_level SET nivel = 1, tecto_pedido_minor = %s, motivo = 'recalibracao' "
                "WHERE tenant_id = %s AND nivel = 2", (NIVEIS[1], self.tenant))
        self.semente.execute(
            "UPDATE platform.trust_level SET nivel = %s, tecto_pedido_minor = %s, motivo = 'historico_independente' WHERE tenant_id = %s",
            (nivel, NIVEIS[nivel], self.tenant))

    def cria(self, total: int) -> bool:
        """O que o `cabeNoTecto` pergunta, como `kamba_app`."""
        self.cursor.execute("SELECT platform.ten_tecto(%s, 'manual_max_minor')", (self.tenant,))
        if total > int(self.cursor.fetchone()[0]):
            return False
        q = ConsultaDoTypeScript("SQL_LIMITES_DA_CONFIANCA", SQL_DO_TECTO)
        self.cursor.execute(q.sql, q.args(self.tenant))
        linha = self.cursor.fetchone()
        return linha is not None and total <= int(linha[0])

    def cobranca_de(self, total: int) -> tuple[str, tuple]:
        return (
            "INSERT INTO platform.payment_charges (id, tenant_id, account_id, order_id, provider, metodo, referencia, amount_minor, valid_until) "
            "VALUES (%s, %s, %s, %s, 'manual', 'manual', %s, %s, %s)",
            (str(uuid.uuid4()), self.tenant, self.conta, self.criar_encomenda(self.tenant, total_minor=total), f"REF{uuid.uuid4().hex[:12]}",
             total, datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)))

    def test_no_plano_pago_vale_o_nivel_ao_centimo(self) -> None:
        self.assertEqual(self.mudar("vendedor"), "plano_mudado")
        for nivel, tecto in NIVEIS.items():
            with self.subTest(nivel=nivel):
                self.confirmar(self.cursor, self.tenant)
                self.no_nivel(nivel)
                self.assertEqual((self.cria(tecto), self.cria(tecto + 1)), (True, False))
                self.cursor.execute(*self.cobranca_de(tecto))
                self.assertEqual(self.cursor.rowcount, 1)
                self.assertErroSql(VIOLACAO_DE_CHECK, self.cursor, *self.cobranca_de(tecto + 1))

    def test_no_plano_gratuito_nenhum_nivel_passa_dos_50_000(self) -> None:
        for nivel in NIVEIS:
            with self.subTest(nivel=nivel):
                self.confirmar(self.cursor, self.tenant)
                self.no_nivel(nivel)
                self.assertEqual((self.cria(5_000_000), self.cria(5_000_001)), (True, False))


class TestABurlaNoPlanoPago(ComPlano):
    def test_a_regra_mede_o_que_a_loja_consegue_cobrar(self) -> None:
        """Uma loja nova no plano pago cobra ate 50 000 Kz: contra 500 000, a regra dos 80 % nunca acendia."""
        q = ConsultaDoTypeScript("SQL_TENANT_E_TECTO", RAIZ / "packages" / "core-ts" / "src" / "trust" / "sql.ts")

        def tecto() -> int:
            self.confirmar(self.cursor, self.tenant)
            self.cursor.execute(q.sql, q.args(self.tenant))
            return int(self.cursor.fetchone()[1])

        self.assertEqual(tecto(), 5_000_000)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.mudar("vendedor"), "plano_mudado")
        self.assertEqual(tecto(), 5_000_000)
        self.semente.execute("DELETE FROM platform.trust_level WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tecto(), 50_000_000)


class TestOLimiteDoDia(ComPlano):
    def somado(self) -> tuple[int, int]:
        self.confirmar(self.cursor, self.tenant)
        soma, tecto, *_ = self.janela(self.tenant, self.cliente)
        return int(soma), int(tecto)

    def test_o_plano_muda_a_meio_do_dia_e_o_que_ja_se_vendeu_conta(self) -> None:
        self.cobranca_paga()
        self.assertEqual(self.somado(), (VALOR, 20_000_000))
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.mudar("vendedor"), "plano_mudado")
        self.assertEqual(self.somado(), (VALOR, 200_000_000))

    def test_o_que_o_facilitador_confirma_nao_gasta_o_limite(self) -> None:
        conta = self.criar_conta(self.tenant)
        cobranca = self.criar_cobranca(self.tenant, conta, provider=PROVIDER, estado="paga")
        self.assertEqual(self.estado_da_cobranca(cobranca), "paga")
        self.assertEqual(self.somado()[0], 0)
        self.cobranca_paga()
        self.assertEqual(self.somado()[0], VALOR)
