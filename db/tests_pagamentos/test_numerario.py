"""O dono recebe o dinheiro: a `numerario_receber` da revisao `0117` (KAM-401).

**Nenhum ensaio confirma uma cobranca com numerario por concluir**, a nao ser o do
`downgrade`, que a conclui: as cobrancas ficam na base (o *ledger* nao se apaga), e a
guarda da revisao recusava descer nos ensaios seguintes.

| Propriedade | O que se mede |
|---|---|
| nao ha «paguei» | o dono confirma uma `emitida`, e nenhuma `declaracao_cliente` se inventa |
| as portas sao as da `0032` | M-1, M-4, M-3 e M-5, uma a uma |
| um engano nao move nada | valor errado deixa a cobranca como estava, com rasto |
| dinheiro por concluir nao se perde | a que espera a segunda aprovacao sai de `emitida` |
| um recebimento, um pagamento | a segunda confirmacao recusa, tambem em simultaneo |
| so numerario | uma transferencia nao se confirma sem declaracao |
"""

from __future__ import annotations

import threading
import uuid

from tests.base import alembic
from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import TECTO_DA_DUPLA, ComConfirmacaoManual

ACIMA_DA_DUPLA = TECTO_DA_DUPLA + 100


class ComNumerario(ComConfirmacaoManual):
    def setUp(self) -> None:
        super().setUp()
        self.numerario, self.comprador = self.em_numerario()

    def em_numerario(self, valor: int = VALOR) -> tuple[str, str]:
        """Uma cobranca `cod` emitida, e o contacto de quem comprou."""
        encomenda = self.criar_encomenda(self.tenant, total_minor=valor)
        cobranca = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="cod",
            order_id=encomenda, amount_minor=valor,
        )
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", (encomenda,)
        )
        return cobranca, self.semente.fetchone()[0]

    def receber(self, cobranca: str, actor: str | None, valor: int | None, msg: str | None = None, cursor=None):
        cursor = cursor or self.cursor
        cursor.execute(
            "SELECT estado_novo, decisao, motivo, repetida, sinal_id FROM platform.numerario_receber("
            "p_charge_id => %s, p_actor_contact_id => %s, p_canal_msg_id => %s, "
            "p_valor_declarado_minor => %s)",
            (cobranca, actor, msg or f"r:{uuid.uuid4().hex}", valor),
        )
        return tuple(cursor.fetchone())

    def recusa(self, *argumentos, **opcoes) -> str:
        """A excepcao da base, num ponto de retorno: o cursor continua a servir."""
        self.cursor.execute("SAVEPOINT recusa")
        with self.assertRaises(Exception) as recusada:
            self.receber(*argumentos, **opcoes)
        self.cursor.execute("ROLLBACK TO SAVEPOINT recusa")
        return str(recusada.exception)

    def eventos(self, cobranca: str) -> list[str]:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "SELECT tipo_evento FROM platform.payment_events WHERE charge_id = %s ORDER BY id", (cobranca,)
        )
        return [linha[0] for linha in self.semente.fetchall()]


