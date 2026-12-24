"""KAM-426 — a quantidade que o cliente escreveu, do texto ao carrinho e ao resumo.

Um erro aqui nao tem barreira a frente: o total e um *fact* do backend, certo para o
carrinho errado (achado 2 da `ANALISE-34`). O que o cliente confirma e o resumo, e por
isso ele diz a quantidade; o que nao se percebe pergunta-se, e nao se adivinha.
"""

from __future__ import annotations

import asyncio
import unittest
import uuid
from typing import Any

import test_carrinho_entre_turnos as tc
from kamba_agr.guardas import mensagem_do_cliente
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.tls.vendedor import QUANTIDADE_MAXIMA
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.quantidade import ler_quantidade
from test_vendedor import _Conversa, estado_de

CATALOGO = (
    Produto("SKU-100", "Camisa Azul", "fixo", 1_250_000, 500),
    Produto("SKU-700", "iPhone 13 Preto", "fixo", 50_000_000, 40),
)


QUANTAS = nos_mod.TEXTOS_DA_ENCOMENDA["quantas_unidades"]
CAMISA = "Camisa Azul"
PERGUNTA = "pergunta"

#: `(o que o cliente escreveu, o artigo, a quantidade)`; `None` e «nao disse».
LEITURAS = (
    ("quero 200 camisas", CAMISA, 200),
    ("200 camisas", CAMISA, 200),
    ("comprar duas camisas", CAMISA, 2),
    ("3 duzias", CAMISA, 36),
    ("quero 3 dúzias de camisas", CAMISA, 36),
    ("meia duzia", CAMISA, 6),
    ("uma dúzia e meia", CAMISA, 18),
    ("duzia de camisas", CAMISA, 12),
    ("quero 1.000 camisas", CAMISA, 1000),
    ("quero 1 000 camisas", CAMISA, 1000),
    ("mil camisas", CAMISA, 1000),
    ("2 mil camisas", CAMISA, 2000),
    ("vinte e cinco camisas", CAMISA, 25),
    ("quero vinte cinco", CAMISA, 25),
    ("cento e vinte camisas", CAMISA, 120),
    ("quero comprar a camisa azul numero 5", CAMISA, None),
    ("quero comprar a camisa azul nº 5", CAMISA, None),
    ("quero comprar a camisa azul tamanho 38", CAMISA, None),
    ("quero comprar a camisa azul, moro no 12", CAMISA, None),
    ("quero a camisa azul para as 18 horas", CAMISA, None),
    ("quero comprar a camisa azul de 2 bolsos", CAMISA, None),
    ("quero a camisa azul as 14h30", CAMISA, None),
    ("quero a camisa azul até 5000 kz", CAMISA, None),
    ("quero 3 camisas", CAMISA, 3),
    ("levar 5 unidades da camisa azul", CAMISA, 5),
    ("da-me 4 garrafas", CAMISA, 4),
    ("quero camisas", CAMISA, None),
    ("quero a camisa azul", CAMISA, None),
    ("quero comprar camisa azul 5", CAMISA, PERGUNTA),
    ("quero 3 camisas e 5 unidades", CAMISA, PERGUNTA),
    ("quero 2 ou 3 camisas", CAMISA, PERGUNTA),
    ("0 camisas", CAMISA, PERGUNTA),
    ("quero 1,5 camisas", CAMISA, PERGUNTA),
    ("quero 100000 camisas", CAMISA, PERGUNTA),
    ("quero um iphone 13", "iPhone 13 Preto", 1),
    ("quero 13 iphone 13", "iPhone 13 Preto", 13),
    ("quero comprar iphone 13", "iPhone 13 Preto", None),
    ("2x camisa azul", CAMISA, 2),
    ("camisa azul x3", CAMISA, 3),
    ("quero varias camisas", CAMISA, PERGUNTA),
    ("queria umas 20 camisas", CAMISA, 20),
    ("preciso de 200 camisas", CAMISA, 200),
    ("quero a camisa azul\n200", CAMISA, PERGUNTA),
    ("camisa azul, 3", CAMISA, PERGUNTA),
    ("sim, duas", CAMISA, 2),
    ("são 3", CAMISA, PERGUNTA),
    ("quero uma camisa azul e duas calças", CAMISA, PERGUNTA),
    ("quero 2 camisas para o meu amigo", CAMISA, 2),
    ("quero uma camisa azul para um amigo", CAMISA, 1),
    ("quero duas", CAMISA, 2),
    ("dois", CAMISA, 2),
    ("2", CAMISA, 2),
    ("quero comprar água 500 ml", "Água", None),
    ("quero 6 garrafas de agua de 500ml", "Água", 6),
    ("quero 2 pares de meias", "Meias", 2),
    ("um par de meias", "Meias", 1),
    ("quero 2 sacos de 25 kg de arroz", "Arroz", 2),
    ("quero comprar uma camisa azul, o meu numero e 923456789", CAMISA, 1),
    ("boa tarde quero comprar duas", CAMISA, 2),
    ("3 pares", CAMISA, 3),
    ("trinta e duas camisas", CAMISA, 32),
    ("quero 5 kg de arroz", "Arroz", 5),
    ("quero arroz de 5 kg", "Arroz", None),
    ("ate 10 unidades", CAMISA, 10),
    ("quero as 3 camisas", CAMISA, 3),
    ("quero 2, tamanho 42", CAMISA, 2),
    ("quero dois tamanho L", CAMISA, 2),
    ("quero 100", CAMISA, 100),
    ("quero camisa azul e preciso para 3 pessoas", CAMISA, None),
    ("um cento de camisas", CAMISA, 100),
    ("compro duas camisas dia 5", CAMISA, 2),
    ("quero encomendar 12 camisas para dia 24 de dezembro", CAMISA, 12),
    ("quero uma", CAMISA, 1),
    ("quero o SKU-100", CAMISA, None),
    ("quero 2-3 camisas", CAMISA, PERGUNTA),
    ("queria comprar umas camisas", CAMISA, PERGUNTA),
    # A revisao adversarial: a pontuacao, o rotulo, e os numeros que contam outra coisa.
    ("quero camisa azul, tam: 38", CAMISA, None),
    ("quero camisa azul (tam. 38)", CAMISA, None),
    ("quero camisa azul nr. 38", CAMISA, None),
    ("quero camisa azul n. 5", CAMISA, None),
    ("quero camisa azul, 38", CAMISA, PERGUNTA),
    ("quero camisa azul (38)", CAMISA, PERGUNTA),
    ("quero camisa azul. Talatona, 25", CAMISA, PERGUNTA),
    ("quero camisa azul, 4 de fevereiro", CAMISA, None),
    ("quero camisa azul ate 5000", CAMISA, None),
    ("quero levar as 5 da tarde camisa azul", CAMISA, None),
    ("quero camisa azul mais 2000 de entrega", CAMISA, PERGUNTA),
    ("quero camisa azul, sao 10 pessoas", CAMISA, PERGUNTA),
    ("quero camisa azul, tenho 5000 paus", CAMISA, None),
    ("quero 2 dz de camisas", CAMISA, 24),
    ("quero trez camisas", CAMISA, 3),
    ("quero 2camisas", CAMISA, 2),
    ("quero duas camisas M e 1 L", CAMISA, PERGUNTA),
    ("quero 2 camisas M, 3 L", CAMISA, PERGUNTA),
    ("quero 3 camisas azuis e 2 brancas", CAMISA, PERGUNTA),
    ("quero 2 a 3 camisas", CAMISA, PERGUNTA),
    ("quero 3+2 camisas", CAMISA, PERGUNTA),
    ("quero entre 5 e 10 camisas", CAMISA, PERGUNTA),
    ("quero 5 camisas mas afinal 3", CAMISA, PERGUNTA),
    ("nao sao 5 camisas", CAMISA, PERGUNTA),
    ("quero 2 cores da camisa azul", CAMISA, PERGUNTA),
    ("quero 20000 camisas", CAMISA, PERGUNTA),
)


