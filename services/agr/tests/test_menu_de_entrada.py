"""KAM-383: o menu de entrada e a retoma do que ficou a meio, com `KAMBA_MENU_DE_ENTRADA`.

Pelo grafo inteiro, com o COM em duplo e a porta das encomendas. Os sete da ramificacao do ticket
estao no `TestARamificacao`, pela ordem da tabela dele.
"""

from __future__ import annotations

import datetime
import threading
import time
import unittest
from typing import Any
from unittest import mock

import test_com
from kamba_agr import escolhas, pagamento_por_concluir as ppc
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.encomendas_abertas import EncomendaAberta, EncomendasPorLer
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.saida import MAXIMO_DO_TITULO, titulo_do_botao
from kamba_agr.tls.especificacoes import ErroDeBackend, Resposta
from kamba_agr.validador.render import MAXIMO_DE_LINHAS
from kamba_agr.verticais.vendedor import apoio, menu, perguntas, textos
from kamba_agr.verticais.vendedor.degradado.textos import MSG_SEM_CATALOGO
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio
from test_carrinho_de_varias_linhas import CAMISA, PERFUME, _loja
from test_carrinho_guardado import SAVED, ComCarrinhoGuardado

T = textos.TEXTOS_DA_ENTRADA
MENU = ["menu:comprar", "menu:procurar", "menu:pedido", "menu:loja", "menu:humano"]
COLEGA, VER = "falar_com_humano", "menu:ver"


def aberta(numero: str = "K7Q2M9XA", estado: str = "aguarda_pagamento", **mais: Any) -> EncomendaAberta:
    mais.setdefault("pagamento", pagamento(ppc.EM_PROCESSAMENTO))
    return EncomendaAberta(f"id-{numero}", numero, estado, mais.pop("total_minor", 2_450_000), **mais)


class Encomendas:
    def __init__(self) -> None:
        self.lidas: tuple[EncomendaAberta, ...] = ()
        self.erro: Exception | None = None
        self.espera: threading.Event | None = None
        self.leituras = 0

    def ler(self, **_: str) -> tuple[EncomendaAberta, ...]:
        self.leituras += 1
        if self.espera is not None:
            self.espera.wait(5)
        if self.erro is not None:
            raise self.erro
        return self.lidas


class ComMenu(ComCarrinhoGuardado):
    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        self.encomendas, self.contadas = Encomendas(), []
        self.modelo: list[str] = []
        ligadas = {
            "tradutor": True,
            "menu_de_entrada": True,
            "consulta_da_encomenda": True,
            "opcoes_abertas": self._no_ecra,
            "encomendas_abertas": self.encomendas,
            "registar_entrada": lambda _tenant, oque: self.registados.append(oque),
            "registar_escolha": lambda _tenant, oque: self.contadas.append(oque),
            "classificador": lambda texto: self.modelo.append(texto) or "outro",
        }
        super().nova_conversa(produtos, **{**ligadas, **portas})

    def _no_ecra(self, _estado: Any) -> Any:
        if not self.conversa.saida.enviadas:
            return None
        return escolhas.aberta_de(self.pares, self.conversa.saida.listas[-1])

    @property
    def pares(self) -> list[dict[str, str]]:
        return [b if isinstance(b, dict) else {"id": b, "titulo": titulo_do_botao(b)} for b in self.botoes]

    @property
    def ids(self) -> list[str]:
        """Os ids da ultima mensagem, sejam botoes ou uma lista."""
        return [b["id"] for b in self.pares] or list(self.lista)

    @staticmethod
    def skus(final: dict[str, Any]) -> list[str]:
        return [o["sku"] for o in final["ofertas"]]

    def e_o_menu(self) -> None:
        self.assertEqual(self.ids, MENU)
        self.assertEqual(self.pares, [])
        self.assertTrue(self.texto.endswith(T["menu"]), self.texto)

    def guardar(self) -> str:
        """Um carrinho de outra conversa. Devolve o id do «Ver o carrinho» dele."""
        self.encher()
        self.passa()
        self.registados.clear()
        return f"cart:retomar:{self.com.aberto['id']}"