class TestORecebimento(ComNumerario):
    def test_o_dono_confirma_sem_o_cliente_dizer_nada(self) -> None:
        self.assertEqual(
            self.receber(self.numerario, self.dono, VALOR)[:4], ("paga", "confirma", None, False)
        )
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tipo = 'payment.manual_confirmed' "
            "AND tenant_id = %s", (self.tenant,)
        )
        self.assertEqual(self.cursor.fetchone()[0], 1, "um pagamento, um evento, na mesma transaccao")
        self.assertEqual(
            self.eventos(self.numerario)[-2:], ["confirmacao_manual_registada", "pagamento_confirmado"]
        )
        self.assertEqual(self.fases(self.numerario), [("confirmacao", True, None, VALOR)])

    def test_tambem_depois_de_o_cliente_dizer_paguei(self) -> None:
        self.declarar(self.numerario, self.comprador, "paguei")
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[:2], ("paga", "confirma"))

    def test_o_valor_errado_nao_move_a_cobranca_e_a_segunda_mensagem_confirma(self) -> None:
        for valor in (VALOR - 1, VALOR + 1, 0):
            with self.subTest(valor=valor):
                self.assertEqual(
                    self.receber(self.numerario, self.dono, valor)[:3],
                    ("emitida", "rejeita", "valor_nao_bate"),
                )
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[:2], ("paga", "confirma"))

    def test_o_valor_errado_depois_do_paguei_nao_pede_outro_paguei(self) -> None:
        self.declarar(self.numerario, self.comprador, "paguei")
        self.assertEqual(
            self.receber(self.numerario, self.dono, VALOR - 1)[:3],
            ("pendente_confirmacao", "rejeita", "valor_nao_bate"),
        )
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[0], "paga")

    def test_a_mesma_mensagem_devolve_a_decisao_gravada(self) -> None:
        self.receber(self.numerario, self.dono, VALOR - 1, "m1")
        self.assertEqual(
            self.receber(self.numerario, self.dono, VALOR, "m1")[:4],
            ("emitida", "rejeita", "valor_nao_bate", True),
        )
        self.receber(self.numerario, self.dono, VALOR, "m2")
        self.assertEqual(
            self.receber(self.numerario, self.dono, VALOR, "m2")[:4], ("paga", "confirma", None, True)
        )

    def test_a_mensagem_do_cliente_nao_serve_de_confirmacao(self) -> None:
        self.declarar(self.numerario, self.comprador, "paguei")
        self.assertIn("nao e uma confirmacao", self.recusa(self.numerario, self.dono, VALOR, "paguei"))

    def test_sem_actor_ou_sem_valor_recusa(self) -> None:
        self.assertIn("acto humano", self.recusa(self.numerario, None, VALOR))
        self.assertIn("acto humano", self.recusa(self.numerario, self.dono, None))


class TestQuemConfirma(ComNumerario):
    def test_o_cliente_da_encomenda_nunca_confirma_nem_na_tabela(self) -> None:
        self.assertEqual(
            self.receber(self.numerario, self.comprador, VALOR)[:3],
            ("emitida", "rejeita", "cliente_nao_confirma"),
        )
        self.criar_confirmador(self.tenant, self.comprador, papel="dono")
        self.assertEqual(self.receber(self.numerario, self.comprador, VALOR)[2], "cliente_nao_confirma")

    def test_quem_declarou_o_pagamento_tambem_nao(self) -> None:
        self.declarar(self.numerario, self.dono, "paguei por outro")
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[2], "cliente_nao_confirma")

    def test_quem_nao_esta_na_tabela_ou_esta_desactivado_nao_confirma(self) -> None:
        self.assertEqual(self.receber(self.numerario, self.cliente, VALOR)[2], "sem_confirmador")
        self.semente.execute(
            "UPDATE platform.payment_confirmers SET ativo = false WHERE contact_id = %s", (self.dono,)
        )
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[:3], ("emitida", "rejeita", "sem_confirmador"))

    def test_a_loja_do_lado_nao_ve_a_cobranca(self) -> None:
        outra = self.criar_tenant()
        cursor = self.cursor_papel("app", outra)
        with self.assertRaises(Exception) as recusada:
            self.receber(self.numerario, self.dono, VALOR, cursor=cursor)
        self.assertIn("nao existe ou nao e visivel", str(recusada.exception))


