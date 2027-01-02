"""KAM-587: o que uma frase pode mudar, conforme quem a leu e o ponto da conversa. Com `KAMBA_ESTADO_DA_CONVERSA`."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.verticais.vendedor import passos as p
from kamba_agr.verticais.vendedor.arestas import INTENCOES
from kamba_agr.verticais.vendedor.assuntos import DO_MODELO
from kamba_agr.verticais.vendedor.classificador import (
    NAO_SEI,
    SISTEMA_COM_O_PONTO,
    SISTEMA_DA_INTENCAO,
    ClassificadorDeIntencao,
    interpretar,
)
from kamba_agr.verticais.vendedor.leitura import intencao_por_regras, regra_incerta
from kamba_agr.verticais.vendedor.pedido_visto import PRAZO_DO_PEDIDO_S
from kamba_agr.verticais.vendedor.ponto_da_compra import COM_CARRINHO, PONTOS
from kamba_agr.verticais.vendedor.textos import TEXTOS_DAS_ESCOLHAS as T
from test_carrinho_de_varias_linhas import CAMISA, PERFUME, _loja
from test_conversas_geradas import Geradas
from test_entrega_ao_domicilio import ComEntrega
from test_menu_de_entrada import aberta

NUMERO = "K7Q2M9XA"


class TestATabela(unittest.TestCase):
    def test_cada_efeito_diz_o_que_pode_cada_fonte(self) -> None:
        self.assertEqual(set(p.PERMITIDOS), set(p.EFEITOS))
        for efeito, por_fonte in p.PERMITIDOS.items():
            with self.subTest(efeito):
                self.assertEqual(set(por_fonte), set(p.FONTES))
                for pontos in por_fonte.values():
                    self.assertLessEqual(pontos, PONTOS)

    def test_o_modelo_so_mostra_ou_abre_um_carrinho(self) -> None:
        for efeito in (p.LARGAR, p.PASSAR, p.DECLARAR, p.REGISTAR):
            for ponto in PONTOS:
                with self.subTest(efeito=efeito, ponto=ponto):
                    self.assertFalse(p.permitido(efeito, p.MODELO, ponto))
        for ponto in PONTOS:
            with self.subTest(ponto):
                self.assertIs(p.permitido(p.JUNTAR, p.MODELO, ponto), ponto not in COM_CARRINHO)

    def test_so_um_toque_regista_um_pedido(self) -> None:
        self.assertEqual([f for f in p.FONTES if p.PERMITIDOS[p.REGISTAR][f]], [p.TOQUE])

    def test_o_que_larga_sem_o_dizer(self) -> None:
        for frase in ("não quero esta cor", "deixa estar", "não quero", "não quero mais nada"):
            with self.subTest(frase):
                self.assertTrue(p.larga_sem_o_dizer(frase))
        for frase in ("cancelar", "esvazia o carrinho", "já não quero", "não quero o pedido", "quero duas", "olá"):
            with self.subTest(frase):
                self.assertFalse(p.larga_sem_o_dizer(frase))


class ComEstado(Geradas):
    """Um modelo que le o que se lhe manda ler, e guarda o que viu."""

    def setUp(self) -> None:
        self.le: dict[str, Any] = {}
        self.viu: list[tuple[str, str | None]] = []
        super().setUp()

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        super().nova_conversa(produtos, **{"classificador": self, **portas})

    def com_estado(self, texto: str, _estado: Any, ponto: str | None = None) -> str | None:
        self.viu.append((texto, ponto))
        lida = self.le.get(texto)
        if isinstance(lida, Exception):
            raise lida
        return interpretar(lida or NAO_SEI)

    def compra_uma(self) -> dict[str, int]:
        self.fala("quero comprar uma camisa azul")
        return {CAMISA: 1}


class TestLargarOCarrinho(ComEstado):
    def test_uma_frase_vaga_pergunta_e_o_carrinho_fica(self) -> None:
        for frase in ("não quero esta cor", "deixa estar", "não quero"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                tinha = self.compra_uma()
                final = self.fala(frase)
                self.assertEqual(self.texto, T["quer_esvaziar"])
                self.assertEqual([b["titulo"] for b in self.pares], ["Esvaziar carrinho", "Ver o carrinho", "Falar com um colega"])
                self.assertEqual(self.carrinho(final), tinha)
                self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertEqual(self.viu, [], "as regras chegam para perguntar")

    def test_sim_esvazia_e_nao_mostra_o_carrinho(self) -> None:
        for resposta, fica in (("sim", False), ("esvazia", False), ("não", True), ("deixa estar", True)):
            with self.subTest(resposta):
                self.nova_conversa(_loja())
                self.compra_uma()
                self.fala("deixa estar")
                final = self.fala(resposta)
                self.assertEqual(bool(self.carrinho(final)), fica)
                self.assertIs("esvaziei o carrinho" in self.texto, not fica)

    def test_o_toque_e_as_letras_todas_esvaziam_logo(self) -> None:
        self.compra_uma()
        self.fala("deixa estar")
        self.assertEqual(self.carrinho(self.conversa.turno(botao="cancelar")), {})
        self.compra_uma()
        self.assertEqual(self.carrinho(self.fala("cancelar")), {})

    def test_outra_resposta_nao_e_um_sim(self) -> None:
        for resposta in ("sim, mas noutra cor", "quero o carrinho", "o"):
            with self.subTest(resposta):
                self.nova_conversa(_loja())
                self.compra_uma()
                self.fala("deixa estar")
                self.assertEqual(self.carrinho(self.fala(resposta)), {CAMISA: 1})

    def _lote(self, *textos: str) -> dict[str, Any]:
        from kamba_agr.verticais.vendedor.entrega import separar_a_morada
        from test_dados_do_cliente import pelo_turno

        return pelo_turno(self.conversa, "lote", textos, dados=None, morada=separar_a_morada)

    def test_num_lote_troca_se_o_unico_artigo_e_com_dois_ficam_os_dois(self) -> None:
        self.compra_uma()
        self.assertEqual(self.carrinho(self._lote("não quero esta", "quero 2 perfume rosa")), {PERFUME: 2})
        self.nova_conversa(_loja())
        self.compra_uma()
        self.fala("quero um saco arroz")
        self.assertIn(CAMISA, self.carrinho(self._lote("não quero esta", "quero 2 perfume rosa")))

    def test_num_lote_uma_pergunta_nao_larga(self) -> None:
        self.compra_uma()
        self.assertEqual(self.carrinho(self._lote("não quero esta cor", "tem perfume rosa?")), {CAMISA: 1})


class TestOQueOModeloLe(ComEstado):
    FRASE = "chama lá a chefia"

    def test_um_colega_lido_pelo_modelo_pergunta_se(self) -> None:
        self.le[self.FRASE] = "humano"
        final = self.fala(self.FRASE)
        self.assertIsNone(final.get("handoff"))
        self.assertEqual(self.texto, T["um_colega"])
        self.assertTrue(self.fala("sim").get("handoff"))

    def test_uma_compra_lida_pelo_modelo_nao_mexe_num_carrinho_aberto(self) -> None:
        self.le["bora lá nesse perfume rosa"] = "comprar"
        tinha = self.compra_uma()
        final = self.fala("bora lá nesse perfume rosa")
        self.assertEqual(self.carrinho(final), tinha)
        self.assertEqual(self.skus(final), [PERFUME], "mostra-se o artigo")

    def test_nao_sei_mostra_as_opcoes_que_ja_la_estavam(self) -> None:
        self.compra_uma()
        opcoes = self.ids
        self.fala(self.FRASE)
        self.assertEqual((self.texto, self.ids), (T["qual_das_opcoes"], opcoes))

    def test_nao_sei_sem_nada_a_frente_diz_por_onde_comecar(self) -> None:
        final = self.fala(self.FRASE)
        self.assertEqual(self.texto, T["o_que_quer"])
        self.assertEqual(self.ids, ["menu:procurar", "menu:pedido", "falar_com_humano"])
        self.assertIsNone(final.get("handoff"))

    def test_nao_se_oferecem_opcoes_de_um_carrinho_que_venceu(self) -> None:
        self.compra_uma()
        self.conversa.relogio.agora += 2 * 86_400
        self.fala(self.FRASE)
        self.assertEqual(self.ids, ["menu:procurar", "menu:pedido", "falar_com_humano"])

    def test_um_pagamento_lido_pelo_modelo_nao_o_declara(self) -> None:
        self.le[self.FRASE] = "pagamento_estado"
        self.com.registados[NUMERO] = 1_250_000
        self.encomendas.lidas = (aberta(NUMERO),)
        self.fala(self.FRASE)
        self.assertEqual(self.com.declarados, [])
        self.assertIn(NUMERO, self.texto)

    def test_com_o_modelo_em_baixo_responde_se_e_nada_muda(self) -> None:
        self.le[self.FRASE] = TempoEsgotado("ensaio")
        tinha = self.compra_uma()
        final = self.fala(self.FRASE)
        self.assertEqual(self.carrinho(final), tinha)
        self.assertTrue(self.texto)


class TestASegundaLeitura(ComEstado):
    """«quero», «tem» e «quanto» sao uma procura, a nao ser que se fale de um pedido."""

    FRASE = "quero saber se já saiu"

    def test_com_o_pedido_a_vista_e_do_pedido_que_se_fala(self) -> None:
        self.le[self.FRASE] = "encomenda"
        self.encomendas.lidas = (aberta(NUMERO),)
        final = self.fala("os meus pedidos")
        self.assertEqual(final["pedido_visto"]["numero"], NUMERO)
        self.assertEqual(self.fala(self.FRASE)["intent"], "encomenda")
        self.assertIn("um pedido que ele ja fez", str(self.viu[-1][1]))

    def test_passado_o_prazo_ja_nao_se_fala_dele(self) -> None:
        self.le[self.FRASE] = "encomenda"
        self.encomendas.lidas = (aberta(NUMERO),)
        self.fala("os meus pedidos")
        self.conversa.relogio.agora += PRAZO_DO_PEDIDO_S + 1
        self.assertEqual(self.fala(self.FRASE)["intent"], "produto")
        self.assertEqual(self.viu, [])

    def test_sem_nada_a_frente_nao_custa_uma_chamada(self) -> None:
        self.fala("tem camisa azul?")
        self.assertEqual(self.viu, [])

    def test_o_modelo_nao_troca_uma_procura_por_outra_coisa_do_catalogo(self) -> None:
        tinha = self.compra_uma()
        for lida in ("comprar", "outro", "produto", "despedida", NAO_SEI, TempoEsgotado("ensaio")):
            with self.subTest(lida):
                self.le["tem camisa azul?"] = lida
                final = self.fala("tem camisa azul?")
                self.assertEqual((final["intent"], self.carrinho(final)), ("produto", tinha))


class TestARegraIncerta(ComEstado):
    """Uma palavra solta a meio da frase nao e o que a frase pede (medido em `staging` a 2026-12-30)."""

    FRASES = {
        "a camisa que me deram tem um buraco": ("pos_venda", "produto"),
        "dei mal o sitio onde e pra deixar as coisas": ("mudar_entrega", "info_loja"),
        "quanto e que cobram pra levar ate ao Kilamba?": ("taxa_entrega", "comprar"),
        "quanto cobram pra deixar em Viana?": ("taxa_entrega", "preco_stock"),
    }

    def test_sem_pedido_nenhum_a_frente_pergunta_se_ao_modelo(self) -> None:
        for frase, (lida, regra) in self.FRASES.items():
            with self.subTest(frase):
                self.assertEqual(intencao_por_regras(frase), regra)
                self.nova_conversa(_loja())
                self.viu.clear()
                self.le[frase] = lida
                final = self.fala(frase)
                self.assertEqual([t for t, _ in self.viu], [frase])
                self.assertEqual(final["escolha_do_turno"]["assunto"], DO_MODELO[lida])

    def test_sem_resposta_do_modelo_fica_a_regra(self) -> None:
        for lida in (NAO_SEI, "outro", "produto", TempoEsgotado("ensaio")):
            for frase, (_, regra) in self.FRASES.items():
                with self.subTest(frase=frase, lida=lida):
                    self.nova_conversa(_loja())
                    self.le[frase] = lida
                    self.assertEqual(self.fala(frase)["intent"], regra)

    def test_uma_procura_uma_compra_e_a_morada_nao_custam_uma_chamada(self) -> None:
        claras = (
            ("produto", ("tem camisa azul?", "boa tarde, tem carregadores?", "camisas azuis tem?", "quero camisas", "vocês têm perfume?",
                         "estou a precisar de saber se vendem arroz", "procuro um presente", "há sacos de arroz?")),
            ("info_loja", ("onde ficam?", "vocês ficam onde?", "onde fica a loja?", "qual é a morada?", "a que horas fecham?", "onde é que estão?", "morada", "horário")),
            ("preco_stock", ("quanto custa a camisa?", "qual é o preço?")),
            ("comprar", ("quero comprar uma camisa", "vou levar duas", "levo esta", "quero 2 camisas", "posso levar o perfume?")),
        )
        for regra, frases in claras:
            for frase in frases:
                with self.subTest(frase):
                    self.assertEqual(intencao_por_regras(frase), regra)
                    self.assertFalse(regra_incerta(frase, regra))
        for frase in ("onde ficam os cabos?", "em que prateleira ficam?"):
            self.assertNotEqual(intencao_por_regras(frase), "info_loja", frase)


class TestAGuardaQueNaoVeAConversa(ComEstado):
    """O classificador de guarda barra tudo: o que responde a uma pergunta nossa passa na mesma."""

    PORTAS = {**Geradas.PORTAS, "classificador_de_guarda": lambda _t, _e: "out_of_domain"}

    def test_o_nao_a_quer_esvaziar_mostra_o_carrinho(self) -> None:
        tinha = self.compra_uma()
        for frase in ("não", "afinal não", "não, deixa estar", "afinal não quero", "não esvazies, por favor"):  # KAM-639
            with self.subTest(frase):
                self.fala("não quero esta cor")
                self.assertEqual(self.texto, T["quer_esvaziar"])
                final = self.fala(frase)
                self.assertEqual(self.carrinho(final), tinha)
                self.assertIn("Camisa", self.texto)
                self.assertNotIn("Só posso ajudar", self.texto)

    def test_um_nao_sozinho_nunca_e_fora_de_ambito(self) -> None:
        """Com as opcoes por ler, ou com o modelo a dizer «outro», o carrinho fica e volta a ver-se."""
        tinha = self.compra_uma()
        self.le["não"] = self.le["sim"] = "outro"
        vistas = len(self.viu)
        self.fala("não")
        self.assertEqual(self.texto, "Não percebi qual quer. Escolha uma destas opções.")
        self.fala("não quero esta cor")
        with mock.patch("kamba_agr.verticais.vendedor.classificacao.opcoes_abertas", mock.AsyncMock(return_value=None)):
            for frase in ("não", "sim"):
                final = self.fala(frase)
                self.assertIn("Camisa", self.texto)
                self.assertEqual(self.carrinho(final), tinha)
        self.assertEqual(len(self.viu), vistas, "nao se gasta uma chamada com um «não»")

    def test_fora_de_ambito_continua_fora(self) -> None:
        self.compra_uma()
        self.fala("quem ganhou o jogo ontem")
        self.assertIn("Só posso ajudar", self.texto)
        self.assertIn("colega", self.texto)
        self.assertTrue(self.fala("sim").get("handoff"), "o «sim» responde ao colega, e nao ao carrinho")

    def test_sem_carrinho_nem_pergunta_a_guarda_manda(self) -> None:
        self.fala("não quero esta cor")
        self.assertIn("Só posso ajudar", self.texto)


class TestOQueSeMandaAoModelo(ComEstado):
    def test_vai_o_ponto_da_conversa_e_nenhum_valor(self) -> None:
        self.compra_uma()
        self.fala("e então, mano")
        ponto = str(self.viu[-1][1])
        self.assertIn("um carrinho aberto", ponto)
        self.assertIn("levantar o pedido na loja ou recebe-lo em casa", ponto)
        for proibido in ("Camisa", "12", "Kz", CAMISA):
            self.assertNotIn(proibido, ponto)

    def test_o_pedido_leva_os_dois_blocos_e_a_saida_nao_sei(self) -> None:
        vistas: list[Any] = []

        class Cliente:
            def chamar(self, _papel: str, mensagens: Any, _ctx: Any) -> Any:
                vistas.append([m["content"] if isinstance(m, dict) else str(m.conteudo) for m in mensagens])
                return type("R", (), {"texto": "nao_sei."})()

        estado = {"tenant_id": "t", "thread_id": "x", "turn_id": "y", "vertical": "vendedor"}
        c = ClassificadorDeIntencao(Cliente())
        self.assertIsNone(c.com_estado("e então?", estado, "o cliente nao tem carrinho aberto"))
        self.assertIsNone(c.com_estado("e então?", estado))
        self.assertIn('origem="ponto_da_conversa"', vistas[0][1])
        self.assertIn(NAO_SEI, vistas[0][0])
        self.assertNotIn(NAO_SEI, vistas[1][0], "sem a flag, o pedido ao modelo e o de sempre")
        self.assertTrue(SISTEMA_COM_O_PONTO.startswith(SISTEMA_DA_INTENCAO))
        self.assertNotIn(NAO_SEI, INTENCOES)


class TestOCarrinhoQueVenceu(ComEstado):
    """O relogio vence o carrinho entre dois turnos, e o ponto da conversa acompanha-o."""

    def test_deixa_de_esperar_por_uma_confirmacao(self) -> None:
        self.compra_uma()
        self.conversa.relogio.avancar(2 * 86_400)
        final = self.fala("qual é o horário?")
        self.assertEqual(final["stage"], "browsing")
        self.assertTrue(final["cart"]["cart_id"], "o carrinho fica, para se poder oferecer outra vez")


class TestSemAFlag(ComEstado):
    PORTAS = {**Geradas.PORTAS, "estado_da_conversa": False}

    def test_o_carrinho_que_venceu_como_antes(self) -> None:
        self.compra_uma()
        self.conversa.relogio.avancar(2 * 86_400)
        self.assertEqual(self.fala("qual é o horário?")["stage"], "awaiting_confirm")

    def test_tudo_como_antes(self) -> None:
        self.compra_uma()
        self.assertEqual(self.carrinho(self.fala("deixa estar")), {})
        self.le["chama lá a chefia"] = "humano"
        self.assertTrue(self.fala("chama lá a chefia").get("handoff"))
        self.assertIsNone(self.viu[-1][1])


class TestAMoradaQueSeCorrige(ComEntrega):
    PORTAS = {**ComEntrega.PORTAS, "estado_da_conversa": True}

    def _referencias(self) -> list[str]:
        return [str(m["referencia"]) for m in self.com.moradas.values()]

    def test_outra_rua_toma_o_lugar_da_primeira(self) -> None:
        for dito in ("é Rua 9", "afinal é na rua da escola", "não é a Rua 5, é a Rua 9"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.ate_a_referencia()
                self.diz("Rua 5, casa azul")
                self.confirmar()
                self.diz(dito)
                self.confirmar()
                self.assertEqual(self._referencias()[-1], dito)

    def test_um_pormenor_junta_se(self) -> None:
        self.ate_a_referencia()
        for dito in ("Rua 5, casa azul", "portão verde", "é perto do banco"):
            self.diz(dito)
        self.assertEqual(self._referencias(), ["Rua 5, casa azul / portão verde / é perto do banco"])


if __name__ == "__main__":
    unittest.main()
