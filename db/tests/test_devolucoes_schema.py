"""A revisao das devolucoes e do extracto contra a base (KAM-404).

O que so uma base prova:

1. **A decisao**: uma final por caso, um `falhou` nao fecha a porta a outra, e cada uma
   deixa a sua linha no `audit_log`.
2. **O fecho**: so o PAY fecha, so com a decisao do dono escrita, e repetir nao muda nada.
3. **A entrada**: a mesma linha do extracto nao entra duas vezes, a referencia nao aceita o
   nome de quem transferiu, e o que o banco disse nao se altera.
4. **A associacao**: um pagamento por encomenda, com desfazer antes de trocar, e auditada.
5. **O `downgrade`** recusa com decisoes ou entradas, e sem elas desce e volta.
"""

from __future__ import annotations

import threading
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
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
    sqlstate,
)

RAIZ = Path(__file__).resolve().parents[2]
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_devolucoes_e_extracto.py"))
#: A de baixo, lida da propria revisao: outra que entre antes desta muda-a.
ANTERIOR = next(
    linha.split('"')[1] for linha in REVISAO.read_text(encoding="utf-8").splitlines() if linha.startswith("down_revision")
)
DECISOES, ENTRADAS = "platform.refund_decisions", "platform.bank_entries"

DECIDIR = (
    f"INSERT INTO {DECISOES} (tenant_id, refund_case_id, desfecho, motivo_da_falha, prova_ref, actor_type, actor_id) "
    "VALUES (%s, %s, %s, %s, %s, 'owner', 'dono-1') RETURNING id::text"
)
ENTRAR = (
    f"INSERT INTO {ENTRADAS} (tenant_id, data_movimento, valor_minor, referencia, ordem, origem, actor_type, actor_id) "
    "VALUES (%s, '2026-12-24', %s, %s, %s, 'extracto', 'owner', 'dono-1') RETURNING id::text"
)
ASSOCIAR = (
    f"UPDATE {ENTRADAS} SET estado = %s, order_id = %s, pedido_evento_id = %s, abriu_caso = %s, "
    "actor_type = 'owner', actor_id = 'dono-2' WHERE id = %s"
)
FECHAR = "SELECT platform.fechar_caso_de_reembolso(%s, %s)"


def encomenda(cursor, tenant: str) -> str:
    cursor.execute(
        "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
        "VALUES (%s, %s, %s, 500000, '[]'::jsonb) RETURNING id::text",
        (tenant, factories.contacto(cursor, tenant), uuid.uuid4().hex),
    )
    return cursor.fetchone()[0]


def caso(cursor, tenant: str) -> str:
    cursor.execute(
        "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
        "VALUES (%s, %s, 'pagamento_duplicado', 500000, 'aberto', gen_random_uuid()) RETURNING id::text",
        (tenant, encomenda(cursor, tenant)),
    )
    return cursor.fetchone()[0]


def decidir(cursor, tenant: str, caso_id: str, desfecho: str = "reembolsado", falha: str | None = None,
            prova: str | None = None) -> str:
    cursor.execute(DECIDIR, (tenant, caso_id, desfecho, falha, prova))
    return cursor.fetchone()[0]


def entrada(cursor, tenant: str, valor: int = 500000, referencia: str = "TRF1", ordem: int = 1) -> str:
    cursor.execute(ENTRAR, (tenant, valor, referencia, ordem))
    return cursor.fetchone()[0]