class TestQueroPedir(unittest.TestCase):
    """KAM-471: perguntamos «Quer pedir?», e quem responde com a mesma palavra compra."""

    def test_pedir_com_numero_ou_sozinho_e_uma_compra(self) -> None:
        for texto, unidades in (
            ("quero pedir 2", 2), ("pedir duas", 2), ("queria pedir 3 camisas", 3),
            ("quero pedir", None), ("Sim, quero pedir", None), ("pedir esse", None),
            ("quero pedir uma camisa azul", 1), ("queria pedir a camisa azul", None),
        ):
            with self.subTest(texto):
                self.assertEqual(nos_mod.intencao_por_regras(texto), "comprar")
                self.assertEqual(ler_quantidade(texto).valor, unidades)

    def test_pedir_outra_coisa_nao_e(self) -> None:
        for texto in (
            "pedir ajuda", "quero pedir desculpa", "quero pedir a factura", "queria pedir o reembolso",
            "quero pedir 2 fotos", "quero pedir uma informação", "posso pedir?", "quero pedir um favor",
            "acabei de pedir 2 arroz, qual é o estado do pedido?", "quanto custa pedir 2 arroz?",
            "ainda não consegui pedir 2 arroz", "quero pedir 10% de desconto no arroz",
            "queria pedir 2 facturas", "quero pedir o vosso contacto", "quero pedir 2 camisas, já paguei",
        ):
            with self.subTest(texto):
                self.assertNotEqual(nos_mod.intencao_por_regras(texto), "comprar")

    def test_na_conversa_junta_ao_carrinho(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        self.assertIn("Quer pedir?", conversa.saida.textos[-1])
        final = conversa.turno("quero pedir 2")
        self.assertEqual([l["qty"] for l in final["cart"]["linhas"]], [2])

    def test_com_o_carrinho_a_vista_pedir_nao_muda_as_unidades(self) -> None:
        for varias in (False, True):
            for texto in ("pedir", "sim, quero pedir"):
                with self.subTest(texto, varias=varias):
                    conversa = _Conversa(jornada=True, varias_linhas=varias)
                    conversa.turno("quero comprar 3 camisa azul")
                    final = conversa.turno(texto)
                    self.assertEqual([l["qty"] for l in final["cart"]["linhas"]], [3])


class TestLerQuantidade(unittest.TestCase):
    def test_a_tabela(self) -> None:
        for texto, artigo, esperado in LEITURAS:
            with self.subTest(texto=texto):
                leitura = ler_quantidade(texto, artigo)
                self.assertEqual(PERGUNTA if leitura.duvida else leitura.valor, esperado)

    def test_o_tecto_e_o_do_carrinho(self) -> None:
        self.assertEqual(ler_quantidade(f"quero {QUANTIDADE_MAXIMA}").valor, QUANTIDADE_MAXIMA)
        self.assertTrue(ler_quantidade(f"quero {QUANTIDADE_MAXIMA + 1}").duvida)


def conversa(**portas: Any) -> _Conversa:
    portas.setdefault("backend", BackendDeEnsaio(catalogo=CATALOGO))
    return _Conversa(**portas)


class TestQuantidadeNoCarrinho(unittest.TestCase):
    """Do texto ao `qty` do `propose_cart`, com e sem a flag da jornada."""

    def _qty(self, texto: str, **portas: Any) -> Any:
        final = conversa(**portas).turno(texto)
        carrinho = final.get("cart")
        return carrinho["items"][0][1] if carrinho else final["avisos"]

    def test_as_quantidades_que_se_liam_mal(self) -> None:
        for texto, esperado in (
            ("quero 200 camisas azuis, a camisa azul", 200),
            ("quero comprar duas camisas azul", 2),
            ("quero comprar 3 duzias de camisa azul", 36),
            ("quero comprar 3 dúzias da camisa azul", 36),
            ("quero comprar meia duzia de camisa azul", 6),
            ("quero comprar uma dúzia e meia da camisa azul", 18),
            ("quero comprar vinte e cinco camisa azul", 25),
            ("quero duzentas unidades da camisa azul", 200),
            ("quero 1 camisa azul", 1),
        ):
            for jornada in (False, True):
                with self.subTest(texto=texto, jornada=jornada):
                    self.assertEqual(self._qty(texto, jornada=jornada), esperado)


    def test_o_que_nao_e_compra_continua_a_nao_ser(self) -> None:
        for texto in (
            "tem 3 camisas azul?",
            "quanto custam 2 camisa azul",
            "camisa azul numero 5",
        ):
            with self.subTest(texto=texto):
                self.assertIsNone(conversa().turno(texto).get("cart"))

    def test_o_resumo_que_se_confirma_diz_a_quantidade(self) -> None:
        for texto, dito in (
            ("quero comprar 3 dúzias da camisa azul", "Camisa Azul - 36 unidades"),
            ("quero comprar a camisa azul", "Camisa Azul - 1 unidade\n"),
        ):
            for jornada in (False, True):
                with self.subTest(texto=texto, jornada=jornada):
                    c = conversa(jornada=jornada)
                    c.turno(texto)
                    enviado, _, botoes = c.saida.enviadas[-1]
                    self.assertIn(dito, enviado)
                    self.assertTrue(botoes[0].startswith("confirm:"))

    def test_um_botao_velho_mostra_o_carrinho_com_a_quantidade(self) -> None:
        c = tc.Conversa()
        c.turno("quero comprar 2 camisa azul")
        c.turno("quero comprar 3 camisa azul")
        c.turno(botao="confirm:de-uma-mensagem-antiga")
        self.assertIn("Camisa Azul - 3 unidades", c.saida.textos[-1])

    def test_o_preco_que_muda_mostra_o_carrinho_com_a_quantidade(self) -> None:
        c = tc.Conversa()
        cart_id = c.turno("quero comprar 2 camisa azul")["cart"]["cart_id"]
        c.com.preco_minor += 100
        c.turno(botao=f"confirm:{cart_id}")
        self.assertIn("Camisa Azul - 2 unidades", c.saida.textos[-1])

    def test_um_carrinho_de_antes_do_ticket_continua_a_mostrar_se(self) -> None:
        c = tc.Conversa()
        final = c.turno("quero comprar 2 camisa azul")
        antigo = {k: v for k, v in final["cart"].items() if k != "ofertas"}
        asyncio.run(c.grafo.aupdate_state(c.config, {"cart": antigo}, as_node="send"))
        c.turno(botao="confirm:de-uma-mensagem-antiga")
        self.assertIn("Total:", c.saida.textos[-1])


class TestPerguntar(unittest.TestCase):
    """Uma quantidade que nao se percebe pergunta-se, e a resposta curta completa-a."""

    def test_pergunta_e_nao_propoe_carrinho(self) -> None:
        for texto in (
            "quero comprar camisa azul 5",
            "quero comprar 2 ou 3 camisa azul",
            "quero comprar umas camisa azul",
            "quero comprar 0 camisa azul",
        ):
            for jornada in (False, True):
                with self.subTest(texto=texto, jornada=jornada):
                    c = conversa(jornada=jornada)
                    final = c.turno(texto)
                    self.assertIsNone(final.get("cart"))
                    self.assertIn(QUANTAS, c.saida.textos[-1])
                    self.assertIn("Camisa Azul", c.saida.textos[-1])
                    self.assertIsNone(c.backend.chamadas.get("propose_cart"))

    def test_a_resposta_completa_a_compra(self) -> None:
        for resposta, esperado in (
            ("200", 200), ("duas", 2), ("3 dúzias", 36), ("5 unidades", 5), ("quero 4", 4),
            ("são 7", 7), ("2 dessas", 2), ("5 camisa azul", 5),
        ):
            for jornada in (False, True):
                with self.subTest(resposta=resposta, jornada=jornada):
                    c = conversa(jornada=jornada)
                    c.turno("quero comprar camisa azul 5")
                    final = c.turno(resposta)
                    self.assertEqual(final["cart"]["items"], (("SKU-100", esperado),))
                    self.assertFalse((final.get("ultima_oferta") or {}).get("quantidade_por_dizer"))

    def test_a_resposta_sem_numero_volta_a_perguntar_e_nunca_da_uma(self) -> None:
        for resposta in ("sim", "quero", "umas 2 ou 3"):
            for jornada in (False, True):
                with self.subTest(resposta=resposta, jornada=jornada):
                    c = conversa(jornada=jornada)
                    c.turno("quero comprar camisa azul 5")
                    final = c.turno(resposta)
                    self.assertIsNone(final.get("cart"))
                    self.assertIn(QUANTAS, c.saida.textos[-1])
                    self.assertEqual(c.turno("6")["cart"]["items"], (("SKU-100", 6),))

    def test_as_respostas_de_quem_fala_normalmente(self) -> None:
        for resposta, esperado in (
            ("só 1", 1), ("só uma", 1), ("somente 2", 2), ("apenas duas", 2), ("as 2", 2),
            ("vou levar 5", 5), ("eram 5", 5), ("acho que 5", 5), ("já disse, 5", 5),
            ("5 garrafas", 5), ("5, por favor obrigado", 5), ("cinco camisas por favor", 5),
        ):
            with self.subTest(resposta=resposta):
                c = conversa()
                c.turno("quero comprar camisa azul 5")
                self.assertEqual(c.turno(resposta)["cart"]["items"], (("SKU-100", esperado),))
        for textos in (("2", "obrigado"), ("bom dia", "2")):
            with self.subTest(textos=textos):
                c = conversa()
                c.turno("quero comprar camisa azul 5")
                self.assertEqual(lote(c, *textos)["cart"]["items"], (("SKU-100", 2),))

    def test_acima_do_maximo_diz_se_e_oferece_a_loja(self) -> None:
        for texto in ("quero comprar 20000 camisa azul", "quero comprar 12345678 camisa azul"):
            for jornada in (False, True):
                with self.subTest(texto=texto, jornada=jornada):
                    c = conversa(jornada=jornada)
                    final = c.turno(texto)
                    self.assertIsNone(final.get("cart"))
                    self.assertIn(nos_mod.TEXTOS_DA_ENCOMENDA["acima_do_maximo"], c.saida.textos[-1])
                    self.assertNotIn(QUANTAS, c.saida.textos[-1])
                    self.assertIn(nos_mod.BOTAO_HUMANO, c.saida.enviadas[-1][2])
                    self.assertEqual(c.turno("30")["cart"]["items"], (("SKU-100", 30),))

    def test_sem_stock_nenhum_nao_se_volta_a_perguntar(self) -> None:
        c = _Conversa(backend=BackendDeEnsaio(catalogo=(Produto("SKU-600", "Sapato", "fixo", 900_000, 0),)))
        c.turno("quero comprar sapato")
        self.assertNotIn("quantidade_por_dizer", c.turno("quero comprar sapato").get("ultima_oferta") or {})

    def test_uma_queixa_nao_troca_o_carrinho(self) -> None:
        for queixa in (
            "2 camisa azul nao chegaram", "2 camisa azul vieram rasgadas", "3 camisa azul erradas",
            "manda 2 fotos da camisa azul", "duas perguntas sobre a camisa azul",
            "10 clientes reclamaram da camisa azul", "2 pessoas querem camisa azul",
            "mil desculpas", "preciso de 5 minutos", "3 vezes tentei ligar",
            "quero 2 camisa azul ja paguei",
        ):
            with self.subTest(queixa=queixa):
                c = conversa()
                c.turno("quero comprar 5 camisa azul")
                propostas = c.backend.chamadas.get("propose_cart")
                carrinho = c.turno(queixa).get("cart") or {}
                self.assertEqual(c.backend.chamadas.get("propose_cart"), propostas)
                self.assertIn([tuple(i) for i in carrinho.get("items", ())], ([], [("SKU-100", 5)]))

    def test_mudar_de_assunto_larga_a_pergunta(self) -> None:
        for meio in ("cancelar", "tem iphone 13?", "quero falar com uma pessoa"):
            with self.subTest(meio=meio):
                c = conversa()
                c.turno("quero comprar camisa azul 5")
                final = c.turno(meio)
                self.assertIsNone(final.get("ultima_oferta"))

    def test_a_pergunta_expira_com_o_prazo_do_carrinho(self) -> None:
        relogio = tc.tv.Relogio()
        c = conversa(relogio=relogio)
        c.turno("quero comprar camisa azul 5")
        relogio.avancar(nos_mod.TTL_DO_CARRINHO_S + 1)
        self.assertIsNone(c.turno("200").get("cart"))

    def test_sem_stock_que_chegue_aceita_outro_numero(self) -> None:
        for jornada in (False, True):
            with self.subTest(jornada=jornada):
                c = conversa(jornada=jornada)
                final = c.turno("quero comprar 501 camisa azul")
                self.assertIn("OUT_OF_STOCK", final["avisos"])
                self.assertEqual(c.turno("500")["cart"]["items"], (("SKU-100", 500),))


class TestQuantidadeDepoisDoCarrinho(unittest.TestCase):
    """«quero comprar camisa» e, um minuto depois, «2 unidades»: outro turno, o mesmo artigo.

    Medido em `staging` a 2026-12-23: a segunda ia a pesquisa, dizia «nao encontrei», e o
    cliente confirmou uma unidade a pensar em duas.
    """

    def _com_carrinho(self, artigo: str = "camisa azul", **portas: Any) -> _Conversa:
        c = conversa(jornada=True, **portas)
        self.assertEqual([q for _, q in c.turno(f"quero comprar {artigo}")["cart"]["items"]], [1])
        return c

    def test_a_quantidade_corrige_o_carrinho(self) -> None:
        for texto, esperado in (
            ("2 unidades", 2), ("2", 2), ("duas", 2), ("quero 3", 3), ("3 dúzias", 36),
            ("afinal 4", 4), ("2 unidades por favor", 2), ("200 unidades", 200),
            ("não, 2 unidades", 2), ("2 unidades?", 2),
        ):
            with self.subTest(texto=texto):
                c = self._com_carrinho()
                pesquisas = c.backend.chamadas["search_catalog"]
                self.assertEqual(c.turno(texto)["cart"]["items"], (("SKU-100", esperado),))
                self.assertEqual(c.backend.chamadas["search_catalog"], pesquisas)
                self.assertIn(f"{esperado} unidades", c.saida.textos[-1])

    def test_o_botao_da_quantidade_antiga_nao_cria_encomenda(self) -> None:
        c = conversa(jornada=True)
        antigo = c.turno("quero comprar camisa azul")["cart"]["cart_id"]
        novo = c.turno("2 unidades")["cart"]["cart_id"]
        self.assertNotEqual(novo, antigo)
        final = c.turno(f"confirm:{antigo}", tipo="interactive")
        self.assertIsNone(c.backend.chamadas.get("criar_pedido"))
        self.assertEqual([tuple(i) for i in final["cart"]["items"]], [("SKU-100", 2)])
        c.turno(f"confirm:{novo}", tipo="interactive")
        self.assertEqual(c.backend.chamadas["criar_pedido"], 1)

    def test_o_que_nao_se_percebe_pergunta_se(self) -> None:
        for texto in ("mais 2 unidades", "quero mais duas", "2 ou 3 unidades"):
            for resposta in ("3", "não, 3"):
                with self.subTest(texto=texto, resposta=resposta):
                    c = self._com_carrinho()
                    c.turno(texto)
                    self.assertIn(QUANTAS, c.saida.textos[-1])
                    self.assertEqual(c.backend.chamadas["propose_cart"], 1)
                    self.assertEqual(c.turno(resposta)["cart"]["items"], (("SKU-100", 3),))

    def test_depois_de_ver_o_preco_a_quantidade_e_a_compra(self) -> None:
        c = conversa(jornada=True)
        c.turno("tem camisa azul?")
        self.assertEqual(c.turno("2 unidades")["cart"]["items"], (("SKU-100", 2),))

    def test_a_quantidade_e_do_artigo_mostrado_por_ultimo(self) -> None:
        c = self._com_carrinho()
        c.turno("tem iphone 13?")
        self.assertEqual(c.turno("2 unidades")["cart"]["items"], (("SKU-700", 2),))

    def test_uma_palavra_do_nome_volta_a_pesquisar(self) -> None:
        """«galaxy» esta no nome da capa, e «perfume 212» e outro perfume."""
        catalogo = (
            Produto("SKU-1", "Capa Galaxy", "fixo", 300_000, 50),
            Produto("SKU-2", "Galaxy", "fixo", 500_000, 50),
            Produto("SKU-3", "Perfume 100", "fixo", 300_000, 50),
            Produto("SKU-4", "Perfume 212", "fixo", 500_000, 50),
        )
        for primeiro, segundo, linha in (
            ("capa", "quero comprar 2 galaxy", ("SKU-2", 2)),
            ("capa", "quero um galaxy", ("SKU-2", 1)),
            ("perfume 100", "quero comprar perfume 212", ("SKU-4", 1)),
            ("perfume 100", "quero comprar 2 perfume 212", ("SKU-4", 2)),
        ):
            with self.subTest(segundo=segundo):
                c = self._com_carrinho(primeiro, backend=BackendDeEnsaio(catalogo=catalogo))
                self.assertEqual(c.turno(segundo)["cart"]["items"], (linha,))

    def test_o_que_nao_e_a_quantidade_nao_mexe_no_carrinho(self) -> None:
        for texto in ("às 15", "obrigado", "tem 2 unidades de sapato?", "2 horas"):
            with self.subTest(texto=texto):
                c = self._com_carrinho()
                c.turno(texto)
                self.assertEqual(c.backend.chamadas["propose_cart"], 1)

    def test_depois_da_encomenda_nao_se_propoe_outra(self) -> None:
        c = conversa(jornada=True)
        carrinho = c.turno("quero comprar camisa azul")["cart"]["cart_id"]
        c.turno(f"confirm:{carrinho}", tipo="interactive")
        self.assertEqual(c.backend.chamadas["criar_pedido"], 1)
        c.turno("2 unidades")
        self.assertEqual(c.backend.chamadas["propose_cart"], 1)

    def test_um_carrinho_vencido_nao_se_corrige(self) -> None:
        relogio = tc.tv.Relogio()
        c = self._com_carrinho(relogio=relogio)
        relogio.avancar(nos_mod.TTL_DO_CARRINHO_S + 1)
        c.turno("2 unidades")
        self.assertEqual(c.backend.chamadas["propose_cart"], 1)


def lote(c: _Conversa, *textos: str) -> dict[str, Any]:
    """Um turno com varias mensagens, com os ids que o `turno.py` lhe da."""
    entrada = estado_de(textos[0], tenant_id=c.tenant, contact_id=c.contacto)
    ids = [f"m-{uuid.uuid4()}" for _ in textos]
    entrada["messages"] = [mensagem_do_cliente(t, i) for t, i in zip(textos, ids)]
    entrada["mensagens_do_turno"] = tuple(ids)
    return asyncio.run(c.grafo.ainvoke(entrada, c.config))


class TestMensagensSeguidas(unittest.TestCase):
    """Um lote coalescido (< 1,5 s) le-se inteiro, e nao so a ultima mensagem."""

    def test_o_artigo_e_a_quantidade_em_duas_mensagens(self) -> None:
        for textos, esperado in (
            (("quero comprar a camisa azul", "200 unidades"), 200),
            (("bom dia", "200 camisa azul"), 200),
            (("quero a camisa azul", "duas"), 2),
            (("ola", "bom dia", "quero comprar 3 camisa azul", "obrigado"), 3),
            (("quero comprar 2 camisa azul", "é para o meu irmão"), 2),
            (("camisa azul", "3 unidades"), 3),
            (("quero duas", "da camisa azul"), 2),
        ):
            for jornada in (False, True):
                with self.subTest(textos=textos, jornada=jornada):
                    final = lote(conversa(jornada=jornada), *textos)
                    self.assertEqual(final["cart"]["items"], (("SKU-100", esperado),))

    def test_um_botao_prevalece_sobre_o_texto_do_lote(self) -> None:
        c = conversa()
        carrinho = c.turno("quero comprar 2 camisa azul")["cart"]["cart_id"]
        entrada = estado_de(f"confirm:{carrinho}", tenant_id=c.tenant, contact_id=c.contacto)
        ids = ("m-texto", "m-botao")
        entrada["messages"] = [
            mensagem_do_cliente("quero comprar 9 camisa azul", ids[0]),
            mensagem_do_cliente(f"confirm:{carrinho}", ids[1]),
        ]
        entrada["mensagens_do_turno"] = ids
        entrada["input_kind"] = "interactive"
        final = asyncio.run(c.grafo.ainvoke(entrada, c.config))
        self.assertEqual(final["intent"], "confirmar")
        self.assertEqual(c.backend.chamadas["propose_cart"], 1)
        self.assertEqual(c.backend.chamadas["criar_pedido"], 1)

    def test_quantidades_que_discordam_perguntam_se(self) -> None:
        c = conversa()
        self.assertIsNone(lote(c, "quero comprar 2 camisa azul", "3").get("cart"))
        self.assertIn(QUANTAS, c.saida.textos[-1])

    def test_um_numero_sozinho_na_segunda_mensagem_pode_ser_o_tamanho(self) -> None:
        for segunda in ("38", "200", "Zango 3"):
            with self.subTest(segunda=segunda):
                c = conversa()
                self.assertIsNone(lote(c, "quero comprar camisa azul", segunda).get("cart"))
                self.assertIn(QUANTAS, c.saida.textos[-1])

    def test_um_pagamento_e_uma_compra_no_mesmo_lote_nao_perdem_nenhum(self) -> None:
        """O dinheiro primeiro, e diz-se que a compra se repita."""
        for textos in (
            ("quero comprar 2 camisa azul", "ja paguei"),
            ("ja paguei", "quero comprar 2 camisa azul"),
            ("3 camisa azul", "o meu pedido K7H3Q1AB ja saiu?"),
        ):
            with self.subTest(textos=textos):
                c = conversa()
                final = lote(c, *textos)
                self.assertIn(final["intent"], ("pagamento_estado", "encomenda"))
                self.assertIsNone(final.get("cart"))
                self.assertIn(nos_mod.TEXTOS_DA_ENCOMENDA["compra_por_repetir"], c.saida.textos[-1])

    def test_o_que_vem_depois_do_cancelar_nao_se_perde(self) -> None:
        c = conversa()
        self.assertEqual(lote(c, "cancela", "3 camisa azul")["cart"]["items"], (("SKU-100", 3),))
        self.assertEqual(lote(c, "cancela", "ja paguei")["intent"], "pagamento_estado")
        self.assertEqual(lote(c, "cancela", "K7H3Q1AB")["intent"], "encomenda")

    def test_sim_e_uma_compra_depois_do_colega_e_uma_compra(self) -> None:
        c = conversa()
        lote(c, "qual e a capital de franca")
        final = lote(c, "sim", "quero comprar 2 camisa azul")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 2),))

    def test_uma_mensagem_de_outro_turno_nao_entra(self) -> None:
        """A de uma passagem a humano fica na janela sem resposta nossa a seguir."""
        c = conversa()
        entrada = estado_de("x", tenant_id=c.tenant, contact_id=c.contacto)
        entrada["messages"] = [
            mensagem_do_cliente("quero falar com uma pessoa", "m-ontem"),
            mensagem_do_cliente("quero comprar 2 camisa azul", "m-hoje"),
        ]
        entrada["mensagens_do_turno"] = ("m-hoje",)
        final = asyncio.run(c.grafo.ainvoke(entrada, c.config))
        self.assertEqual(final["cart"]["items"], (("SKU-100", 2),))

    def test_cancelar_e_pedir_outra_coisa_faz_as_duas(self) -> None:
        c = conversa()
        antigo = lote(c, "quero comprar 5 camisa azul")["cart"]["cart_id"]
        final = lote(c, "cancela", "quero comprar 2 iphone 13")
        self.assertEqual(final["cart"]["items"], (("SKU-700", 2),))
        self.assertNotEqual(final["cart"]["cart_id"], antigo)
        final = lote(c, "cancela", "tem camisa azul?")
        self.assertIsNone(final["cart"])
        self.assertIn("Camisa Azul", c.saida.textos[-1])

    def test_pedir_e_cancelar_cancela(self) -> None:
        for textos in (
            ("quero comprar 2 camisa azul", "afinal deixa estar"),
            ("cancela", "a minha encomenda"),
            ("cancela", "obrigado"),
        ):
            with self.subTest(textos=textos):
                c = conversa()
                final = lote(c, *textos)
                self.assertIsNone(final.get("cart"))
                self.assertIn(nos_mod.MSG_CANCELADO, c.saida.textos[-1])

    def test_a_pesquisa_corta_as_mensagens_mais_antigas(self) -> None:
        query = nos_mod._query_de("ola\n" + "a" * 250 + "\nquero a camisa azul")
        self.assertEqual(query, "quero a camisa azul")
        self.assertEqual(nos_mod._query_de("ola\ncamisa\nazul"), "camisa azul")
        self.assertEqual(nos_mod._query_de("ola"), "ola")

    def test_o_sim_ao_colega_em_duas_mensagens(self) -> None:
        c = conversa()
        lote(c, "qual e a capital de franca")
        final = lote(c, "sim", "por favor")
        self.assertEqual(final["intent"], "humano")


