"""O pagamento que nao fecha a primeira: a revisao dos pagamentos incompletos (KAM-403).

Uma classe por linha da ramificacao do ticket que se decide na base. A conversa esta nos
ensaios do AGR, e o relogio nos do `pay`.

**Nenhum ensaio deixa um pagamento parcial gravado**: o *ledger* nao se apaga, e a guarda do
`downgrade` recusava descer nos ensaios seguintes. O que grava conclui.
"""

from __future__ import annotations

import re
import threading
import uuid
from pathlib import Path

from tests.base import ConsultaDoTypeScript, alembic
from tests_pagamentos.base import VALOR
from tests_pagamentos.test_numerario import ACIMA_DA_DUPLA, ComNumerario

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_pagamentos_incompletos.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
PARTE = VALOR // 4
_COM = Path(__file__).resolve().parents[2] / "services" / "com" / "src"
SQL_LISTAR = ConsultaDoTypeScript("SQL_LISTAR", _COM / "orders" / "consultas.ts")
SQL_REFERENCIA = ConsultaDoTypeScript("SQL_REFERENCIA_DA_ENCOMENDA", _COM / "payments" / "referencia_ao_cliente.ts")
SQL_MEIO = ConsultaDoTypeScript("SQL_MEIO_DA_ENCOMENDA", _COM / "meios" / "mudanca.ts")
SQL_RECEBIDO = ConsultaDoTypeScript("SQL_PARTES_DA_EXPIRADA", _COM / "payments" / "efeito.ts")


class ComIncompletos(ComNumerario):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", (self.encomenda,)
        )
        (self.quem_comprou,) = self.semente.fetchone()

    def receber(self, cobranca, actor, valor, msg=None, cursor=None):
        """A `pagamento_manual_receber`, na mesma forma do `ComNumerario`."""
        cursor = cursor or self.cursor
        cursor.execute(
            "SELECT estado_novo, decisao, motivo, repetida, sinal_id "
            "FROM platform.pagamento_manual_receber("
            "p_charge_id => %s, p_actor_contact_id => %s, p_canal_msg_id => %s, "
            "p_valor_declarado_minor => %s)",
            (cobranca, actor, msg or f"r:{uuid.uuid4().hex}", valor),
        )
        return tuple(cursor.fetchone())

    def duas_vezes(self, cobranca: str, actor: str, valor: int) -> tuple:
        """O mesmo valor outra vez, noutra transaccao, que e como chegam duas mensagens."""
        primeira = self.receber(cobranca, actor, valor)
        self.assertEqual(primeira[1:3], ("rejeita", "valor_nao_bate"))
        self.confirmar(self.cursor, self.tenant)
        segunda = self.receber(cobranca, actor, valor)
        self.confirmar(self.cursor, self.tenant)
        return segunda

    def recusar(self, cobranca: str, actor: str | None, msg: str | None = None) -> tuple:
        self.cursor.execute(
            "SELECT recusada, repetida FROM platform.pagamento_manual_recusar("
            "p_charge_id => %s, p_actor_contact_id => %s, p_canal_msg_id => %s)",
            (cobranca, actor, msg or f"n:{uuid.uuid4().hex}"),
        )
        return tuple(self.cursor.fetchone())

    def ler(self, consulta: ConsultaDoTypeScript, *valores: object) -> list[dict]:
        self.cursor.execute(consulta.sql, consulta.args(self.tenant, *valores))
        colunas = [c[0] for c in self.cursor.description]
        return [dict(zip(colunas, linha)) for linha in self.cursor.fetchall()]

    def situacao(self, cobranca: str) -> tuple | None:
        self.cursor.execute(
            "SELECT situacao, recebido_minor, falta_minor FROM platform.cobranca_situacao(%s)", (cobranca,)
        )
        linha = self.cursor.fetchone()
        return None if linha is None else tuple(linha)

    def avisos(self, tipo: str = "payment.not_completed") -> list[dict]:
        self.cursor.execute(
            "SELECT envelope -> 'payload' FROM platform.events_outbox "
            "WHERE tenant_id = %s AND tipo = %s ORDER BY id", (self.tenant, tipo)
        )
        return [linha[0] for linha in self.cursor.fetchall()]

    def envelhecer(self, cobranca: str, horas: int) -> None:
        """Passa as fases desta cobranca para tras: o relogio da base nao se mexe."""
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = criado_at - make_interval(hours => %s) "
            "WHERE charge_id = %s", (horas, cobranca)
        )

    def expirar_a_cobranca(self, cobranca: str, ha: str = "1 hour") -> None:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.payment_charges SET valid_until = now() - %s::interval WHERE id = %s", (ha, cobranca)
        )
        self.cursor.execute(
            "SELECT estado_novo FROM platform.append_payment_event("
            "p_charge_id => %s, p_tipo_evento => 'cobranca_expirada', p_account_id => %s, "
            "p_valor_minor => 1, p_authn_method => 'sistema', p_authn_ok => true, "
            "p_decisao => 'informativo', p_motivo => NULL, p_actor_kind => 'sistema')",
            (cobranca, self.conta),
        )
        self.assertEqual(self.cursor.fetchone()[0], "expirada")