class TestASegundaAprovacao(ComNumerario):
    def test_acima_do_limiar_sao_precisas_duas_pessoas(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.assertEqual(
            self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[:2],
            ("pendente_confirmacao", "exige_segunda"),
        )
        # O mesmo dono outra vez nao fecha, e nao desfaz a aprovacao que ja deu.
        self.assertEqual(
            self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[:3],
            ("pendente_confirmacao", "rejeita", "mesmo_confirmador"),
        )
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)
        # Na mesma transaccao o `criado_at` e igual, e a ordem do `fases` nao diz nada.
        self.assertEqual(
            sorted(f[0] for f in self.fases(cobranca)), ["confirmacao", "rejeicao", "segunda_aprovacao"]
        )

    def test_a_segunda_tem_de_poder_aprovar(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        terceiro = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, terceiro, papel="funcionario")
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.assertEqual(self.receber(cobranca, terceiro, ACIMA_DA_DUPLA)[2], "sem_segunda_aprovacao")

    def test_a_omissao_do_dono_fecha_a_ronda(self) -> None:
        cobranca, comprador = self.em_numerario(ACIMA_DA_DUPLA)
        self.declarar(cobranca, comprador, "paguei")
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.assertEqual(self.expirar(cobranca, 0)[0][2], "emitida")
        # A assinatura da ronda fechada nao conta, e a primeira da nova e do dono (KAM-497).
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[1:3], ("rejeita", "sem_confirmador"))
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1], "exige_segunda")

    def test_sem_limiar_declarado_pede_a_segunda(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=None)
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[1], "exige_segunda")


class TestOsLimites(ComNumerario):
    def concluir(self, cobranca: str, **limites: int) -> None:
        """Com o limite levantado, o dono volta a escrever e conclui.

        O `em_numerario` grava: uma retida deixada na base prendia a descida da 0117 nos
        ensaios que descem as revisoes, a seguir a este.
        """
        self.confirmar(self.cursor, self.tenant)
        self.dar_limites(self.tenant, **limites)
        self.assertEqual(self.receber(cobranca, self.dono, VALOR)[0], "paga")
        self.confirmar(self.cursor, self.tenant)

    def test_o_tecto_do_dia_retem_e_a_cobranca_deixa_de_expirar(self) -> None:
        for tecto in (VALOR - 1, None):
            with self.subTest(tecto=tecto):
                self.dar_limites(self.tenant, manual_daily_max_minor=tecto)
                cobranca, comprador = self.em_numerario()
                estado, decisao, motivo, _repetida, sinal = self.receber(cobranca, self.dono, VALOR)
                self.assertEqual((estado, decisao, motivo), ("pendente_confirmacao", "retem", "limite_diario"))
                self.cursor.execute(
                    "SELECT regra, contact_id::text FROM platform.fraud_signals WHERE id = %s", (sinal,)
                )
                self.assertEqual(tuple(self.cursor.fetchone()), ("manual_limite_diario", comprador))
                self.concluir(cobranca, manual_daily_max_minor=VALOR * 10)

    def test_as_confirmacoes_sem_declaracao_contam_por_contacto(self) -> None:
        self.dar_limites(self.tenant, manual_max_por_contacto_24h=1)
        self.receber(self.numerario, self.dono, VALOR)
        segunda, _ = self.em_numerario()
        self.semente.execute(
            "UPDATE platform.orders_mirror SET contact_id = %s WHERE id = "
            "(SELECT order_id FROM platform.payment_charges WHERE id = %s)", (self.comprador, segunda)
        )
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(
            self.receber(segunda, self.dono, VALOR)[:3],
            ("pendente_confirmacao", "retem", "limite_por_contacto"),
        )
        # Outro cliente nao paga pelo primeiro.
        terceira, _ = self.em_numerario()
        self.assertEqual(self.receber(terceira, self.dono, VALOR)[1], "confirma")
        self.concluir(segunda, manual_max_por_contacto_24h=10)


