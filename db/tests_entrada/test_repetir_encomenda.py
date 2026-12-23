"""Repetir a criacao de uma encomenda que ja existe devolve-a (KAM-451).

Corre o `services/com/src/server.ts` contra o PostgreSQL do *gate*. O caso e o de uma
resposta perdida: a encomenda nasceu, o AGR nao o soube, e volta com o mesmo rascunho. O
que so aqui se mede e a reserva da propria encomenda a esgotar o stock, e uma criacao
ainda a correr, presa numa tranca da base, quando a repeticao chega.

As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada. A corrida entre a
leitura do recibo e a medicao do stock esta em `services/com/tests/orders.saga.test.ts`.
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import secrets
import unittest
import urllib.error
import urllib.request
import uuid

import ligacao
from tests import factories
from tests.base import ComBase
from tests_entrada import node
from tests_entrada.test_entrada import ARRANQUE, _sonda, esperar_por, porta_livre

CREDENCIAL_DO_COM = f"ensaio-com-{secrets.token_hex(8)}"
SKU = "ARR-5"
PRECO = 1_250_000
#: O tecto manual da loja, folgado: um caso baixa-o para medir a recusa.
TECTO = 10**9


def _segredo(kid: str) -> str:
    return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode()}"


SEGREDO_ANTIGO = _segredo("v1")
SEGREDO_NOVO = _segredo("v2")


class TestRepetirEncomenda(ComBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.processos: list = []
        cls.addClassCleanup(lambda: [p.parar() for p in cls.processos if p.vivo()])
        cls.admin = ligacao.ligar("admin")
        cls.admin.autocommit = True
        cls.addClassCleanup(cls.admin.close)
        cls.com = cls.lancar_com({"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO_ANTIGO})

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        porta = porta_livre()
        com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                **segredos,
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL_DO_COM,
                "COM_RESERVA_NA_CRIACAO": "1",
                "KAMBA_ENV": "dev",
                "PORT": str(porta),
                "HOST": "127.0.0.1",
            },
            "com-repetir",
            porta=porta,
        )
        cls.processos.append(com)
        if not esperar_por(lambda: _sonda(porta), ARRANQUE):
            raise AssertionError(f"o com nao comecou a responder{com.diagnostico()}")
        return com

    def setUp(self) -> None:
        super().setUp()
        self.cursor = self.admin.cursor()
        self.tenant = factories.tenant(self.cursor, medusa_merchant_id=f"mer-{uuid.uuid4().hex[:8]}")
        factories.entitlement(self.cursor, self.tenant, modulo="pagamentos", limites={"manual_max_minor": TECTO})
        self.contacto = factories.contacto(self.cursor, self.tenant)
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
            "  stock_quantidade, estado) VALUES (%s, %s, 'Arroz 5 kg', 'fixo', %s, 'garantido', 1, 'publicado')",
            (self.tenant, SKU, PRECO),
        )

    # ---------------------------------------------------------------- o COM

    def chamar(self, rota: str, corpo: dict, com=None) -> tuple[int, dict]:
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{(com or self.com).porta}/internal/{rota}",
            data=json.dumps({**corpo, "actor": {"kind": "agente", "id": "agr-451"}, "trace_id": uuid.uuid4().hex}).encode(),
            method="POST",
            headers={
                "content-type": "application/json",
                "x-kamba-interno": CREDENCIAL_DO_COM,
                "x-kamba-tenant": self.tenant,
            },
        )
        try:
            with urllib.request.urlopen(pedido, timeout=30) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            return erro.code, json.loads(erro.read() or b"{}")

    def confirmacao(self) -> dict:
        """O corpo do `create-order` de um carrinho proposto: o que o AGR repete a letra."""
        rascunho = {
            "contact_id": self.contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": 1}],
        }
        codigo, proposta = self.chamar("propose-cart", rascunho)
        self.assertEqual(codigo, 200, proposta)
        return {
            **rascunho,
            "cart_id": proposta["valor"]["cart_id"],
            "total_esperado_minor": proposta["valor"]["total_minor"],
        }

    def criar(self, corpo: dict, com=None) -> dict:
        codigo, resposta = self.chamar("create-order", corpo, com)
        self.assertEqual(codigo, 200, f"{resposta}{(com or self.com).diagnostico()}")
        return resposta["valor"]

    def recusa(self, corpo: dict) -> str:
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertNotEqual(codigo, 200, resposta)
        return resposta["erro"]

    # --------------------------------------------------------------- a base

    def oferta(self, **campos) -> None:
        for coluna, valor in campos.items():
            self.cursor.execute(
                f"UPDATE platform.offer_terms SET {coluna} = %s WHERE tenant_id = %s AND sku = %s",
                (valor, self.tenant, SKU),
            )

    def tecto(self, valor: int) -> None:
        self.cursor.execute(
            "UPDATE platform.entitlements SET limites = %s::jsonb WHERE tenant_id = %s",
            (json.dumps({"manual_max_minor": valor}), self.tenant),
        )

    def contar(self, tabela: str) -> int:
        self.cursor.execute(f"SELECT count(*) FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
        return int(self.cursor.fetchone()[0])

    def recibos(self) -> list[str]:
        self.cursor.execute("SELECT estado FROM platform.order_intents WHERE tenant_id = %s", (self.tenant,))
        return [linha[0] for linha in self.cursor.fetchall()]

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
            {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO_NOVO, "KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR": SEGREDO_ANTIGO}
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
