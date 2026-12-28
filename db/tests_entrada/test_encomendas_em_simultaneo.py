"""Muitas confirmacoes ao mesmo tempo nao param o COM (KAM-452).

Corre o `services/com/src/server.ts` contra o PostgreSQL do *gate*. O defeito era uma
criacao segurar uma ligacao do conjunto e pedir outra para ler o stock: dez assim ao
mesmo tempo ficavam a espera umas das outras, e o COM parava para todas as lojas.

A ordem de chegada nao decide nada aqui. Uma tranca na base prende criacoes com a
ligacao na mao, e o ensaio so avanca quando as conta presas: com a tabela das ofertas
trancada param na primeira leitura; com a linha da oferta trancada param na reserva.

As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import time
import unittest
import uuid

import ligacao
from tests_entrada.encomendas import PRECO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

#: O conjunto do COM: o `max` por omissao do `pg`, que o `server.ts` nao muda.
CONJUNTO = 10
#: Acima dos 5 s que o COM espera por uma ligacao, e abaixo de um bloqueio.
FOLGA = 9

TRANCAR_A_TABELA = "LOCK TABLE platform.offer_terms IN ACCESS EXCLUSIVE MODE"
TRANCAR_A_OFERTA = "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE"


class TestEncomendasEmSimultaneo(EncomendasDoCom):
    def setUp(self) -> None:
        super().setUp()
        # Um caso que falhe bloqueado deixa o COM parado, e os seguintes falhavam por ele.
        if not self.com.vivo() or self.ligacoes("idle in transaction"):
            self.com.parar()
            type(self).com = self.lancar_com(self.segredos)
        self.oferta(stock_quantidade=1_000)
        self.fios = concurrent.futures.ThreadPoolExecutor(120)
        self.addCleanup(self.fios.shutdown, wait=False)

    # --------------------------------------------------------------- a base

    def ligacoes(self, estado: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' AND state = %s", (estado,)
        )
        return int(self.cursor.fetchone()[0])

    def presas(self) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' AND wait_event_type = 'Lock'"
        )
        return int(self.cursor.fetchone()[0])

    @contextlib.contextmanager
    def tranca(self, sql: str, parametros: tuple = ()):
        ligada = ligacao.ligar("admin")
        try:
            ligada.cursor().execute(sql, parametros)
            yield
        finally:
            ligada.rollback()
            ligada.close()

    def prender(self, quantas: int, corpos: list[dict]) -> list[concurrent.futures.Future]:
        """Prende `quantas` criacoes com a ligacao na mao, e so depois lanca as outras.

        As outras esperam por uma ligacao, e o prazo delas nao se gasta a contar as presas.
        """
        pedidos = [self.fios.submit(self.chamar, "create-order", corpo) for corpo in corpos[:quantas]]
        self.assertTrue(
            esperar_por(lambda: self.presas() == quantas, 4, 0.02), f"presas: {self.presas()}{self.com.diagnostico()}"
        )
        return pedidos + [self.fios.submit(self.chamar, "create-order", corpo) for corpo in corpos[quantas:]]

    def respostas(self, pedidos: list[concurrent.futures.Future]) -> list[tuple[int, dict]]:
        feitos, por_fazer = concurrent.futures.wait(pedidos, timeout=25)
        self.assertEqual(
            len(por_fazer), 0,
            f"{len(por_fazer)} de {len(pedidos)} sem resposta; ligacoes idle in transaction: "
            f"{self.ligacoes('idle in transaction')}",
        )
        return [pedido.result() for pedido in pedidos]

    def assert_o_com_responde(self) -> None:
        inicio = time.monotonic()
        codigo, resposta = self.chamar("offer-view", {"sku": SKU})
        self.assertEqual(codigo, 200, resposta)
        self.assertLess(time.monotonic() - inicio, 2)
        self.assertEqual(self.ligacoes("idle in transaction"), 0)

    # --------------------------------------------------------------- ensaios

    def test_concorrente_trinta_e_cem_criacoes_respondem_todas(self) -> None:
        for quantas in (30, 100):
            with self.subTest(quantas=quantas):
                antes = self.contar("orders_mirror")
                corpos = [self.confirmacao() for _ in range(quantas)]
                with self.tranca(TRANCAR_A_TABELA):
                    # O conjunto inteiro nas maos de criacoes antes de qualquer uma ler o stock.
                    pedidos = self.prender(CONJUNTO, corpos)
                for codigo, resposta in self.respostas(pedidos):
                    self.assertEqual(codigo, 200, resposta)
                self.assertEqual(self.contar("orders_mirror") - antes, quantas)
                self.assert_o_com_responde()

    def test_caminho_feliz_com_uma_so_ligacao_livre(self) -> None:
        # Nove presas na reserva deixam o conjunto reduzido a uma ligacao.
        corpos = [self.confirmacao() for _ in range(CONJUNTO - 1)]
        ocupada = self.tenant
        with self.tranca(TRANCAR_A_OFERTA, (ocupada, SKU)):
            presas = self.prender(CONJUNTO - 1, corpos)
            self.nova_loja()
            outra = self.fios.submit(self.criar, self.confirmacao())
            self.assertFalse(outra.result(timeout=FOLGA)["repeticao"])
            self.assertEqual((self.contar("orders_mirror"), self.recibos()), (1, ["concluida"]))
        for codigo, resposta in self.respostas(presas):
            self.assertEqual(codigo, 200, resposta)

    def envelhecer_os_recibos(self) -> None:
        """Um recibo `em_curso` so se retoma passados dois minutos: o ensaio nao os espera."""
        self.cursor.execute(
            "UPDATE platform.order_intents SET criado_at = criado_at - interval '3 minutes' WHERE tenant_id = %s",
            (self.tenant,),
        )

    def test_timeout_a_tranca_que_nunca_se_solta_nao_para_as_outras_lojas(self) -> None:
        """KAM-539: mais pedidos presos do que ligacoes. Cada um desiste a tempo, e outra loja e servida."""
        presa, corpos = self.tenant, [self.confirmacao() for _ in range(CONJUNTO + 5)]
        with self.tranca(TRANCAR_A_OFERTA, (presa, SKU)):
            inicio = time.monotonic()
            pedidos = self.prender(CONJUNTO, corpos)
            self.nova_loja()
            outra = self.fios.submit(self.chamar, "offer-view", {"sku": SKU})
            self.assertEqual(outra.result(timeout=FOLGA)[0], 200)
            # A tranca continua presa: as respostas sao todas de «ocupado», e nenhuma de recusa.
            respostas = self.respostas(pedidos)
            self.assertEqual({(c, r.get("erro")) for c, r in respostas}, {(503, "UPSTREAM_DOWN")})
            self.assertGreater(time.monotonic() - inicio, 5, "a criacao tenta a segunda transaccao duas vezes")
            self.tenant = presa
            self.assert_o_com_responde()
            self.assertEqual(self.contar("orders_mirror"), 0)
        # Nos dois minutos do recibo, repetir ainda responde «nao sei»: nem recusa, nem segunda encomenda.
        self.assertEqual(self.chamar("create-order", corpos[0]), (504, {"tipo": "erro", "erro": "UPSTREAM_TIMEOUT"}))
        self.envelhecer_os_recibos()
        for corpo in corpos:
            self.assertFalse(self.criar(corpo)["repeticao"])
            self.assertTrue(self.criar(corpo)["repeticao"])
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (len(corpos),) * 2)

    def test_transitoria_a_tranca_solta_se_entre_as_duas_tentativas(self) -> None:
        corpo = self.confirmacao()
        with self.tranca(TRANCAR_A_OFERTA, (self.tenant, SKU)):
            [pedido] = self.prender(1, [corpo])
            time.sleep(4)
        self.assertEqual([codigo for codigo, _ in self.respostas([pedido])], [200])
        self.assertTrue(self.criar(corpo)["repeticao"])
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (1, ["concluida"]))

    def test_timeout_o_conjunto_ocupado_recusa_a_tempo_e_depois_serve(self) -> None:
        """KAM-452: quem nao chega a ter ligacao em 5 s ouve «ocupado», e nao fica recibo dele."""
        corpos = [self.confirmacao() for _ in range(4 * CONJUNTO)]
        with self.tranca(TRANCAR_A_OFERTA, (self.tenant, SKU)):
            escrito = len(self.com.linhas())
            respostas = self.respostas(self.prender(CONJUNTO, corpos))
        self.assertEqual({(c, r.get("erro")) for c, r in respostas}, {(503, "UPSTREAM_DOWN")})
        registo = {str(linha.get("error_code", "")).split(":")[0] for linha in self.com.linhas()[escrito:]}
        self.assertLessEqual({"ligacao_da_base_indisponivel", "base_ocupada"}, registo)
        self.assertEqual(self.contar("orders_mirror"), 0)
        self.envelhecer_os_recibos()
        self.assertFalse(self.criar(corpos[-1])["repeticao"])
        self.assert_o_com_responde()

    def test_a_primeira_transaccao_presa_nao_se_le_como_pedido_invalido(self) -> None:
        """KAM-539: a leitura da oferta parada responde «ocupado», e nada fica escrito."""
        corpo = self.confirmacao()
        with self.tranca(TRANCAR_A_TABELA):
            self.assertEqual(self.chamar("create-order", corpo), (503, {"erro": "UPSTREAM_DOWN"}))
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, []))
        self.assertFalse(self.criar(corpo)["repeticao"])

    def test_validacao_o_preco_muda_durante_o_pico(self) -> None:
        corpos = [self.confirmacao() for _ in range(30)]
        self.oferta(preco_minor=PRECO + 1)
        with self.tranca(TRANCAR_A_TABELA):
            pedidos = self.prender(CONJUNTO, corpos)
        self.assertEqual({resposta["erro"] for _, resposta in self.respostas(pedidos)}, {"PRICE_CHANGED"})
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, []))

    def test_permanente_o_stock_acaba_durante_o_pico(self) -> None:
        self.oferta(stock_quantidade=4)
        corpos = [self.confirmacao() for _ in range(30)]
        with self.tranca(TRANCAR_A_TABELA):
            pedidos = self.prender(CONJUNTO, corpos)
        recebidas = [resposta.get("erro", codigo) for codigo, resposta in self.respostas(pedidos)]
        self.assertEqual((recebidas.count(200), recebidas.count("OUT_OF_STOCK")), (4, 26))
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (4, 4))
        self.assert_o_com_responde()

    def test_uma_encomenda_prende_os_artigos_pela_ordem_dos_bytes(self) -> None:
        """KAM-501: a do consumo e a da libertacao. Com outra, duas encomendas dos mesmos artigos matam-se."""
        # Nos bytes, `Zebra` vem antes de `abacate` e o `A` largo antes da maca. No carrinho vao ao contrario.
        skus = ["\U0001f34e", "abacate", "\uff21gua", "Zebra"]
        for sku in skus:
            self.cursor.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
                "  stock_quantidade, estado) VALUES (%s, %s, 'Produto', 'fixo', %s, 'garantido', 9, 'publicado')",
                (self.tenant, sku, PRECO),
            )
        for primeiro, segundo in (("Zebra", "abacate"), ("\uff21gua", "\U0001f34e")):
            with self.subTest(primeiro=primeiro):
                rascunho = {
                    "contact_id": self.contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
                    "entrega_modo": "levantamento", "linhas": [{"sku": sku, "qty": 1} for sku in (segundo, primeiro)],
                }
                codigo, proposta = self.chamar("propose-cart", rascunho)
                self.assertEqual(codigo, 200, proposta)
                corpo = {**rascunho, "cart_id": proposta["valor"]["cart_id"],
                         "total_esperado_minor": proposta["valor"]["total_minor"]}
                with self.tranca(TRANCAR_A_OFERTA, (self.tenant, primeiro)):
                    pedidos = self.prender(1, [corpo])
                    self.cursor.execute(f"{TRANCAR_A_OFERTA} SKIP LOCKED", (self.tenant, segundo))
                    self.assertEqual(len(self.cursor.fetchall()), 1, "prendeu o segundo antes do primeiro")
                self.assertEqual([codigo for codigo, _ in self.respostas(pedidos)], [200])

    def test_parcial_a_leitura_falha_a_meio_e_a_ligacao_volta(self) -> None:
        corpos = [self.confirmacao() for _ in range(CONJUNTO)]
        with self.tranca(TRANCAR_A_TABELA):
            pedidos = self.prender(CONJUNTO, corpos)
            self.cursor.execute(
                "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                "WHERE application_name = 'com' AND wait_event_type = 'Lock'"
            )
            self.assertEqual({codigo for codigo, _ in self.respostas(pedidos)}, {503})
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, []))
        self.assert_o_com_responde()
        self.assertFalse(self.criar(corpos[0])["repeticao"])


if __name__ == "__main__":
    unittest.main()
