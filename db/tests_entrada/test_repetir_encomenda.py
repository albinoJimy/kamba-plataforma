"""Repetir a criacao de uma encomenda que ja existe devolve-a (KAM-451).

Corre o `services/com/src/server.ts` contra o PostgreSQL do *gate*. O caso e o de uma
resposta perdida: a encomenda nasceu, o AGR nao o soube, e volta com o mesmo rascunho. O
que so aqui se mede e a reserva da propria encomenda a esgotar o stock, e uma criacao
ainda a correr, presa numa tranca da base, quando a repeticao chega.

As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada. A corrida entre a
leitura do recibo e a medicao do stock esta em `services/com/tests/orders.saga.test.ts`.
"""

from __future__ import annotations

import concurrent.futures
import unittest

import ligacao
from tests_entrada.encomendas import PRECO, SEGREDO, SKU, EncomendasDoCom, segredo
from tests_entrada.test_entrada import esperar_por

SEGREDO_NOVO = segredo("v2")


class TestRepetirEncomenda(EncomendasDoCom):
    def assert_uma(self) -> None:
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (1, 1))
        self.assertEqual(self.recibos(), ["concluida"])

    def assert_a_mesma(self, primeira: dict, segunda: dict) -> None:
        self.assertEqual(segunda["numeroPublico"], primeira["numeroPublico"])
        self.assertEqual((primeira["repeticao"], segunda["repeticao"]), (False, True))
        self.assert_uma()

    # --------------------------------------------------------------- ensaios

    def test_transitoria_a_ultima_unidade_e_a_da_propria_encomenda(self) -> None:
        corpo = self.confirmacao()
        self.assert_a_mesma(self.criar(corpo), self.criar(corpo))

    def test_caminho_feliz_com_stock_de_sobra(self) -> None:
        self.oferta(stock_quantidade=10)
        corpo = self.confirmacao()
        self.assert_a_mesma(self.criar(corpo), self.criar(corpo))

    def test_o_preco_ou_o_tecto_mudaram_entretanto(self) -> None:
        self.oferta(stock_quantidade=10)
        corpo = self.confirmacao()
        primeira = self.criar(corpo)
        self.oferta(preco_minor=PRECO + 1)
        self.assert_a_mesma(primeira, self.criar(corpo))
        self.oferta(preco_minor=PRECO)
        self.tecto(PRECO - 1)
        self.assert_a_mesma(primeira, self.criar(corpo))

    def test_a_oferta_saiu_do_catalogo_entretanto(self) -> None:
        corpo = self.confirmacao()
        primeira = self.criar(corpo)
        self.oferta(estado="rascunho")
        self.assert_a_mesma(primeira, self.criar(corpo))

    def test_o_recibo_e_de_uma_versao_anterior_do_segredo(self) -> None:
        corpo = self.confirmacao()
        primeira = self.criar(corpo)
        rodado = self.lancar_com(
            {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO_NOVO, "KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR": SEGREDO}
        )
        self.assert_a_mesma(primeira, self.criar(corpo, rodado))

    def test_validacao_outro_rascunho_com_a_mesma_intencao(self) -> None:
        corpo = self.confirmacao()
        self.criar(corpo)
        self.assertEqual(
            self.recusa({**corpo, "linhas": [{"sku": SKU, "qty": 2}]}), "INTENT_REUSED_WITH_DIFFERENT_CONTENT"
        )
        self.assertEqual(self.recusa({**corpo, "cart_id": "Z" * 26}), "VALIDATION_ERROR")
        self.assert_uma()

    def test_timeout_a_primeira_ainda_corre_quando_a_repeticao_chega(self) -> None:
        corpo = self.confirmacao()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            # A linha da oferta presa: a primeira confirma o recibo e pára na reserva.
            tranca.cursor().execute(
                "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE", (self.tenant, SKU)
            )
            try:
                primeira = fios.submit(self.criar, corpo)
                self.assertTrue(esperar_por(lambda: self.recibos() == ["em_curso"], 20, 0.02))
                # O que a revalidacao recusava, com a encomenda a nascer.
                self.tecto(PRECO - 1)
                segunda = fios.submit(self.chamar, "create-order", corpo)
                with self.assertRaises(concurrent.futures.TimeoutError, msg="a repeticao nao esperou"):
                    segunda.result(timeout=1)
            finally:
                tranca.rollback()
            codigo, resposta = segunda.result(timeout=30)
            self.assertEqual(codigo, 200, resposta)
            self.assert_a_mesma(primeira.result(timeout=30), resposta["valor"])

    def test_permanente_nunca_foi_criada_e_nao_ha_stock(self) -> None:
        corpo = self.confirmacao()
        self.oferta(stock_quantidade=0)
        self.assertEqual(self.recusa(corpo), "OUT_OF_STOCK")
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, []))

    def test_parcial_um_recibo_falhada_revalida_antes_de_retomar(self) -> None:
        # `garantido` sem quantidade declarada passa a leitura do stock e pára na reserva.
        self.oferta(stock_quantidade=None)
        corpo = self.confirmacao()
        self.assertEqual(self.recusa(corpo), "OUT_OF_STOCK")
        self.assertEqual(self.recibos(), ["falhada"])
        self.oferta(stock_quantidade=1, preco_minor=PRECO + 1)
        self.assertEqual(self.recusa(corpo), "PRICE_CHANGED")
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, ["falhada"]))
        self.oferta(preco_minor=PRECO)
        self.assertFalse(self.criar(corpo)["repeticao"])
        self.assert_uma()

    def test_concorrente_duas_repeticoes_com_o_preco_mudado(self) -> None:
        corpo = self.confirmacao()
        primeira = self.criar(corpo)
        self.oferta(preco_minor=PRECO + 1)
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            for segunda in fios.map(self.criar, [corpo, corpo]):
                self.assert_a_mesma(primeira, segunda)


if __name__ == "__main__":
    unittest.main()