class TestOValorCerto(ComIncompletos):
    def test_paga_nos_dois_meios_com_e_sem_paguei(self) -> None:
        self.assertEqual(self.situacao(self.cobranca), ("em_processamento", 0, VALOR))
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.assertEqual(self.situacao(self.cobranca), ("em_verificacao", 0, VALOR))
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[:3], ("paga", "confirma", None))
        self.assertIsNone(self.situacao(self.cobranca), "uma cobranca paga nao esta por concluir")
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[:3], ("paga", "confirma", None))
        self.assertEqual(self.avisos(), [])

    def test_as_portas_de_quem_confirma_sao_as_mesmas(self) -> None:
        for actor, motivo in (
            (self.quem_comprou, "cliente_nao_confirma"), (self.cliente, "sem_confirmador"),
        ):
            with self.subTest(motivo=motivo):
                self.assertEqual(self.receber(self.cobranca, actor, VALOR)[1:3], ("rejeita", motivo))
        self.declarar(self.cobranca, self.segundo, "paguei por outro")
        self.assertEqual(self.receber(self.cobranca, self.segundo, VALOR)[2], "cliente_nao_confirma")

    def test_a_loja_do_lado_nao_ve_nada(self) -> None:
        cursor = self.cursor_papel("app", self.criar_tenant())
        cursor.execute("SELECT count(*) FROM platform.cobranca_situacao(%s)", (self.cobranca,))
        self.assertEqual(cursor.fetchone()[0], 0)
        with self.assertRaisesRegex(Exception, "nao existe ou nao e visivel"):
            self.receber(self.cobranca, self.dono, VALOR, cursor=cursor)

    def test_uma_do_facilitador_nao_se_confirma_a_mao(self) -> None:
        conta = self.criar_conta(self.tenant)
        cobranca = self.criar_cobranca(self.tenant, conta)
        self.assertIn("conta manual", self.recusa(cobranca, self.dono, VALOR))