class TestDevolucoes(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant, self.outra = factories.tenant(self.admin), factories.tenant(self.admin)

    def _como(self, papel: str, tenant: str | None) -> None:
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.admin, tenant)

    def _de_volta(self) -> None:
        self.admin.execute("RESET ROLE")
        self.admin.execute("RELEASE SAVEPOINT papel")

    def _auditadas(self, accao: str) -> list[tuple]:
        self.admin.execute(
            "SELECT actor_id, entity, entity_id FROM platform.audit_log WHERE tenant_id = %s AND action = %s ORDER BY id",
            (self.tenant, accao))
        return [tuple(l) for l in self.admin.fetchall()]

    def _caso(self, caso_id: str) -> tuple:
        self.admin.execute(
            "SELECT estado, prova_ref, fechado_at IS NOT NULL FROM platform.refund_cases WHERE id = %s", (caso_id,))
        return tuple(self.admin.fetchone())

    # ------------------------------------------------------------ a decisao

    def test_uma_que_falhou_deixa_decidir_e_a_final_e_uma(self) -> None:
        ident = caso(self.admin, self.tenant)
        self._como("kamba_app", self.tenant)
        decidir(self.admin, self.tenant, ident, "falhou", "conta_errada")
        decidir(self.admin, self.tenant, ident, "falhou", "recusado_pelo_banco")
        decidir(self.admin, self.tenant, ident, "reembolsado", prova="TRF-99")
        for desfecho in ("reembolsado", "credito", "engano"):
            with self.subTest(desfecho=desfecho):
                self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, DECIDIR, (self.tenant, ident, desfecho, None, None))
        self._de_volta()
        self.assertEqual(self._auditadas("refund.decide"), [("dono-1", "refund_cases", ident)] * 3)

    def test_a_forma_da_decisao(self) -> None:
        ident = caso(self.admin, self.tenant)
        for nome, valores in {
            "falhou sem motivo": ("falhou", None, None),
            "motivo sem falha": ("credito", "outro", None),
            "prova sem devolucao": ("credito", None, "TRF1"),
            "prova com um nome": ("reembolsado", None, "MARIA JOAO"),
            "desfecho de fora": ("pago", None, None),
            "motivo de fora": ("falhou", "nao sei", None),
        }.items():
            with self.subTest(caso=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, DECIDIR, (self.tenant, ident, *valores))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, DECIDIR, (self.outra, ident, "credito", None, None))

    def test_a_decisao_nao_se_altera_nem_se_apaga(self) -> None:
        ident = caso(self.admin, self.tenant)
        self._como("kamba_app", self.tenant)
        decidir(self.admin, self.tenant, ident)
        for sql in (f"UPDATE {DECISOES} SET desfecho = 'credito'", f"DELETE FROM {DECISOES}", f"DELETE FROM {ENTRADAS}"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self._de_volta()

    # ------------------------------------------------------------ o fecho

    def test_o_pay_fecha_com_a_decisao_do_dono_e_repetir_nao_muda_nada(self) -> None:
        for desfecho, prova, estado in (("reembolsado", "TRF-1", "concluido"), ("credito", None, "concluido"),
                                        ("engano", None, "recusado")):
            with self.subTest(desfecho=desfecho):
                ident = caso(self.admin, self.tenant)
                decidir(self.admin, self.tenant, ident, desfecho, prova=prova)
                self._como("kamba_pay", self.tenant)
                self.admin.execute(FECHAR, (self.tenant, ident))
                self.assertTrue(self.admin.fetchone()[0])
                self.admin.execute(FECHAR, (self.tenant, ident))
                self.assertFalse(self.admin.fetchone()[0])
                self._de_volta()
                self.assertEqual(self._caso(ident), (estado, prova, True))

    def test_sem_decisao_final_a_porta_recusa(self) -> None:
        ident = caso(self.admin, self.tenant)
        decidir(self.admin, self.tenant, ident, "falhou", "outro")
        self._como("kamba_pay", self.tenant)
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, FECHAR, (self.tenant, ident))
        self._de_volta()
        self.assertEqual(self._caso(ident), ("aberto", None, False))

    def test_um_caso_ja_fechado_de_outra_maneira_nao_se_reescreve(self) -> None:
        ident = caso(self.admin, self.tenant)
        self.admin.execute("UPDATE platform.refund_cases SET estado = 'recusado', fechado_at = now() WHERE id = %s", (ident,))
        decidir(self.admin, self.tenant, ident)
        self._como("kamba_pay", self.tenant)
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, FECHAR, (self.tenant, ident))
        self._de_volta()

    def test_so_o_pay_fecha(self) -> None:
        ident = caso(self.admin, self.tenant)
        decidir(self.admin, self.tenant, ident)
        for papel in ("kamba_app", "kamba_batch", "kamba_pay_encomendas"):
            with self.subTest(papel=papel):
                self._como(papel, self.tenant)
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, FECHAR, (self.tenant, ident))
                self._de_volta()

    def test_o_pay_nao_fecha_o_caso_de_outra_loja(self) -> None:
        ident = caso(self.admin, self.tenant)
        decidir(self.admin, self.tenant, ident)
        self._como("kamba_pay", self.outra)
        for tenant in (self.tenant, self.outra):
            with self.subTest(tenant=tenant):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, FECHAR, (tenant, ident))
        self._de_volta()

    # ------------------------------------------------------------ a entrada

    def test_a_mesma_linha_duas_vezes_e_a_mesma_entrada(self) -> None:
        entrada(self.admin, self.tenant)
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, ENTRAR, (self.tenant, 500000, "TRF1", 1))
        entrada(self.admin, self.tenant, ordem=2)
        entrada(self.admin, self.outra)

    def test_a_entrada_nao_aceita_um_nome_nem_um_valor_impossivel(self) -> None:
        for referencia in ("MARIA JOAO", "trf1", "José", "A" * 41, "a@b.ao", "TRF1\n"):
            with self.subTest(referencia=referencia):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENTRAR, (self.tenant, 1, referencia, 1))
        for valor in (0, -1, 9007199254740992):
            with self.subTest(valor=valor):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENTRAR, (self.tenant, valor, "", 1))

    def test_o_que_o_banco_disse_nao_se_altera(self) -> None:
        entrada(self.admin, self.tenant)
        self._como("kamba_app", self.tenant)
        for coluna in ("valor_minor = 1", "referencia = 'X'", "data_movimento = now()", "versao = 9", "tenant_id = tenant_id"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {ENTRADAS} SET {coluna}")
        self._de_volta()

    # ------------------------------------------------------------ a associacao

    def test_um_pagamento_por_encomenda_e_desfaz_se_antes_de_trocar(self) -> None:
        paga, outra = encomenda(self.admin, self.tenant), encomenda(self.admin, self.tenant)
        a, b = entrada(self.admin, self.tenant), entrada(self.admin, self.tenant, referencia="TRF2")
        self._como("kamba_app", self.tenant)
        self.admin.execute(ASSOCIAR, ("pagamento", paga, None, False, a))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, ASSOCIAR, ("pagamento", paga, None, False, b))
        # Trocar de encomenda num passo escondia a primeira associacao.
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ASSOCIAR, ("pagamento", outra, None, False, a))
        self.admin.execute(ASSOCIAR, ("por_associar", None, None, False, a))
        self.admin.execute(ASSOCIAR, ("pagamento", outra, None, False, a))
        self.admin.execute(f"SELECT versao FROM {ENTRADAS} WHERE id = %s", (a,))
        self.assertEqual(self.admin.fetchone()[0], 4)
        self._de_volta()
        self.assertEqual(self._auditadas("bank_entry.settle"),
                         [("dono-2", "bank_entries", f"{a}:{n}") for n in (2, 3, 4)])

    def test_a_forma_da_associacao(self) -> None:
        paga, alheia = encomenda(self.admin, self.tenant), encomenda(self.admin, self.outra)
        ident, pedido = entrada(self.admin, self.tenant), str(uuid.uuid4())
        for nome, valores in {
            "pagamento sem encomenda": ("pagamento", None, None, False),
            "excedente sem pedido": ("excedente", paga, None, False),
            "fora com encomenda": ("fora", paga, None, False),
            "fora com pedido": ("fora", None, pedido, False),
            "abriu um caso sem o pedir": ("pagamento", paga, None, True),
        }.items():
            with self.subTest(caso=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ASSOCIAR, (*valores, ident))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, ASSOCIAR, ("pagamento", alheia, None, False, ident))
        # Uma transferencia maior do que o total paga a encomenda e pede a diferenca de volta.
        self.admin.execute(ASSOCIAR, ("pagamento", paga, pedido, True, ident))
        segunda = entrada(self.admin, self.tenant, referencia="TRF2")
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, ASSOCIAR, ("excedente", paga, pedido, False, segunda))

    def test_o_motor_de_anomalias_so_conta_a_resposta_a_um_duplicado(self) -> None:
        """Um caso recusado, ou que uma entrada do extracto abriu, e de outro dinheiro."""
        fonte = (RAIZ / "packages/core-ts/src/pagamentos/anomalias.ts").read_text(encoding="utf-8")
        consulta = fonte.split("export const SQL_ANOMALIAS_REEMBOLSOS = `")[1].split("`;")[0]
        paga = encomenda(self.admin, self.tenant)
        factories.confianca(self.admin, self.tenant)
        self.admin.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo') RETURNING id", (self.tenant,))
        self.admin.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, amount_minor, "
            " valid_until) VALUES (%s, %s, %s, 'manual', 'manual', 500000, now() + interval '1 day')",
            (self.tenant, paga, self.admin.fetchone()[0]))
        ids = {}
        for nome, estado in (("resposta", "aberto"), ("recusado", "recusado"), ("do extracto", "aberto")):
            pedido = str(uuid.uuid4())
            self.admin.execute(
                "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id, "
                " fechado_at) VALUES (%s, %s, 'pagamento_duplicado', 500000, %s, %s, "
                " CASE WHEN %s = 'recusado' THEN now() END) RETURNING id::text", (self.tenant, paga, estado, pedido, estado))
            ids[nome] = self.admin.fetchone()[0]
        self.admin.execute(ASSOCIAR, ("excedente", paga, pedido, True, entrada(self.admin, self.tenant)))
        self.admin.execute(consulta.replace("$1", "now() - interval '1 hour'").replace("$2", f"'{self.tenant}'"))
        self.assertEqual([str(l[0]) for l in self.admin.fetchall() if str(l[1]) == self.tenant], [ids["resposta"]])

    def test_o_pagamento_depois_do_cancelamento_tem_o_caso_dele_e_a_parte_nao(self) -> None:
        """KAM-554: o sinal dizia que faltava abrir a devolucao, e ela ja estava aberta."""
        fonte = (RAIZ / "packages/core-ts/src/pagamentos/anomalias.ts").read_text(encoding="utf-8")
        consulta = fonte.split("export const SQL_ANOMALIAS_REEMBOLSOS = `")[1].split("`;")[0]
        factories.confianca(self.admin, self.tenant)
        self.admin.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo') RETURNING id", (self.tenant,))
        conta, ids = self.admin.fetchone()[0], {}
        passos = {"cancelada": ("referencia_emitida", "cobranca_cancelada"),
                  "paga": ("referencia_emitida", "pagamento_confirmado"), "viva": ()}
        # A cobranca a que a loja recebeu so uma parte nao se anula, e o caso dela e de outro dinheiro.
        for estado in ("cancelada", "paga", "viva"):
            pedido = encomenda(self.admin, self.tenant)
            self.admin.execute(
                "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, amount_minor, "
                " valid_until) VALUES (%s, %s, %s, 'manual', 'manual', 500000, now() + interval '1 day') RETURNING id",
                (self.tenant, pedido, conta))
            cobranca = self.admin.fetchone()[0]
            self.admin.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            for facto in passos[estado]:
                self.admin.execute(
                    "SELECT estado_novo FROM platform.append_payment_event(p_charge_id => %s, p_tipo_evento => %s, "
                    "p_account_id => %s, p_valor_minor => 500000, p_authn_method => %s, p_authn_ok => true, "
                    "p_decisao => %s, p_motivo => NULL, p_actor_kind => 'sistema')",
                    (cobranca, facto, conta, *(("consulta", "aceite") if facto == "pagamento_confirmado"
                                               else ("sistema", "informativo"))))
            self.admin.execute(
                "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
                "VALUES (%s, %s, 'pagamento_apos_cancelamento', 500000, 'aberto', %s) RETURNING id::text",
                (self.tenant, pedido, str(uuid.uuid4())))
            ids[estado] = self.admin.fetchone()[0]
        self.admin.execute(consulta.replace("$1", "now() - interval '1 hour'").replace("$2", f"'{self.tenant}'"))
        self.assertEqual({str(l[0]) for l in self.admin.fetchall()}, {ids["cancelada"], ids["paga"]})

    def test_cada_loja_ve_o_seu(self) -> None:
        ident = caso(self.admin, self.outra)
        decidir(self.admin, self.outra, ident)
        entrada(self.admin, self.outra)
        self._como("kamba_app", self.tenant)
        for tabela in (DECISOES, ENTRADAS):
            self.admin.execute(f"SELECT count(*) FROM {tabela}")
            self.assertEqual(self.admin.fetchone()[0], 0, tabela)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, ENTRAR, (self.outra, 1, "", 1))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, DECIDIR, (self.outra, ident, "credito", None, None))
        self._de_volta()

    def test_os_triggers_disparam_sempre(self) -> None:
        self.assertEqual(
            self.consultar("SELECT tgname::text, tgenabled::text FROM pg_trigger "
                           "WHERE tgrelid IN (%s::regclass, %s::regclass) AND NOT tgisinternal ORDER BY tgname",
                           (DECISOES, ENTRADAS)),
            [("bank_entries_auditada", "A"), ("bank_entries_guardada", "A"), ("refund_decisions_auditada", "A")])