class TestARamificacao(ComMenu):
    def test_1_saudacao_sem_pendentes_da_o_menu(self) -> None:
        final = self.diz("Olá, boa tarde")
        self.e_o_menu()
        self.assertEqual(self.texto.split("\n")[-1], f"{T['ola']} {T['menu']}")
        self.assertEqual(self.registados, ["saudacao"])
        self.assertIsNone(final.get("cart"))
        self.assertIn("menu_apresentada", self.contadas)
        self.assertEqual(self.modelo, [], "uma saudacao nao chama o modelo")

    def test_2_um_toque_velho_nao_parte_e_diz_se_no_registo(self) -> None:
        for botao in ("coisa:de-outra-conversa", "cart:retomar:11111111-1111-4111-8111-111111111111"):
            with self.subTest(botao):
                self.nova_conversa(_loja())
                self.registados.clear()
                self.toca(botao)
                self.assertEqual(self.registados, ["opcao_expirada"])

    def test_3_uma_leitura_que_passa_o_prazo_da_o_menu(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.encomendas.espera = threading.Event()
        self.addCleanup(self.encomendas.espera.set)
        with mock.patch.object(menu, "PRAZO_DA_RETOMA_S", 0.05):
            # O `asyncio.run` do ensaio espera pelas *threads*: solta-se depois do prazo.
            threading.Timer(0.3, self.encomendas.espera.set).start()
            self.diz("olá")
        self.e_o_menu()
        self.assertEqual(self.registados, ["saudacao", "pedido_por_prazo"])

    def test_4_o_com_em_baixo_da_o_menu_e_o_turno_seguinte_tenta_outra_vez(self) -> None:
        self.encomendas.lidas, self.encomendas.erro = (aberta(),), EncomendasPorLer("com_indisponivel")
        self.diz("olá")
        self.e_o_menu()
        self.assertEqual(self.registados, ["saudacao", "pedido_upstream"])
        self.encomendas.erro = None
        self.diz("olá")
        self.assertEqual(self.ids[0], "pagar:K7Q2M9XA")

    def test_5_um_pedido_expirado_nao_se_oferece(self) -> None:
        for lida in (aberta(cobranca_vencida=True), aberta(estado="expirada"), aberta(estado="paga")):
            with self.subTest(lida.estado):
                self.encomendas.lidas = (lida,)
                self.diz("olá")
                self.e_o_menu()

    def test_6_o_artigo_que_a_loja_apagou_diz_se(self) -> None:
        ver = self.guardar()
        self.com.apagados.add(CAMISA)
        self.diz("olá")
        self.assertEqual(self.ids, [ver, VER, COLEGA])
        self.assertIn(T["carrinho"].format(quantos=2), self.texto)
        self.assertIn(textos.TEXTOS_DO_CARRINHO["fora_da_loja"], self.texto)
        self.assertEqual(self.registados, ["saudacao", "linha_retirada"])

    def test_7_duas_mensagens_seguidas_dao_uma_so_retoma(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.lote("olá", "boa tarde")
        self.assertEqual(len(self.conversa.saida.enviadas), 1)
        self.assertEqual(self.ids[0], "pagar:K7Q2M9XA")
        self.assertEqual(self.encomendas.leituras, 1)


class TestAEntrada(ComMenu):
    def test_um_produto_na_primeira_mensagem_vai_a_pesquisa(self) -> None:
        self.encomendas.lidas = (aberta(),)
        for frase in ("tem camisa azul?", "olá, tem camisa azul?"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.registados.clear()
                self.assertEqual(self.skus(self.diz(frase)), [CAMISA])
                self.assertNotIn("menu:comprar", self.ids)
                self.assertEqual(self.encomendas.leituras, 0)
                self.assertEqual(self.registados, [])

    def test_um_produto_escrito_a_frente_do_menu_nao_passa_pelo_menu(self) -> None:
        """R-040: nem as opcoes dele vao ao modelo que desempata."""
        escolher = mock.Mock(return_value=None)
        self.nova_conversa(_loja(), classificador_de_escolha=mock.Mock(escolher=escolher))
        self.encomendas.lidas = (aberta(),)
        for abre in ("olá", "ver o menu"):
            self.diz(abre)
            self.diz("camisa azul")
            self.assertIn("camisa azul", self.modelo.pop())
            self.assertEqual(self.skus(self.diz("tem perfume rosa?")), [PERFUME])
            self.diz("olá")
        escolher.assert_not_called()

    def test_quem_volta_e_recebido_como_quem_volta(self) -> None:
        self.diz("olá")
        self.assertIn(T["ola"], self.texto)
        self.diz("bom dia")
        self.assertIn(T["ola_de_volta"], self.texto)
        self.e_o_menu()

    def test_a_saudacao_nao_faz_as_perguntas_de_cliente_novo(self) -> None:
        """KAM-394: os dados pedem-se antes da encomenda, e so os que o COM diz que faltam."""
        dados = mock.Mock()
        self.nova_conversa(_loja(), dados_do_cliente=dados)
        self.diz("olá")
        self.e_o_menu()
        dados.ler.assert_not_called()

    def test_sem_a_flag_ou_sem_o_tradutor_nada_muda(self) -> None:
        for portas in ({"menu_de_entrada": False}, {"tradutor": False}):
            with self.subTest(**portas):
                self.nova_conversa(_loja(), **portas)
                self.encomendas.lidas = (aberta(),)
                self.diz("olá")
                self.assertIn(textos.TEXTOS_DA_JORNADA["boas_vindas"], self.texto)
                self.assertEqual(self.ids, [])
                self.encher()
                self.passa()
                self.registados.clear()
                self.diz("olá")
                self.assertIn("Total: 35 501 Kz", self.texto)
                self.assertEqual((self.encomendas.leituras, self.registados), (0, []))

    def test_com_o_modelo_em_baixo_fica_o_menu_do_modo_degradado(self) -> None:
        detector = DetectorDeDegradacao(relogio=lambda: 0.0)
        self.nova_conversa(_loja(), degradacao=detector)
        self.encomendas.lidas = (aberta(),)
        for _ in range(20):
            detector.registar_falha(test_com.TENANT, TempoEsgotado("x", "router", 504))
        for forma in ({"texto": "olá"}, {"botao": VER}, {"botao": "menu:comprar"}):
            with self.subTest(**forma):
                self.diz(**forma)
                self.assertEqual(self.ids, ["menu:pedido", "menu:loja", "menu:humano"])
        self.assertIn(MSG_SEM_CATALOGO, self.texto)
        self.assertEqual(self.encomendas.leituras, 0)


class TestVerOsProdutos(ComMenu):
    """KAM-670: a linha que abre o que a loja vende, so com a ajuda na pesquisa e com categorias."""

    def setUp(self) -> None:
        self.categorias: tuple[str, ...] | None = ("moda", "beleza")
        self.a_espera: threading.Event | None = None
        self.lidas = 0
        sempre = BackendDeEnsaio.search_catalog

        def procura(backend: Any, pedido: Any) -> Any:
            if "categorias" not in dict(pedido.args.filtros):
                return sempre(backend, pedido)
            self.lidas += 1
            if self.a_espera is not None:
                self.a_espera.wait(5)
            if self.categorias is None:
                raise ErroDeBackend("UPSTREAM_DOWN", "em baixo")
            return Resposta(data={"candidatos": (), "categorias": self.categorias})

        troca = mock.patch.object(BackendDeEnsaio, "search_catalog", procura)
        troca.start()
        self.addCleanup(troca.stop)
        super().setUp()
        self.nova_conversa(_loja(), ajuda_na_pesquisa=True)

    def test_a_linha_vem_a_frente_e_abre_as_categorias(self) -> None:
        for abre in ({"texto": "olá"}, {"botao": VER}):
            for forma in ({"botao": "menu:vende"}, {"texto": "ver os produtos"}, {"texto": "1"}):
                with self.subTest(**abre, **{f"depois_{k}": v for k, v in forma.items()}):
                    self.diz(**abre)
                    self.assertEqual(self.ids, ["menu:vende", *MENU])
                    self.assertEqual(self.lidas, 1)
                    self.diz(**forma)
                    self.assertEqual(self.ids, ["cat:moda", "cat:beleza", COLEGA])
                    self.assertIn(textos.TEXTOS_DA_AJUDA["o_que_vende"], self.texto)
                    self.lidas = 0
        self.assertEqual(self.modelo, [])

    def test_sem_categorias_ou_sem_as_ler_o_menu_e_o_das_cinco(self) -> None:
        for categorias in ((), None):
            with self.subTest(categorias=categorias):
                self.categorias = categorias
                self.diz("olá")
                self.e_o_menu()

    def test_uma_leitura_lenta_nao_segura_a_saudacao(self) -> None:
        self.a_espera = threading.Event()
        self.addCleanup(self.a_espera.set)
        with mock.patch.object(menu, "PRAZO_DA_RETOMA_S", 0.05):
            threading.Timer(0.3, self.a_espera.set).start()
            self.diz("olá")
        self.e_o_menu()
        self.assertIn("categorias_por_prazo", self.registados)

    def test_a_retoma_nao_espera_pelas_categorias(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.a_espera = threading.Event()
        self.addCleanup(self.a_espera.set)
        emitiu: list[float] = []
        retoma, comecou = menu._retoma, time.monotonic()

        async def medida(*partes: Any) -> Any:
            dada = await retoma(*partes)
            emitiu.append(time.monotonic() - comecou)
            return dada

        threading.Timer(1.0, self.a_espera.set).start()
        with mock.patch.object(menu, "_retoma", medida), mock.patch.object(menu, "_menu") as so_o_menu:
            self.diz("olá")
        self.assertLess(emitiu[0], 0.8)
        so_o_menu.assert_not_called()
        self.assertNotIn("categorias_por_prazo", self.registados)
        self.assertEqual(self.ids, ["pagar:K7Q2M9XA", VER, COLEGA])

    def test_a_retoma_continua_a_vir_primeiro(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.diz("olá")
        self.assertEqual(self.ids, ["pagar:K7Q2M9XA", VER, COLEGA])

    def test_ver_os_produtos_nao_larga_o_carrinho(self) -> None:
        self.encher()
        antes = self.diz("olá")["cart"]
        self.assertEqual(self.toca("menu:vende")["cart"], antes)

    def test_sem_a_ajuda_o_toque_antigo_da_o_menu(self) -> None:
        self.nova_conversa(_loja(), ajuda_na_pesquisa=False)
        self.diz("olá")
        self.e_o_menu()
        self.toca("menu:vende")
        self.e_o_menu()
        self.assertEqual(self.lidas, 0)


class TestAsOpcoes(ComMenu):
    def test_cada_opcao_leva_onde_diz_por_toque_e_por_escrito(self) -> None:
        self.nova_conversa(_loja(), consulta_da_encomenda=True)
        self.diz("olá")
        titulos = dict(self.lista)
        casos = {
            "menu:comprar": T["comprar"],
            "menu:procurar": T["procurar"],
            "menu:pedido": textos.TEXTOS_DA_CONSULTA["sem_pedidos"],
        }
        for ident, espera in casos.items():
            for forma in ({"botao": ident}, {"texto": titulos[ident]}, {"texto": str(MENU.index(ident) + 1)}):
                with self.subTest(ident, **forma):
                    self.diz("olá")
                    self.diz(**forma)
                    self.assertIn(espera, self.texto)

    def test_o_comprar_e_o_procurar_levam_a_venda(self) -> None:
        self.diz("olá")
        self.diz("comprar")
        self.assertIn(T["comprar"], self.texto)
        self.assertEqual(self.linhas(self.diz("2 camisa azul")), {CAMISA: 2})
        self.diz("olá")
        self.toca("menu:procurar")
        self.assertEqual(self.skus(self.diz("tem perfume rosa?")), [PERFUME])

    def test_a_loja_e_o_colega(self) -> None:
        self.diz("olá")
        self.assertEqual(self.toca("menu:loja")["intent"], "info_loja")
        final = self.conversa.turno(botao="menu:humano")
        self.assertEqual(final["intent"], "humano")

    def test_escolher_comprar_larga_o_artigo_de_que_se_falava(self) -> None:
        self.diz("tem camisa azul?")
        self.diz("olá")
        self.assertIsNone(self.toca("menu:comprar")["ultima_oferta"])


class TestARetoma(ComMenu):
    def test_o_pedido_por_pagar_vem_com_a_referencia_e_o_total(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.diz("olá")
        self.assertEqual(
            self.texto.split("\n")[-3:],
            [T["ola"], T["por_pagar"].format(numero="K7Q2M9XA", total="24 500 Kz"), T["o_que_fazer_agora"]],
        )
        self.assertEqual(self.ids, ["pagar:K7Q2M9XA", VER, COLEGA])
        self.assertEqual([b["titulo"] for b in self.pares], ["Ver como pagar", "Ver o menu", "Falar com um colega"])
        self.assertIn("retoma_apresentada", self.contadas)

    def test_sem_total_legivel_e_com_outros_por_pagar(self) -> None:
        self.encomendas.lidas = (aberta(total_minor=None), aberta("12345KZS"))
        self.diz("olá")
        self.assertIn(T["por_pagar_sem_total"].format(numero="K7Q2M9XA"), self.texto)
        self.assertIn(T["outros_por_pagar"], self.texto)
        self.diz("os meus pedidos")
        self.assertIn("enc:12345KZS", self.ids)

    def test_o_carrinho_guardado_abre_se_por_toque_e_por_escrito(self) -> None:
        for escrito in (False, True):
            with self.subTest(escrito=escrito):
                self.nova_conversa(_loja())
                ver = self.guardar()
                self.diz("olá")
                self.assertEqual(self.ids, [ver, VER, COLEGA])
                self.assertIn(T["carrinho"].format(quantos=3), self.texto)
                self.assertNotIn("Total", self.texto)
                self.diz("ver o carrinho") if escrito else self.toca(ver)
                self.assertIn("Total: 35 501 Kz", self.texto)
                self.assertEqual(self.com.estados(), ["aberto"])

    def test_o_carrinho_desta_conversa_tambem_se_oferece(self) -> None:
        """KAM-416: quem pesquisa com ele aberto le-se como quem pesquisa."""
        self.diz("quero comprar uma camisa azul")
        self.diz("tem perfume rosa?")
        final = self.diz("olá")
        self.assertIn(T["carrinho_de_um"], self.texto)
        abrir = f"cart:abrir:{final['cart']['cart_id']}"
        self.assertEqual(self.ids, [abrir, VER, COLEGA])
        self.toca(abrir)
        self.assertIn("Total: 12 500 Kz", self.texto)

    def test_com_os_dois_o_pedido_vem_primeiro_e_o_carrinho_no_lugar_do_colega(self) -> None:
        ver = self.guardar()
        self.encomendas.lidas = (aberta(),)
        self.diz("olá")
        self.assertEqual(self.ids, ["pagar:K7Q2M9XA", ver, VER])
        self.assertLess(self.texto.index("K7Q2M9XA"), self.texto.index("carrinho"))
        self.toca(VER)
        self.e_o_menu()
        self.assertIn("menu:humano", self.ids)

    def test_ver_o_menu_nao_apaga_nada(self) -> None:
        for forma in ({"botao": VER}, {"texto": "ver o menu"}, {"texto": "menu"}):
            with self.subTest(**forma):
                self.nova_conversa(_loja())
                self.guardar()
                self.diz("olá")
                self.diz(**forma)
                self.e_o_menu()
                self.assertNotIn(T["ola"][:3], self.texto)
                self.assertEqual(self.com.estados(), ["aberto"])
                self.diz("olá")
                self.assertIn(VER, self.ids)

    def test_menu_escrito_vale_em_qualquer_turno(self) -> None:
        for antes in ("olá", "tem camisa azul?"):
            for frase in ("menu", "ver o menu", "quero ver o menu"):
                with self.subTest(antes=antes, frase=frase):
                    self.diz(antes)
                    self.diz(frase)
                    self.e_o_menu()

    def test_sem_a_consulta_nao_se_promete_a_lista_dos_pedidos(self) -> None:
        self.nova_conversa(_loja(), consulta_da_encomenda=False)
        self.encomendas.lidas = (aberta(), aberta("12345KZS"))
        self.diz("olá")
        self.assertEqual(self.ids[0], "pagar:K7Q2M9XA")
        self.assertNotIn(T["outros_por_pagar"], self.texto)

    def test_ver_como_pagar_escrito_vale_pelo_toque(self) -> None:
        self.encomendas.lidas = (aberta(),)
        self.diz("olá")
        self.assertEqual(self.diz("ver como pagar")["botao"], "pagar:K7Q2M9XA")

    def test_quem_ja_disse_que_pagou_nao_e_mandado_pagar(self) -> None:
        """Nem sem se saber: sem a `KAMBA_PAGAMENTOS_INCOMPLETOS` o COM nao diz a situacao da cobranca."""
        for sabido in (pagamento(ppc.EM_VERIFICACAO), None):
            with self.subTest(sabido=sabido is not None):
                self.encomendas.lidas = (aberta(pagamento=sabido),)
                self.diz("tem camisa azul?")
                self.diz("olá")
                self.e_o_menu()

    def test_quem_paga_a_porta_nao_e_mandado_pagar_depois_de_a_encomenda_sair(self) -> None:
        """KAM-408: em numerario sai por pagar, e so a loja diz, mais tarde, que recebeu o dinheiro."""
        for entrega in ("em_transito", "falhada", "entregue"):
            with self.subTest(entrega=entrega):
                self.encomendas.lidas = (aberta(entrega=entrega),)
                self.diz("tem camisa azul?")
                self.diz("olá")
                self.e_o_menu()

    def test_com_um_em_verificacao_o_outro_oferece_se(self) -> None:
        self.encomendas.lidas = (aberta(pagamento=pagamento(ppc.EM_VERIFICACAO)), aberta("12345KZS"))
        self.diz("olá")
        self.assertEqual(self.ids[0], "pagar:12345KZS")
        self.assertNotIn("K7Q2M9XA", self.texto)

    def test_quero_pagar_vale_pelo_toque(self) -> None:
        self.encomendas.lidas = (aberta(),)
        for frase in ("quero pagar", "pagar", "sim", "como pago?", "pagar o pedido"):
            with self.subTest(frase):
                self.diz("olá")
                self.assertEqual(self.diz(frase)["botao"], "pagar:K7Q2M9XA")
        self.guardar()
        self.diz("olá")
        self.assertEqual(self.diz("quero pagar")["botao"], "pagar:K7Q2M9XA")
        self.diz("olá")
        self.assertNotEqual(self.diz("já pago").get("botao"), "pagar:K7Q2M9XA", "pode querer dizer que ja pagou")

    def test_com_o_modelo_em_baixo_a_resposta_escrita_vale_na_mesma(self) -> None:
        """KAM-563: «quero pagar» dava a desculpa do catalogo, com o botao de pagar no ecra."""
        for frase in ("quero pagar", "pagar", "sim", "não quero"):
            with self.subTest(frase):
                detector = DetectorDeDegradacao(relogio=lambda: 0.0)
                self.nova_conversa(_loja(), degradacao=detector)
                if frase == "não quero":
                    self.guardar()
                else:
                    self.encomendas.lidas = (aberta(),)
                self.diz("olá")
                for _ in range(50):
                    detector.registar_falha(self.conversa._identidade["tenant_id"], TempoEsgotado("t"))
                final = self.diz(frase)
                self.assertTrue(final["degradado"])
                if frase == "não quero":
                    self.assertNotEqual(self.com.estados(), ["aberto"])
                else:
                    self.assertEqual(final["botao"], "pagar:K7Q2M9XA")

    def test_sim_abre_o_carrinho_guardado(self) -> None:
        for frase in ("sim", "confirmar", "quero"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.guardar()
                self.diz("olá")
                self.diz(frase)
                self.assertIn("Total: 35 501 Kz", self.texto)

    def test_nao_quero_larga_o_carrinho_guardado(self) -> None:
        self.guardar()
        self.diz("olá")
        self.diz("não quero")
        self.assertEqual(self.com.estados(), ["largado"])
        self.diz("olá")
        self.e_o_menu()

    def test_com_as_duas_coisas_pergunta_qual(self) -> None:
        for frase in ("sim", "não quero"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                ver = self.guardar()
                self.encomendas.lidas = (aberta(),)
                self.diz("olá")
                self.diz(frase)
                self.assertEqual(self.ids, ["pagar:K7Q2M9XA", ver])
                self.assertEqual(self.com.estados(), ["aberto"])

    def test_um_pagamento_que_nao_fechou_leva_a_frase_e_o_botao_dele(self) -> None:
        for situacao, ids in (
            (ppc.RECUSADO, ["tentar:K7Q2M9XA", VER, COLEGA]),
            (ppc.SEM_RESPOSTA, ["pago:K7Q2M9XA", "tentar:K7Q2M9XA", VER]),
            (ppc.PARCIAL, ["resto:K7Q2M9XA", VER, COLEGA]),
        ):
            with self.subTest(situacao):
                self.encomendas.lidas = (aberta(pagamento=pagamento(situacao)),)
                self.diz("olá")
                self.assertEqual(self.ids, ids)
                self.assertIn(ppc.TEXTOS_NA_CONSULTA[situacao], self.texto)

    def test_o_com_em_baixo_dos_dois_lados_da_o_menu(self) -> None:
        self.guardar()
        self.com.caidas.add(SAVED)
        self.encomendas.erro = EncomendasPorLer("com_indisponivel")
        self.diz("olá")
        self.e_o_menu()
        self.assertEqual(
            sorted(self.registados),
            ["carrinho_upstream", "pedido_upstream", "saudacao", "saved-cart_por_responder"],
        )

    def test_uma_leitura_que_falha_nao_leva_a_outra(self) -> None:
        ver = self.guardar()
        self.encomendas.erro = EncomendasPorLer("com_indisponivel")
        self.diz("olá")
        self.assertEqual(self.ids, [ver, VER, COLEGA])

    def test_pedir_o_carrinho_com_todas_as_letras_abre_o_logo(self) -> None:
        self.guardar()
        self.diz("quero ver o meu carrinho")
        self.assertIn("Total: 35 501 Kz", self.texto)


class TestAsDeclaracoes(unittest.TestCase):
    def test_o_menu_e_a_retoma_cabem_no_whatsapp(self) -> None:
        self.assertLessEqual(len(MENU), MAXIMO_DE_LINHAS)
        for ident in (*MENU, VER):
            self.assertLessEqual(len(titulo_do_botao(ident)), MAXIMO_DO_TITULO)
        for nome, texto in T.items():
            if nome.startswith("detalhe_"):
                self.assertLessEqual(len(texto), 72)

    def test_a_pergunta_de_cada_ecra(self) -> None:
        self.assertEqual(perguntas.pergunta_dos_ids(MENU), "menu")
        self.assertEqual(perguntas.pergunta_dos_ids(["pagar:K7Q2M9XA", VER, COLEGA]), "retoma")
        self.assertEqual(perguntas.pergunta_do_id(VER), "retoma")

    def test_continuar_nao_se_usa(self) -> None:
        """Ja e o botao do aviso de consentimento."""
        self.assertFalse([t for t in (*T.values(), *(titulo_do_botao(i) for i in (*MENU, VER))) if "ontinuar" in t])

    def test_um_acontecimento_por_declarar_e_apanhado(self) -> None:
        with self.assertRaises(ValueError):
            apoio.registar_entrada(mock.Mock(), {"tenant_id": "t"}, "outra_coisa")


def pagamento(situacao: str) -> ppc.PagamentoPorConcluir:
    ate = datetime.datetime(2099, 1, 1, tzinfo=datetime.UTC).isoformat()
    recebido = 1_000_000 if situacao == ppc.PARCIAL else 0
    return ppc.PagamentoPorConcluir(situacao, recebido, 2_450_000 - recebido, ate)


if __name__ == "__main__":
    unittest.main()