class TestOParcial(ComIncompletos):
    def test_a_primeira_vez_e_engano_e_a_segunda_e_uma_parte(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.assertEqual(
            self.duas_vezes(self.cobranca, self.dono, PARTE)[:3], ("emitida", "parcial", None)
        )
        self.assertEqual(self.situacao(self.cobranca), ("parcial", PARTE, VALOR - PARTE))
        self.assertEqual(self.avisos(), [{"order_id": self.encomenda, "desfecho": "parcial"}])
        # O que falta fecha-a, e a soma das entradas e o total.
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR - PARTE)[:2], ("paga", "confirma"))
        self.cursor.execute(
            "SELECT sum(valor_declarado_minor) FROM platform.manual_confirmations "
            "WHERE charge_id = %s AND decisao IN ('parcial', 'confirma')", (self.cobranca,)
        )
        self.assertEqual(int(self.cursor.fetchone()[0]), VALOR)
        self.assertEqual(self.avisos("order.refund_requested"), [])

    def test_o_total_ja_nao_bate_depois_de_uma_parte(self) -> None:
        self.duas_vezes(self.numerario, self.dono, PARTE)
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[1:3], ("rejeita", "valor_nao_bate"))
        self.receber(self.numerario, self.dono, VALOR - PARTE)

    def test_so_a_mesma_pessoa_o_mesmo_valor_e_no_mesmo_dia(self) -> None:
        self.receber(self.cobranca, self.dono, PARTE)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(self.cobranca, self.segundo, PARTE)[1], "rejeita")
        self.assertEqual(self.receber(self.cobranca, self.dono, PARTE + 1)[1], "rejeita")
        self.envelhecer(self.cobranca, 25)
        self.assertEqual(self.receber(self.cobranca, self.dono, PARTE)[1], "rejeita")
        self.assertEqual(self.situacao(self.cobranca), ("em_processamento", 0, VALOR))

    def test_a_mesma_parte_nao_conta_duas_vezes_por_insistir(self) -> None:
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        self.assertEqual(self.receber(self.cobranca, self.dono, PARTE)[1:3], ("rejeita", "valor_nao_bate"))
        self.assertEqual(self.situacao(self.cobranca), ("parcial", PARTE, VALOR - PARTE))
        self.receber(self.cobranca, self.dono, VALOR - PARTE)
        self.confirmar(self.cursor, self.tenant)

    def test_metade_dita_tres_vezes_nao_paga_a_outra_metade(self) -> None:
        metade = VALOR // 2
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, metade)[1], "parcial")
        self.assertEqual(self.receber(self.cobranca, self.dono, metade)[:3], ("emitida", "rejeita", "valor_nao_bate"))
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.situacao(self.cobranca), ("parcial", metade, VALOR - metade))
        # Avisado, e a insistir: sao duas metades.
        self.assertEqual(self.receber(self.cobranca, self.dono, metade)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)

    def test_a_segunda_metade_que_o_cliente_declarou_fecha_a_primeira(self) -> None:
        metade = VALOR // 2
        self.duas_vezes(self.cobranca, self.dono, metade)
        self.declarar(self.cobranca, self.quem_comprou, "paguei o resto")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(self.cobranca, self.dono, metade)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)

    def test_a_ordem_das_fases_e_a_de_quem_teve_a_tranca(self) -> None:
        """Uma transaccao que comecou antes e esperou nao fica gravada antes das que passaram."""
        espera = self.cursor_papel("app", self.tenant)
        espera.execute("SELECT now()")
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        self.receber(self.cobranca, self.dono, PARTE + 1, "depois", espera)
        self.confirmar(espera, self.tenant)
        self.cursor.execute(
            "SELECT canal_msg_id FROM platform.manual_confirmations WHERE charge_id = %s "
            "ORDER BY criado_at DESC LIMIT 1", (self.cobranca,)
        )
        self.assertEqual(self.cursor.fetchone()[0], "depois")

    def test_zero_nunca_e_uma_parte(self) -> None:
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, 0)[1:3], ("rejeita", "valor_nao_bate"))

    def test_a_mesma_mensagem_reentregue_nao_e_uma_segunda_vez(self) -> None:
        self.receber(self.cobranca, self.dono, PARTE, "m1")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(
            self.receber(self.cobranca, self.dono, PARTE, "m1")[1:4], ("rejeita", "valor_nao_bate", True)
        )

    def test_o_pay_sabe_que_ha_dinheiro_e_nao_quanto(self) -> None:
        def ha() -> bool:
            cursor = self.cursor_papel("pay_encomendas", self.tenant)
            cursor.execute("SELECT platform.cobranca_com_recebido(%s)", (self.cobranca,))
            return cursor.fetchone()[0]

        self.assertFalse(ha())
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        self.assertTrue(ha())
        self.receber(self.cobranca, self.dono, VALOR - PARTE)
        self.confirmar(self.cursor, self.tenant)