class TestPedidoPeloNumeroPublico(unittest.TestCase):
    NUMERO = "K7H3Q1AB"

    def _com(self, contacto: str | None = None, numero: str = NUMERO) -> _Conversa:
        c = conversa()
        c.backend.encomendas["o-1"] = (contacto or c.contacto, "em_entrega")
        c.backend.numeros_publicos[numero] = "o-1"
        return c

    def test_o_numero_que_o_cliente_tem_encontra_o_pedido(self) -> None:
        for texto in (
            "o meu pedido K7H3Q1AB",
            "onde anda o meu pedido k7h3q1ab?",
            "K7H3Q1AB",
            "Onde está a encomenda K7H3Q1AB",
            "ref. K7H3Q1AB",
            "é o K7H3Q1AB obrigado",
            "bom dia, K7H3Q1AB",
            "onde esta o K7H3Q1AB",
            "quando chega o K7H3Q1AB?",
            "K7H3Q1AB ja saiu?",
            "o meu pedido K7H3Q1AB, liga 92345678",
            "os produtos ja CHEGARAM? o meu pedido e K7H3Q1AB",
        ):
            with self.subTest(texto=texto):
                c = self._com()
                c.turno(texto)
                self.assertIn(nos_mod.FRASE_DO_ESTADO["em_entrega"], c.saida.textos[-1])

    def test_so_o_numero_depois_da_nossa_pergunta(self) -> None:
        for numero in ("K7H3Q1AB", "KTHRQWAB"):
            with self.subTest(numero=numero):
                c = self._com(numero=numero)
                c.turno("qual o estado da minha encomenda")
                self.assertIn(nos_mod.FRASE_DO_AVISO["REFERENCIA_EM_FALTA"], c.saida.textos[-1])
                c.turno(numero.lower())
                self.assertIn(nos_mod.FRASE_DO_ESTADO["em_entrega"], c.saida.textos[-1])

    def test_o_de_outro_contacto_e_o_que_nao_existe_dizem_o_mesmo(self) -> None:
        alheio = self._com(contacto="outro-contacto")
        alheio.turno("o meu pedido K7H3Q1AB")
        nenhum = conversa()
        nenhum.turno("o meu pedido K7H3Q1AB")
        self.assertEqual(alheio.saida.textos[-1], nenhum.saida.textos[-1])
        self.assertIn(nos_mod.FRASE_DO_AVISO["PEDIDO_NAO_ENCONTRADO"], nenhum.saida.textos[-1])
        self.assertNotIn("catálogo", nenhum.saida.textos[-1])

    def test_uma_palavra_de_oito_letras_nao_e_um_numero(self) -> None:
        for texto in ("a minha encomenda chegaram", "campanha", "CAMPANHA", "as minhas encomendas chegaram",
                      "o meu pedido 24122026", "liga 92345678", "aceito o ORC-K7H3Q1AB", "a encomenda de 12500KZS"):
            with self.subTest(texto=texto):
                self.assertIsNone(nos_mod.numero_do_pedido(texto))
        # Tudo em maiusculas e sem algarismo: e o atalho escrito na funcao.
        self.assertIsNone(nos_mod.numero_do_pedido("O MEU PEDIDO KTHRQWAB"))
        self.assertEqual(nos_mod.numero_do_pedido("pedido KTHRQWAB, obrigado"), "KTHRQWAB")

    def test_no_modo_degradado_o_numero_sozinho_tambem_e_a_consulta(self) -> None:
        from kamba_agr.verticais.vendedor.degradado.intencoes import intencao_sem_llm

        self.assertEqual(intencao_sem_llm("", "k7h3q1ab"), "encomenda")
        self.assertEqual(intencao_sem_llm("", "campanha"), "outro")


if __name__ == "__main__":
    unittest.main()
