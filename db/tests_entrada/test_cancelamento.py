"""O cancelamento da encomenda com os processos de producao (KAM-399).

As linhas da «Ramificacao do fluxo» do ticket que a base e o COM decidem, com a base, a fila, o
COM (`server.ts`) e o consumidor de pagamentos (`consumidor.ts`). A conversa mede-se na suite do
AGR (`test_cancelar_a_encomenda`), a cobranca anulada na do `pay`, e o que a loja le em
`db/tests_agr/test_pagamento_avisos_ao_dono.py`.
"""

from __future__ import annotations

import concurrent.futures
import time
import unittest

from tests import factories
from tests_entrada import test_preparacao as prep
from tests_entrada.encomendas import SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_produtor import ComConsumidorDePagamentos

LIGADA = {**prep.LIGADA, "COM_CANCELAMENTO": "1"}
_P = prep.TestPreparacao


class TestCancelamento(ComConsumidorDePagamentos):
    # Os passos da preparacao servem aqui tal como estao, sem herdar os ensaios dela.
    AMBIENTE_DO_CONSUMIDOR = prep.LIGADA
    lancar_com = classmethod(EncomendasDoCom.lancar_com.__func__)
    nova_loja, chamar = EncomendasDoCom.nova_loja, EncomendasDoCom.chamar
    espera, emitir, a_espera, pagar, paga, valor = _P.espera, _P.emitir, _P.a_espera, _P.pagar, _P.paga, _P.valor
    passo, pronta, definir, guardado = _P.passo, _P.pronta, _P.definir, _P.guardado
    estado, preparacao, eventos, da_loja = _P.estado, _P.preparacao, _P.eventos, _P.da_loja

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.segredos = {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_DEFINICOES_DA_LOJA": "ligada", **LIGADA}
        cls.com = cls.lancar_com(cls.segredos)

    def setUp(self) -> None:
        super().setUp()
        self.nova_loja()
        self.cursor.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 50 WHERE tenant_id = %s AND sku = %s",
            (self.tenant, SKU))

    # ------------------------------------------------------------- passos

    def cancelar(self, encomenda: str, contacto: str | None = None) -> dict:
        return self.valor(
            "cancel-order", {"order_id": encomenda, "contact_id": contacto or self.contacto}, actor="agente")

    def recusa(self, encomenda: str) -> str:
        r = self.cancelar(encomenda)
        self.assertFalse(r["feito"], r)
        return r["motivo"]

    def decidir(self, encomenda: str, aceite: bool) -> dict:
        return self.valor("resolve-cancellation", {"cancelamento_id": self.pedido(encomenda), "aceite": aceite})

    # ------------------------------------------------------------- leituras

    def pedido(self, encomenda: str) -> str | None:
        return self.valor("get-order", {"order_id": encomenda}).get("cancelamentoPedido")

    def reservada(self) -> int:
        self.cursor.execute(
            "SELECT stock_reservada FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))
        return int(self.cursor.fetchone()[0])

    def excepcoes(self) -> list[str]:
        return [e["excepcao"] for e in self.eventos("order.exception")]

    def pedidos(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT decisao, decidido_por FROM platform.order_cancel_requests "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY pedido_at", (self.tenant, encomenda))
        return [tuple(x) for x in self.cursor.fetchall()]

    def devolucoes(self, encomenda: str) -> int:
        """Quantos pedidos de devolucao sairam: e por este evento que o caso se abre (`test_devolucoes`)."""
        return sum(e["order_id"] == encomenda for e in self.eventos("order.refund_requested"))

    # ---------------------------------------------------------- por pagar

    def test_por_pagar_cancela_se_e_a_reserva_volta(self) -> None:
        encomenda = self.a_espera()
        self.assertEqual(self.reservada(), 1)
        lida = self.valor("get-order", {"order_id": encomenda}, actor="agente")
        self.assertEqual(lida["cancelamento"], "cliente")
        r = self.cancelar(encomenda)
        self.assertEqual((r["feito"], r["desfecho"], r["totalMinor"]), (True, "cancelada", str(self.total)))
        self.assertEqual((self.estado(encomenda), self.reservada()), ("cancelada", 0))
        self.assertEqual([e["motivo"] for e in self.eventos("order.cancelled")], ["cliente_desiste"])

    def test_numerario_pronto_cancela_se_sem_a_loja(self) -> None:
        encomenda = self.a_espera(meio="numerario_loja")
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])
        self.pronta(encomenda)
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "cancelada")
        self.assertEqual((self.estado(encomenda), self.reservada()), ("cancelada", 0))
        # A loja ve que parou, e a preparacao guarda o ponto em que estava, que e o que o aviso diz.
        self.assertFalse(self.da_loja(encomenda)["prepara"])
        self.assertEqual(self.preparacao(encomenda), ("pronta", 3))
        self.assertEqual(self.pedidos(encomenda), [])

    def test_dois_toques_ao_mesmo_tempo_sao_um_cancelamento(self) -> None:
        encomenda = self.a_espera()
        with concurrent.futures.ThreadPoolExecutor(4) as tarefas:
            respostas = list(tarefas.map(lambda _: self.cancelar(encomenda), range(4)))
        self.assertEqual({(r["feito"], r["desfecho"]) for r in respostas}, {(True, "cancelada")})
        self.assertEqual(len(self.eventos("order.cancelled")), 1)
        self.assertEqual(self.reservada(), 0)

    # --------------------------------------------------------------- paga

    def test_a_paga_espera_pela_loja_que_aceita_e_abre_a_devolucao(self) -> None:
        encomenda = self.paga()
        with concurrent.futures.ThreadPoolExecutor(3) as tarefas:
            respostas = list(tarefas.map(lambda _: self.cancelar(encomenda), range(3)))
        self.assertEqual({r["desfecho"] for r in respostas}, {"pedido"})
        self.assertEqual((self.estado(encomenda), self.excepcoes()), ("paga", ["cancelamento_pedido"]))
        self.assertTrue(self.da_loja(encomenda)["cancelamentoPedido"])
        # O agente nunca decide pela loja.
        corpo = {"cancelamento_id": self.pedido(encomenda), "aceite": True}
        self.assertEqual(self.chamar("resolve-cancellation", corpo, actor="agente")[0], 400)
        self.assertEqual(self.decidir(encomenda, True), {"feito": True, "aceite": True})
        self.assertEqual((self.estado(encomenda), self.devolucoes(encomenda)), ("reembolso_pendente", 1))
        self.assertEqual(self.pedidos(encomenda), [("aceite", "dono:agr-ensaio")])
        self.assertEqual(self.excepcoes(), ["cancelamento_pedido", "cancelamento_aceite"])
        self.assertEqual(self.valor("resolve-cancellation", corpo), {"feito": False, "motivo": "ja_decidido"})
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "reembolso")

    def test_a_loja_que_recusa_deixa_a_encomenda_como_estava(self) -> None:
        encomenda = self.paga()
        self.cancelar(encomenda)
        self.decidir(encomenda, False)
        self.assertEqual((self.estado(encomenda), self.devolucoes(encomenda)), ("paga", 0))
        self.assertIsNone(self.pedido(encomenda))
        # A recusa que o cliente ainda nao ouviu ve-se na encomenda, como os outros avisos guardados.
        self.assertFalse(self.da_loja(encomenda)["clientePorAvisar"])
        self.guardado(encomenda, "order.exception", "guardado")
        self.assertTrue(self.da_loja(encomenda)["clientePorAvisar"])
        # E pode voltar a pedir.
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "pedido")
        self.assertEqual([d for d, _ in self.pedidos(encomenda)], ["recusado", None])

    def test_a_regra_da_loja_aceita_ate_estar_em_preparacao(self) -> None:
        self.definir("cancelar_paga", True)
        encomenda, pronta = self.paga(), self.paga()
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "reembolso")
        self.assertEqual((self.estado(encomenda), self.devolucoes(encomenda)), ("reembolso_pendente", 1))
        self.assertEqual(self.pedidos(encomenda), [("aceite", "regra_da_loja")])
        self.assertEqual(self.excepcoes(), ["cancelamento_pela_regra"])
        self.passo(pronta, "em_conferencia", 1)
        self.assertEqual(self.cancelar(pronta)["desfecho"], "pedido")

    def test_a_regra_ligada_com_um_pedido_por_decidir_fecha_o(self) -> None:
        encomenda = self.paga()
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "pedido")
        self.definir("cancelar_paga", True)
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "reembolso")
        self.assertEqual(self.pedidos(encomenda), [("aceite", "regra_da_loja")])
        # A loja continua a ve-la na preparacao, para a parar.
        vista = self.da_loja(encomenda)
        self.assertEqual((vista["estado"], vista["prepara"]), ("reembolso_pendente", False))

    def test_recusar_uma_que_ja_se_reembolsa_nao_se_grava(self) -> None:
        encomenda = self.paga()
        self.cancelar(encomenda)
        pedido = self.pedido(encomenda)
        self.valor("transition", {
            "order_id": encomenda, "para": "reembolso_pendente", "causa": "ensaio",
            "expected_version": self.valor("get-order", {"order_id": encomenda})["version"]})
        self.assertEqual(self.valor("resolve-cancellation", {"cancelamento_id": pedido, "aceite": False}),
                         {"feito": False, "motivo": "ja_em_reembolso"})
        self.assertTrue(self.decidir(encomenda, True)["feito"])
        self.assertEqual(self.devolucoes(encomenda), 1)

    # ---------------------------------------------------- o pagamento a meio

    def test_o_pagamento_que_chega_depois_segue_o_caminho_do_tardio(self) -> None:
        encomenda = self.a_espera()
        self.cancelar(encomenda)
        self.pagar(encomenda)
        self.espera(lambda: self.devolucoes(encomenda) == 1, "o tardio nao pediu a devolucao")
        self.assertEqual((self.estado(encomenda), self.excepcoes()), ("cancelada", ["pagamento_apos_cancelamento"]))
        self.assertEqual(self.cancelar(encomenda)["desfecho"], "cancelada")

    def test_cancelar_e_pagar_ao_mesmo_tempo_nunca_deixa_dinheiro_sem_dono(self) -> None:
        for volta in range(4):
            with self.subTest(volta=volta):
                encomenda = self.a_espera()
                with concurrent.futures.ThreadPoolExecutor(1) as tarefas:
                    toque = tarefas.submit(self.cancelar, encomenda)
                    self.pagar(encomenda)
                    desfecho = toque.result()["desfecho"]
                if desfecho == "cancelada":
                    self.espera(lambda: self.devolucoes(encomenda) == 1, "ficou dinheiro por tratar")
                    self.assertEqual(self.estado(encomenda), "cancelada")
                else:
                    self.assertEqual((desfecho, self.estado(encomenda)), ("pedido", "paga"))

    def test_quem_cancela_espera_por_quem_ja_ia_a_meio(self) -> None:
        """Sem trancar a encomenda, cancelava pelo estado antigo e acabava em erro, em vez de dizer que expirou."""
        encomenda = self.a_espera()
        self.cursor.execute("BEGIN")
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET estado = 'expirada', version = version + 1 "
            " WHERE tenant_id = %s AND id = %s RETURNING version", (self.tenant, encomenda))
        versao = self.cursor.fetchone()[0]
        self.cursor.execute(
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) "
            "VALUES (%s, %s, 'aguarda_pagamento', 'expirada', %s, 'ensaio', 'sistema')", (self.tenant, encomenda, versao))
        with concurrent.futures.ThreadPoolExecutor(1) as tarefas:
            toque = tarefas.submit(self.recusa, encomenda)
            time.sleep(1)
            self.assertFalse(toque.done())
            self.cursor.execute("COMMIT")
            self.assertEqual(toque.result(), "expirada")

    # -------------------------------------------------------------- recusas

    def test_a_que_ja_se_entregou_nao_se_cancela(self) -> None:
        """A que saiu para entrega recusa-se no `cancelamento.test.ts`: aqui o estado esta atras de bandeira."""
        encomenda = self.paga()
        self.pronta(encomenda)
        self.cancelar(encomenda)
        pedido = self.pedido(encomenda)
        versao = self.valor("get-order", {"order_id": encomenda})["version"]
        self.valor("transition", {
            "order_id": encomenda, "para": "entregue", "expected_version": versao, "causa": "ensaio"})
        self.assertEqual(self.recusa(encomenda), "entregue")
        # O pedido que ficou por responder ja nao se aceita: so se recusa.
        self.assertEqual(self.valor("resolve-cancellation", {"cancelamento_id": pedido, "aceite": True}),
                         {"feito": False, "motivo": "ja_nao_se_cancela"})
        self.assertTrue(self.decidir(encomenda, False)["feito"])
        self.assertEqual(self.estado(encomenda), "entregue")

    def test_a_encomenda_de_outro_cliente_nao_existe(self) -> None:
        encomenda = self.a_espera()
        outro = factories.contacto(self.cursor, self.tenant)
        codigo, _ = self.chamar("cancel-order", {"order_id": encomenda, "contact_id": outro}, actor="agente")
        self.assertEqual((codigo, self.estado(encomenda)), (404, "aguarda_pagamento"))

    def test_sem_a_flag_nada_se_cancela_nem_se_diz(self) -> None:
        encomenda = self.paga()
        self.cancelar(encomenda)
        sem = self.lancar_com({**self.segredos, "COM_CANCELAMENTO": "0"})
        self.addCleanup(sem.parar)
        ler = {"order_id": encomenda}
        codigo, _ = self.chamar("cancel-order", {**ler, "contact_id": self.contacto}, com=sem, actor="agente")
        self.assertEqual(codigo, 501)
        self.assertFalse({"cancelamento", "cancelamentoPedido"} & set(self.chamar("get-order", ler, com=sem)[1]["valor"]))
        [vista] = self.chamar("preparations", {}, com=sem, actor="dono")[1]["valor"]["encomendas"]
        self.assertFalse(vista["cancelamentoPedido"])


# Sem isto o carregador corria aqui, outra vez, os ensaios da preparacao.
del _P


if __name__ == "__main__":
    unittest.main()