class TestAcimaDoTotal(ComIncompletos):
    def test_paga_e_pede_a_devolucao_so_da_sobra(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, VALOR + PARTE)[:2], ("paga", "confirma"))
        self.assertEqual(
            self.avisos("order.refund_requested"),
            [{"order_id": self.encomenda, "motivo": "pagamento_duplicado", "valor_minor": PARTE, "currency": "AOA"}],
        )
        # KAM-407: o cliente le quanto a loja recebeu, e nao o total.
        [aviso] = self.ler(SQL_REFERENCIA, self.encomenda)
        self.assertEqual((aviso["pago_minor"], aviso["total_minor"]), (VALOR + PARTE, VALOR))

    def test_a_sobra_conta_o_que_ja_se_recebeu(self) -> None:
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, VALOR)[:2], ("paga", "confirma"))
        self.assertEqual([a["valor_minor"] for a in self.avisos("order.refund_requested")], [PARTE])
        [aviso] = self.ler(SQL_REFERENCIA, self.encomenda)
        self.assertEqual(aviso["pago_minor"], VALOR + PARTE)

    def test_mais_do_dobro_e_sempre_engano(self) -> None:
        self.assertEqual(
            [self.receber(self.cobranca, self.dono, VALOR * 2 + 1)[1:3] for _ in range(2)],
            [("rejeita", "valor_acima_do_dobro")] * 2,
        )


class TestDuasPessoas(ComIncompletos):
    def test_a_segunda_diz_o_valor_da_primeira(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.assertEqual(self.duas_vezes(cobranca, self.dono, ACIMA_DA_DUPLA + PARTE)[1], "exige_segunda")
        self.assertEqual(
            self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[:3],
            ("pendente_confirmacao", "rejeita", "valor_nao_bate"),
        )
        self.assertEqual(
            self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA + PARTE)[:2], ("paga", "confirma")
        )
        self.assertEqual([a["valor_minor"] for a in self.avisos("order.refund_requested")], [PARTE])
        self.confirmar(self.cursor, self.tenant)

    def test_quem_se_enganou_na_primeira_corrige_e_falta_sempre_outra_pessoa(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.assertEqual(self.duas_vezes(cobranca, self.dono, ACIMA_DA_DUPLA + PARTE)[1], "exige_segunda")
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1], "exige_segunda")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1:3], ("rejeita", "mesmo_confirmador"))
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[:2], ("paga", "confirma"))
        self.assertEqual(self.avisos("order.refund_requested"), [])
        self.confirmar(self.cursor, self.tenant)

    def test_uma_parte_fecha_a_primeira_aprovacao(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.duas_vezes(cobranca, self.dono, PARTE)[1], "parcial")
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[1:3], ("rejeita", "valor_nao_bate"))
        resto = ACIMA_DA_DUPLA - PARTE
        self.assertEqual(self.receber(cobranca, self.dono, resto)[1], "exige_segunda")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(cobranca, self.segundo, resto)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)

    def test_uma_parte_so_precisa_de_uma_pessoa_e_o_fecho_de_duas(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.assertEqual(self.duas_vezes(cobranca, self.dono, PARTE)[1], "parcial")
        resto = ACIMA_DA_DUPLA - PARTE
        self.assertEqual(self.receber(cobranca, self.dono, resto)[1], "exige_segunda")
        self.assertEqual(self.receber(cobranca, self.segundo, resto)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)

    def test_a_segunda_pessoa_nunca_regista_uma_parte(self) -> None:
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.duas_vezes(cobranca, self.segundo, PARTE)[1:3], ("rejeita", "valor_nao_bate"))
        # Concluida, para nao prender a descida das revisoes (ver o `test_numerario`).
        self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)