class _ComLinhasGravadas(unittest.TestCase):
    """Para o que precisa de `COMMIT`. Escreve so o administrador, que nao se audita."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _ligar(self):
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        return conexao

    def setUp(self) -> None:
        conexao = self._ligar()
        self.tenant = factories.tenant(conexao.cursor())
        conexao.commit()
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            for tabela in ("bank_entries", "refund_decisions", "refund_cases", "orders_mirror", "contacts"):
                c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
                if c.fetchone()[0]:
                    c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))
            conexao.commit()
        finally:
            conexao.close()


class TestConcorrencia(_ComLinhasGravadas):
    def test_duas_decisoes_ao_mesmo_tempo_deixam_uma(self) -> None:
        primeira, segunda = self._ligar(), self._ligar()
        c1, c2 = primeira.cursor(), segunda.cursor()
        ident = caso(c1, self.tenant)
        primeira.commit()
        decidir(c1, self.tenant, ident, "reembolsado")
        resultado: list[str | None] = []

        def escrever() -> None:
            try:
                decidir(c2, self.tenant, ident, "credito")
                resultado.append(None)
            except Exception as erro:  # noqa: BLE001 — o codigo confere-se abaixo
                resultado.append(sqlstate(erro))

        corrida = threading.Thread(target=escrever)
        corrida.start()
        corrida.join(0.5)
        self.assertTrue(corrida.is_alive(), "a segunda devia esperar pela primeira")
        primeira.commit()
        corrida.join(10)
        self.assertEqual(resultado, [VIOLACAO_DE_UNICIDADE])


class TestDowngradeDasDevolucoes(_ComLinhasGravadas):
    def test_com_linhas_recusa_e_sem_elas_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        for tabela in ("bank_entries", "refund_decisions"):
            with self.subTest(tabela=tabela):
                if tabela == "bank_entries":
                    entrada(c, self.tenant)
                else:
                    decidir(c, self.tenant, caso(c, self.tenant))
                conexao.commit()
                resultado = alembic("downgrade", ANTERIOR)
                self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
                self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
                # As revisoes acima desta desceram antes de ela recusar: a tabela continua ca.
                alembic_ok("upgrade", "head")
                c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
                self.assertTrue(c.fetchone()[0])
                conexao.commit()
                c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
                conexao.commit()
        alembic_ok("downgrade", ANTERIOR)
        try:
            c.execute("SELECT to_regclass(%s) IS NULL, to_regclass(%s) IS NULL, "
                      "to_regproc('platform.fechar_caso_de_reembolso') IS NULL", (DECISOES, ENTRADAS))
            self.assertEqual(tuple(c.fetchone()), (True, True, True))
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
