"""KAM-399: o que a loja e o cliente ouvem de um cancelamento, pelo consumidor de eventos real.

Os textos ao dono com a base estao em `db/tests_agr/test_pagamento_avisos_ao_dono.py`.
"""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.eventos import handlers
from kamba_agr.eventos.envelope import ler_envelope
from kamba_agr.tls.preparacao import COLEGA
from test_eventos import envelope_cru
from test_preparacao_da_encomenda import ComEventos
from test_referencia_ao_cliente import ORDEM, leitura

PEDIDO = "9c1f2a9e-0d4b-4e55-9a7c-1b2c3d4e5f61"


def excepcao(qual: str) -> dict[str, Any]:
    return envelope_cru(
        tipo="order.exception",
        versao=4,
        payload={"order_id": ORDEM, "excepcao": qual, "cancelamento_id": PEDIDO},
    )


def cancelada(motivo: str) -> dict[str, Any]:
    return envelope_cru(tipo="order.cancelled", payload={"order_id": ORDEM, "motivo": motivo})


class TestOCliente(ComEventos):
    def test_ouve_a_decisao_da_loja_com_a_referencia_e_um_colega(self) -> None:
        for qual, estado in (("cancelamento_aceite", "reembolso_pendente"), ("cancelamento_recusado", "paga")):
            with self.subTest(qual):
                self.setUp()
                self.assertEqual(self.entrega(excepcao(qual), leitura(estado)), "aplicado")
                [aviso] = self.enviadas
                self.assertEqual(
                    aviso.texto,
                    handlers.TEXTOS_DA_DECISAO[qual].format(pedido=leitura(estado).numero_publico),
                )
                self.assertEqual([o.id for o in aviso.opcoes], [COLEGA])

    def test_a_recusa_diz_se_mesmo_com_a_encomenda_ja_a_caminho(self) -> None:
        for estado in ("em_entrega", "entrega_falhada", "entregue"):
            with self.subTest(estado):
                self.setUp()
                self.entrega(excepcao("cancelamento_recusado"), leitura(estado))
                self.assertEqual(len(self.enviadas), 1)

    def test_uma_decisao_que_a_encomenda_ja_nao_confirma_cala_se(self) -> None:
        for qual, estado in (("cancelamento_aceite", "paga"), ("cancelamento_recusado", "reembolso_pendente")):
            with self.subTest(qual):
                self.setUp()
                self.entrega(excepcao(qual), leitura(estado))
                self.assertEqual((self.enviadas, self.servidor.dlq), ([], []))

    def test_o_que_o_proprio_pediu_nao_volta_a_ouvir(self) -> None:
        """A conversa ja lhe respondeu: o evento e para a loja."""
        for envelope, estado in (
            (cancelada("cliente_desiste"), "cancelada"),
            (excepcao("cancelamento_pedido"), "paga"),
            (excepcao("cancelamento_pela_regra"), "reembolso_pendente"),
        ):
            with self.subTest(envelope["payload"]):
                self.setUp()
                self.assertEqual(self.entrega(envelope, leitura(estado)), "aplicado")
                self.assertEqual(self.enviadas, [])


class TestALoja(unittest.TestCase):
    def test_so_ouve_o_que_o_cliente_fez(self) -> None:
        casos = {
            "cliente_desiste": True,
            "dono_recusa": False,
            "cancelamento_pedido": True,
            "cancelamento_pela_regra": True,
            "cancelamento_aceite": False,
            "cancelamento_recusado": False,
            "artigo_em_falta": False,
            "pagamento_duplicado": False,
        }
        for qual, ouve in casos.items():
            with self.subTest(qual):
                cru = cancelada(qual) if qual in ("cliente_desiste", "dono_recusa") else excepcao(qual)
                self.assertIs(handlers.interessa_ao_dono(ler_envelope(cru)), ouve)
        self.assertTrue(
            handlers.interessa_ao_dono(ler_envelope(envelope_cru(tipo="stock.low", payload={})))
        )


if __name__ == "__main__":
    unittest.main()