class TestARecusa(ComIncompletos):
    def test_volta_a_por_pagar_com_o_motivo_e_confirma_se_depois(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.recusar(self.cobranca, self.dono, "m1"), (True, False))
        self.assertEqual(self.situacao(self.cobranca), ("recusado", 0, VALOR))
        self.assertEqual(self.recusar(self.cobranca, self.dono, "m1"), (True, True))
        self.assertEqual(self.avisos(), [{"order_id": self.encomenda, "desfecho": "recusado"}])
        self.confirmar(self.cursor, self.tenant)
        self.declarar(self.cobranca, self.quem_comprou, "paguei outra vez")
        self.assertEqual(self.situacao(self.cobranca)[0], "em_verificacao")
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[0], "paga")

    def test_so_quem_confirma_recusa_e_so_o_que_se_disse_pago(self) -> None:
        self.assertEqual(self.recusar(self.cobranca, self.dono), (False, False), "ninguem disse que pagou")
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.criar_confirmador(self.tenant, self.quem_comprou, papel="dono")
        for actor in (self.quem_comprou, self.cliente):
            self.assertEqual(self.recusar(self.cobranca, actor), (False, False))
        self.assertEqual(self.avisos(), [])

    def test_fecha_a_ronda_da_segunda_aprovacao(self) -> None:
        cobranca, comprador = self.em_numerario(ACIMA_DA_DUPLA)
        self.declarar(cobranca, comprador, "paguei")
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.recusar(cobranca, self.dono), (True, False))
        self.confirmar(self.cursor, self.tenant)
        # A da ronda fechada nao conta, e a primeira da nova e do dono (KAM-497).
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[1:3], ("rejeita", "sem_confirmador"))
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1], "exige_segunda")

    def test_o_retido_que_a_kamba_recusa_tambem_fecha_a_ronda(self) -> None:
        # O motivo e do KAM-433, que escreve esta linha pelas operacoes.
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1], "exige_segunda")
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
            "valor_bate, motivo, decisao, criado_at) VALUES (%s, %s, 'rejeicao', %s, 'ops-1', false, "
            "'recusado_pela_kamba', 'rejeita', clock_timestamp())",
            (self.tenant, cobranca, self.dono),
        )
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[1], "exige_segunda")
        # E a ronda nova conclui-se: por concluir, prendia a descida da 0117 nas outras baterias.
        self.assertEqual(self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)