class TestOQueNaoSeConfirma(ComNumerario):
    def test_uma_transferencia_nao_se_confirma_por_aqui(self) -> None:
        self.assertIn("nao e em numerario", self.recusa(self.cobranca, self.dono, VALOR))

    def test_uma_expirada_recusa(self) -> None:
        self.cursor.execute(
            "SELECT estado_novo FROM platform.append_payment_event("
            "p_charge_id => %s, p_tipo_evento => 'cobranca_expirada', p_account_id => %s, "
            "p_valor_minor => %s, p_authn_method => 'sistema', p_authn_ok => true, "
            "p_decisao => 'informativo', p_motivo => NULL, p_actor_kind => 'sistema')",
            (self.numerario, self.conta, VALOR),
        )
        self.assertEqual(self.cursor.fetchone()[0], "expirada")
        self.assertIn("ja nao espera pagamento", self.recusa(self.numerario, self.dono, VALOR))

    def test_dinheiro_recebido_por_concluir_nao_expira(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        with self.assertRaises(Exception):
            self.cursor.execute(
                "SELECT estado_novo FROM platform.append_payment_event("
                "p_charge_id => %s, p_tipo_evento => 'cobranca_expirada', p_account_id => %s, "
                "p_valor_minor => %s, p_authn_method => 'sistema', p_authn_ok => true, "
                "p_decisao => 'informativo', p_motivo => NULL, p_actor_kind => 'sistema')",
                (cobranca, self.conta, ACIMA_DA_DUPLA),
            )

    def test_a_segunda_confirmacao_do_mesmo_dinheiro_recusa(self) -> None:
        self.receber(self.numerario, self.dono, VALOR)
        self.assertIn("ja nao espera pagamento", self.recusa(self.numerario, self.segundo, VALOR))

    def test_duas_em_simultaneo_dao_um_pagamento(self) -> None:
        """A primeira tranca a cobranca, e a segunda espera por ela e recusa."""
        self.confirmar(self.cursor, self.tenant)
        self.receber(self.numerario, self.dono, VALOR)
        desfecho: list[object] = []
        outra = self.ligar("app")
        segunda = outra.cursor()
        segunda.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        segunda.execute("SELECT pg_backend_pid()")
        (pid,) = segunda.fetchone()

        def correr() -> None:
            try:
                desfecho.append(self.receber(self.numerario, self.segundo, VALOR, cursor=segunda))
            except Exception as erro:  # noqa: BLE001 — o desfecho e o que se mede
                desfecho.append(erro)

        fio = threading.Thread(target=correr)
        fio.start()
        for _ in range(200):
            self.semente.execute("SELECT cardinality(pg_blocking_pids(%s))", (pid,))
            if self.semente.fetchone()[0]:
                break
            threading.Event().wait(0.02)
        else:
            self.fail("a segunda nao chegou a esperar pela tranca")
        self.confirmar(self.cursor, self.tenant)
        fio.join(10)
        outra.rollback()
        self.assertIn("ja nao espera pagamento", str(desfecho[0]))
        self.assertEqual(self.eventos(self.numerario).count("pagamento_confirmado"), 1)


class TestOPrivilegio(ComNumerario):
    def test_so_o_papel_da_aplicacao_a_chama(self) -> None:
        self.semente.execute(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'kamba\\_%%' AND NOT rolsuper "
            "AND rolname <> 'kamba_migrator' "
            "AND has_function_privilege(rolname, "
            "'platform.numerario_receber(uuid, uuid, text, bigint)', 'EXECUTE')"
        )
        self.assertEqual([linha[0] for linha in self.semente.fetchall()], ["kamba_app"])

    def test_o_downgrade_recusa_com_dinheiro_por_concluir(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        saida = alembic("downgrade", "0115")
        self.assertNotEqual(saida.returncode, 0)
        self.assertIn("por concluir", saida.stdout + saida.stderr)
        # As revisoes acima da que recusa ja desceram: a limpeza le tabelas delas.
        saida = alembic("upgrade", "head")
        self.assertEqual(saida.returncode, 0, saida.stdout + saida.stderr)
        # Concluida, a guarda ja nao prende as bases dos ensaios seguintes.
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[0], "paga")
        self.confirmar(self.cursor, self.tenant)