class TestOSilencio(ComIncompletos):
    def sem_resposta(self, cobranca: str) -> tuple[bool, bool]:
        """`(por_responder, voltou)`, pelo papel do `pay`."""
        self.confirmar(self.cursor, self.tenant)
        cursor = self.cursor_papel("pay_encomendas", self.tenant)
        cursor.execute("SELECT platform.confirmacao_manual_por_responder(%s)", (cobranca,))
        (por_responder,) = cursor.fetchone()
        cursor.execute("SELECT platform.confirmacao_manual_sem_resposta(%s)", (cobranca,))
        (voltou,) = cursor.fetchone()
        self.confirmar(cursor, self.tenant)
        return por_responder, voltou

    def test_antes_de_a_janela_fechar_volta_e_o_cliente_e_avisado_uma_vez(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.envelhecer(self.cobranca, 22)
        self.assertEqual(self.sem_resposta(self.cobranca), (False, False))
        self.envelhecer(self.cobranca, 1)
        self.assertEqual(self.sem_resposta(self.cobranca), (True, True))
        self.assertEqual(self.sem_resposta(self.cobranca)[1], False, "a segunda volta nao escreve")
        self.assertEqual(self.situacao(self.cobranca)[0], "sem_resposta")
        self.assertEqual([a["desfecho"] for a in self.avisos()], ["sem_resposta"])

    def test_a_loja_que_responde_tarde_ainda_responde(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.envelhecer(self.cobranca, 23)
        self.assertEqual(self.sem_resposta(self.cobranca), (True, True))
        self.assertEqual(self.recusar(self.cobranca, self.dono), (True, False))
        self.assertEqual(self.situacao(self.cobranca)[0], "recusado")
        self.assertEqual([a["desfecho"] for a in self.avisos()], ["sem_resposta", "recusado"])
        self.assertEqual(self.recusar(self.cobranca, self.dono), (False, False), "ja nao ha o que recusar")
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[:2], ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)

    def test_um_valor_errado_da_loja_nao_e_uma_resposta(self) -> None:
        self.declarar(self.cobranca, self.quem_comprou, "paguei")
        self.confirmar(self.cursor, self.tenant)
        self.receber(self.cobranca, self.dono, VALOR - 1)
        self.envelhecer(self.cobranca, 25)
        self.assertEqual(self.sem_resposta(self.cobranca), (True, True))

    def test_nunca_com_a_loja_ja_a_confirmar_nem_com_um_retido(self) -> None:
        for limites, valor in (({}, ACIMA_DA_DUPLA), ({"manual_daily_max_minor": 1}, VALOR)):
            with self.subTest(limites=limites):
                self.dar_limites(self.tenant, **limites)
                cobranca, comprador = self.em_numerario(valor)
                self.declarar(cobranca, comprador, "paguei")
                self.confirmar(self.cursor, self.tenant)
                self.assertIn(self.receber(cobranca, self.dono, valor)[1], ("exige_segunda", "retem"))
                self.envelhecer(cobranca, 48)
                self.assertEqual(self.sem_resposta(cobranca), (False, False))
                self.recusar(cobranca, self.dono)
                self.confirmar(self.cursor, self.tenant)


class TestOPagamentoTardio(ComIncompletos):
    def test_a_loja_confirma_o_que_expirou_pelo_valor_inteiro(self) -> None:
        self.expirar_a_cobranca(self.cobranca)
        self.assertEqual(self.situacao(self.cobranca), ("expirado", 0, VALOR))
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, PARTE)[1:3], ("rejeita", "valor_nao_bate"))
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR)[:2], ("paga", "confirma"))
        self.assertEqual(len(self.avisos("payment.manual_confirmed")), 1)

    def test_nem_uma_semana_depois_nem_com_uma_parte_nem_acima_do_limiar(self) -> None:
        self.expirar_a_cobranca(self.cobranca, "8 days")
        self.assertIn("ja nao espera pagamento", self.recusa(self.cobranca, self.dono, VALOR))
        cobranca, _ = self.em_numerario(ACIMA_DA_DUPLA)
        self.expirar_a_cobranca(cobranca)
        self.assertEqual(self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)[:3], ("expirada", "rejeita", "fora_do_prazo"))

    def test_uma_expirada_com_uma_parte_ja_esta_a_devolver(self) -> None:
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, PARTE)[1], "parcial")
        self.expirar_a_cobranca(self.cobranca)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.situacao(self.cobranca), ("expirado", PARTE, VALOR - PARTE))
        self.assertIn("ja nao espera pagamento", self.recusa(self.cobranca, self.dono, VALOR - PARTE))

    def test_expirar_e_confirmar_ao_mesmo_tempo_da_uma_transicao_de_cada_vez(self) -> None:
        """A expiracao tranca a cobranca; a confirmacao espera, e e um pagamento tardio."""
        self.confirmar(self.cursor, self.tenant)
        self.expirar_a_cobranca(self.cobranca)
        outra = self.ligar("app")
        segunda = outra.cursor()
        segunda.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        segunda.execute("SELECT pg_backend_pid()")
        (pid,) = segunda.fetchone()
        desfecho: list[object] = []

        def correr() -> None:
            try:
                desfecho.append(self.receber(self.cobranca, self.dono, VALOR, cursor=segunda))
                outra.commit()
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
            self.fail("a confirmacao nao chegou a esperar pela tranca")
        self.confirmar(self.cursor, self.tenant)
        fio.join(10)
        self.assertEqual(desfecho[0][:2], ("paga", "confirma"))
        eventos = self.eventos(self.cobranca)
        self.assertEqual((eventos.count("cobranca_expirada"), eventos.count("pagamento_confirmado")), (1, 1))


class TestOQueOComLe(ComIncompletos):
    """As quatro leituras do `com`, com o SQL dele e como `kamba_app`."""

    def test_a_lista_o_aviso_e_a_mudanca_de_meio_dizem_a_mesma_coisa(self) -> None:
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        lista = self.ler(SQL_LISTAR, None, self.quem_comprou, None, None, None, None, 20, True)
        [linha] = [l for l in lista if str(l["id"]) == self.encomenda]
        [aviso] = self.ler(SQL_REFERENCIA, self.encomenda)
        esperado = ("parcial", PARTE, VALOR - PARTE)
        for lida in (linha, aviso):
            self.assertEqual((lida["situacao"], lida["recebido_minor"], lida["falta_minor"]), esperado)
        self.assertGreater(aviso["tentar_ate"], aviso["lido_em"])
        [meio] = self.ler(SQL_MEIO, self.encomenda, self.quem_comprou)
        self.assertIs(meio["cobranca_com_recebido"], True)
        self.assertEqual(self.ler(SQL_RECEBIDO, self.encomenda), [], "ainda nao expirou")
        self.expirar_a_cobranca(self.cobranca)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.ler(SQL_RECEBIDO, self.encomenda), [{"recebido_minor": PARTE, "currency": "AOA"}])
        [aviso] = self.ler(SQL_REFERENCIA, self.encomenda)
        self.assertEqual((aviso["charge_id"], aviso["situacao"], aviso["recebido_minor"]), (None, "expirado", PARTE))

    def test_sem_parte_nenhuma_nao_ha_nada_a_devolver_e_paga_nao_tem_situacao(self) -> None:
        [meio] = self.ler(SQL_MEIO, self.encomenda, self.quem_comprou)
        self.assertIs(meio["cobranca_com_recebido"], False)
        self.receber(self.cobranca, self.dono, VALOR)
        [aviso] = self.ler(SQL_REFERENCIA, self.encomenda)
        self.assertIsNone(aviso["situacao"])


class TestADescida(ComIncompletos):
    def test_recusa_com_uma_parte_recebida(self) -> None:
        self.duas_vezes(self.cobranca, self.dono, PARTE)
        saida = alembic("downgrade", ANTES)
        self.assertNotEqual(saida.returncode, 0)
        self.assertIn("parcial", saida.stdout + saida.stderr)
        self.semente.execute("DELETE FROM platform.manual_confirmations WHERE charge_id = %s", (self.cobranca,))
        # Em numerario a guarda e a da 0117; numa transferencia so esta a tem.
        cobranca = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="manual", amount_minor=ACIMA_DA_DUPLA,
            order_id=self.criar_encomenda(self.tenant, total_minor=ACIMA_DA_DUPLA),
        )
        self.receber(cobranca, self.dono, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        saida = alembic("downgrade", ANTES)
        self.assertNotEqual(saida.returncode, 0)
        self.assertIn("sem o cliente os ter declarado", saida.stdout + saida.stderr)
        self.receber(cobranca, self.segundo, ACIMA_DA_DUPLA)
        self.confirmar(self.cursor, self.tenant)
        for passo, destino in (("downgrade", ANTES), ("upgrade", "head")):
            saida = alembic(passo, destino)
            self.assertEqual(saida.returncode, 0, saida.stdout + saida.stderr)
