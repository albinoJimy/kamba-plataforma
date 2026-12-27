"""KAM-460: o «cancelar» com uma encomenda registada diz que ela continua registada.

As conversas correm no grafo inteiro, turno a turno, como no `test_carrinho_entre_turnos`. O COM
dos ensaios responde ao `list-orders` com o que ele proprio registou, pela porta de producao.
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any

import test_com
import test_vendedor as tv
from kamba_agr.encomendas_abertas import EncomendasAbertas
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.tls.erros import UPSTREAM_DOWN
from kamba_agr.verticais.vendedor import encaminhadores
from kamba_agr.verticais.vendedor.arestas import CANCELAMENTO_POR_CONFIRMAR, PEDIDO_CONTINUA_REGISTADO
from kamba_agr.verticais.vendedor.cancelamento import PRAZO_PARA_O_COLEGA_S, resposta_ao_cancelar
from kamba_agr.verticais.vendedor.textos import MSG_CANCELADO, TEXTOS_DO_CANCELAMENTO
from test_carrinho_entre_turnos import ComDoCarrinho, Conversa

ROTA = "/internal/list-orders"
COLEGA = ("falar_com_humano",)
LARGOU = TEXTOS_DO_CANCELAMENTO["carrinho_largado"]
OUTRO_CONTACTO = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


class ComComLista(ComDoCarrinho):
    """O COM com o `list-orders`: as encomendas que o ensaio la pos, da mais recente para tras."""

    def __init__(self) -> None:
        super().__init__()
        self.registadas: list[dict[str, Any]] = []
        self.em_baixo = False

    def registar(self, numero: str, estado: str = "aguarda_pagamento", contacto: str = test_com.CONTACTO) -> None:
        self.registadas.insert(
            0,
            {
                "orderId": f"id-{numero}",
                "numeroPublico": numero,
                "estado": estado,
                "contactId": contacto,
                "totalMinor": "1250000",
                "currency": "AOA",
            },
        )

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        if not url.endswith(ROTA):
            resposta = super().transporte(url, cabecalhos, corpo, timeout)
            if url.endswith("/internal/create-order") and (resposta.estado == 200 or self.perder_a_resposta):
                self.registar("K7PX2QA9")
            return resposta
        self.pedidos.append({"rota": ROTA, "corpo": dict(corpo)})
        if self.em_baixo:
            return RespostaDoCom(503, {"tipo": "erro", "erro": UPSTREAM_DOWN})
        return RespostaDoCom(200, {"tipo": "ok", "valor": {"itens": self.registadas, "proximo": None}})


class ComEncomenda(unittest.TestCase):
    PORTAS: dict[str, Any] = {}

    def setUp(self) -> None:
        self.com = ComComLista()
        self.hnd = tv.Handoff()
        self.modelo: list[str] = []
        self.conversa = self.nova()

    def nova(self, **portas: Any) -> Conversa:
        return Conversa(
            com=self.com,
            hnd=self.hnd,
            encomendas_abertas=EncomendasAbertas(self.com.cliente()),
            classificador=lambda texto: self.modelo.append(texto) or "outro",
            **{**self.PORTAS, **portas},
        )

    @property
    def ultima(self) -> tuple[str, tuple[str, ...]]:
        texto, _, botoes = self.conversa.saida.enviadas[-1]
        # A primeira resposta da conversa leva a apresentacao antes.
        return texto.removeprefix("Sou o assistente automatico de Casa Bela.\n"), tuple(botoes)

    def confirmar(self) -> None:
        self.conversa.turno(botao=self.conversa.propor())
        self.assertEqual(len(self.com.encomendas), 1)

    def assertContinua(self, *numeros: str, largou: bool = False) -> None:
        texto, botoes = self.ultima
        for numero in numeros:
            self.assertIn(numero, texto)
        self.assertIn("continua", texto)
        self.assertNotIn(MSG_CANCELADO, texto)
        self.assertEqual(LARGOU in texto, largou)
        self.assertEqual(botoes, COLEGA)


class TestOQueSeDiz(ComEncomenda):
    def test_confirmar_e_escrever_cancelar(self) -> None:
        for texto in ("cancelar", "Cancelar.", "quero cancelar a minha encomenda", "cancele isso", "anulem o pedido"):
            with self.subTest(texto):
                self.setUp()
                self.confirmar()
                self.conversa.turno(texto)
                self.assertContinua("K7PX2QA9")
                self.assertEqual(self.modelo, [])
                self.assertEqual(self.com.registadas[0]["estado"], "aguarda_pagamento")

    def test_confirmar_e_tocar_no_cancelar_do_resumo_antigo(self) -> None:
        self.confirmar()
        self.conversa.turno(botao="cancelar")
        self.assertContinua("K7PX2QA9")

    def test_noutra_conversa_le_se_no_com(self) -> None:
        self.com.registar("AAAA2222", "paga")
        self.conversa.turno("quero cancelar a minha encomenda")
        self.assertContinua("AAAA2222")
        corpo = [p["corpo"] for p in self.com.pedidos if p["rota"] == ROTA][-1]
        self.assertEqual((corpo["contact_id"], corpo["nao_concluidas"]), (test_com.CONTACTO, True))

    def test_so_com_carrinho_e_como_hoje(self) -> None:
        self.conversa.propor()
        final = self.conversa.turno("cancelar")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"], ()))
        self.assertIsNone(final["cart"])

    def test_sem_carrinho_nem_leitura_das_encomendas_nao_diz_que_esvaziou(self) -> None:
        self.assertEqual(resposta_ao_cancelar({"turn_id": "t"}), MSG_CANCELADO)
        lido = {"turn_id": "t", "cancelamento_pedido": {"turn_id": "t", "carrinho": True}}
        self.assertEqual(resposta_ao_cancelar(lido), TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"])

    def test_encomenda_e_carrinho_diz_as_duas_coisas(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.propor()
        final = self.conversa.turno("cancelar")
        self.assertContinua("AAAA2222", largou=True)
        self.assertIsNone(final["cart"])

    def test_um_carrinho_vencido_nao_se_diz_largado(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.propor()
        self.conversa.relogio.avancar(1_801)
        self.conversa.turno("cancelar")
        self.assertContinua("AAAA2222")

    def test_o_turno_repetido_diz_o_mesmo(self) -> None:
        """O carrinho ja saiu do *checkpoint* na primeira volta."""
        self.com.registar("AAAA2222")
        self.conversa.propor()
        repetido = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggREPETIDO"
        for _ in range(2):
            self.conversa.turno("cancelar", wamid=repetido)
            self.assertContinua("AAAA2222", largou=True)

    def test_varias_encomendas_dizem_se_e_o_excesso_tambem(self) -> None:
        for numero in ("AAAA2222", "BBBB3333", "CCCC4444"):
            self.com.registar(numero)
        self.conversa.turno("cancelar")
        self.assertContinua("AAAA2222", "BBBB3333", "CCCC4444")
        self.com.registar("DDDD5555")
        self.conversa.turno("cancelar")
        self.assertContinua("DDDD5555", "CCCC4444", "BBBB3333")
        self.assertNotIn("AAAA2222", self.ultima[0])
        self.assertIn("vários pedidos", self.ultima[0])

    def test_uma_encomenda_que_ja_acabou_nao_continua(self) -> None:
        for estado in ("entregue", "expirada", "cancelada", "reembolsada", "reembolso_pendente"):
            with self.subTest(estado):
                self.setUp()
                self.com.registar("AAAA2222", estado)
                self.conversa.propor()
                self.conversa.turno("cancelar")
                self.assertEqual(self.ultima[0], TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"])

    def test_a_encomenda_de_outro_contacto_nao_aparece(self) -> None:
        """O COM filtra pelo contacto. Se um dia nao filtrar, nada dele sai ao cliente."""
        self.com.registar("ALHEIA22", contacto=OUTRO_CONTACTO)
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["por_confirmar"], COLEGA))

    def test_o_modelo_nao_poe_o_cancelar_fora_do_ambito(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa = self.nova(classificador_de_guarda=lambda _texto, _estado: "out_of_domain")
        self.conversa.turno("anulem isso")
        self.assertContinua("AAAA2222")


    def test_a_referencia_escrita_escolhe_a_encomenda(self) -> None:
        self.com.registar("AAAA2222")
        self.com.registar("BBBB3333")
        self.conversa.turno("cancela a encomenda AAAA2222")
        self.assertContinua("AAAA2222")
        self.assertNotIn("BBBB3333", self.ultima[0])
        self.conversa.turno(botao="falar_com_humano")
        resumo = self.hnd.recebido[-1]["resumo"]
        self.assertIn("O cliente quer cancelar o pedido AAAA2222.", resumo)
        self.assertEqual(resumo.count("quer cancelar"), 1)

    def test_uma_referencia_que_nao_esta_aberta_nao_soa_a_cancelada(self) -> None:
        for registadas in ([], [("AAAA2222", "entregue")], [("AAAA2222", "reembolso_pendente"), ("BBBB3333",)]):
            with self.subTest(registadas):
                self.setUp()
                for uma in registadas:
                    self.com.registar(*uma)
                self.conversa.turno("cancela a encomenda AAAA2222")
                esperado = TEXTOS_DO_CANCELAMENTO["por_achar"].format(pedido="AAAA2222")
                self.assertEqual(self.ultima, (esperado, COLEGA))

    def test_sem_encomenda_nem_carrinho_diz_que_nao_encontra(self) -> None:
        self.conversa.turno("quero cancelar a minha encomenda")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["nenhum"], COLEGA))


class TestAReferenciaASeguir(ComEncomenda):
    """O telefone do fundador, 2026-12-24: «cancelar», e depois so a referencia."""

    def setUp(self) -> None:
        super().setUp()
        for numero in ("AAAA2222", "BBBB3333", "KXYZWVTS"):
            self.com.registar(numero)

    def resumo(self) -> str:
        self.conversa.turno(botao="falar_com_humano")
        return self.hnd.recebido[-1]["resumo"]

    def test_escolhe_a_e_repete_que_nao_se_cancela_aqui(self) -> None:
        for texto in ("AAAA2222", "aaaa2222", "é o AAAA2222, por favor", "o pedido AAAA2222"):
            with self.subTest(texto):
                self.setUp()
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual(
                    self.ultima, (TEXTOS_DO_CANCELAMENTO["continua"].format(pedido="AAAA2222"), COLEGA)
                )
                self.assertEqual(self.modelo, [])
                self.assertIn("O cliente quer cancelar o pedido AAAA2222.", self.resumo())
                self.assertNotIn("cancelar o pedido BBBB3333", self.hnd.recebido[-1]["resumo"])

    def test_uma_referencia_so_de_letras_em_maiusculas(self) -> None:
        self.conversa.turno("cancelar")
        self.conversa.turno("KXYZWVTS")
        self.assertContinua("KXYZWVTS")
        self.assertNotIn("AAAA2222", self.ultima[0])

    def test_duas_referencias_vao_as_duas(self) -> None:
        self.conversa.turno("cancelar")
        self.conversa.turno("AAAA2222 e BBBB3333")
        self.assertContinua("AAAA2222", "BBBB3333")
        self.assertNotIn("KXYZWVTS", self.ultima[0])
        self.assertIn("O cliente quer cancelar os pedidos BBBB3333 e AAAA2222.", self.resumo())

    def test_outra_referencia_a_seguir_a_primeira(self) -> None:
        self.conversa.turno("cancelar")
        self.conversa.turno("AAAA2222")
        self.conversa.turno("BBBB3333")
        self.assertContinua("BBBB3333")
        self.assertNotIn("AAAA2222", self.ultima[0])

    def test_uma_que_nao_e_dele_diz_que_nao_encontra(self) -> None:
        self.conversa.turno("cancelar")
        self.conversa.turno("ZZZZ9999")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["por_achar"].format(pedido="ZZZZ9999"), COLEGA))

    def test_sem_nenhuma_por_concluir_tambem(self) -> None:
        self.com.registadas.clear()
        self.conversa.turno("cancelar a minha encomenda")
        self.conversa.turno("ZZZZ9999")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["por_achar"].format(pedido="ZZZZ9999"), COLEGA))

    def test_o_turno_repetido_diz_o_mesmo(self) -> None:
        self.conversa.turno("cancelar")
        for _ in range(2):
            self.conversa.turno("AAAA2222", wamid="wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggREFREPETIDA")
            self.assertContinua("AAAA2222")

    def test_o_modelo_de_guarda_nao_a_poe_fora_do_ambito(self) -> None:
        self.conversa = self.nova(classificador_de_guarda=lambda _texto, _estado: "out_of_domain")
        self.conversa.turno("cancelar")
        self.conversa.turno("AAAA2222")
        self.assertContinua("AAAA2222")

    def test_o_que_nao_fala_de_cancelar_segue_para_a_consulta(self) -> None:
        """Sem o «cancelar» antes, a perguntar, ou a dizer que pagou, nada disto entra."""
        for antes, texto in (
            (None, "AAAA2222"),
            ("cancelar", "AAAA2222?"),
            ("cancelar", "já paguei o AAAA2222"),
            ("cancelar", "qual é o estado do pedido AAAA2222"),
            ("não quero cancelar", "AAAA2222"),
        ):
            with self.subTest(texto, antes=antes):
                self.setUp()
                if antes:
                    self.conversa.turno(antes)
                self.conversa.turno(texto)
                self.assertNotIn("Se o quer cancelar", self.ultima[0])


class TestQuemQuerEQuemNaoQuer(ComEncomenda):
    """A loja age pelo resumo: so leva «quer cancelar» quem o disse."""

    def resumo_depois_de(self, *textos: str) -> str:
        self.setUp()
        self.com.registar("AAAA2222")
        for texto in textos:
            self.conversa.turno(texto)
        self.resposta = self.ultima
        self.conversa.turno(botao="falar_com_humano")
        return self.hnd.recebido[-1]["resumo"]

    def test_quem_quer(self) -> None:
        for texto in (
            "já não quero a encomenda", "já não vou querer a encomenda", "não vou querer mais a encomenda",
            "apaga o meu pedido", "afinal já não preciso da encomenda", "podem anular", "quero desistir da compra",
            "CANCELA A ENCOMENDA KB-AAAA2222",
        ):
            with self.subTest(texto):
                self.assertIn("O cliente quer cancelar o pedido AAAA2222.", self.resumo_depois_de(texto))
                self.assertIn("AAAA2222 continua registado", self.resposta[0])

    def test_quem_nao_quer(self) -> None:
        for textos in (
            ("não quero cancelar a encomenda",), ("não cancelem a minha encomenda, estou a caminho",),
            ("nunca pedi para cancelar",), ("cancelar", "afinal não quero cancelar"),
        ):
            with self.subTest(textos):
                resumo = self.resumo_depois_de(*textos)
                self.assertNotIn("cancelar", resumo)
                self.assertNotIn("A conversa era sobre", resumo)
                self.assertEqual(self.resposta[0], TEXTOS_DO_CANCELAMENTO["fica_como_esta"])

    def test_quem_nao_disse_que_queria(self) -> None:
        for texto in ("não quero mais nada, obrigado", "deixa estar, eu espero"):
            with self.subTest(texto):
                resumo = self.resumo_depois_de(texto)
                self.assertNotIn("quer cancelar", resumo)
                self.assertIn("A conversa era sobre o pedido AAAA2222.", resumo)
                self.assertIn("AAAA2222 continua registado", self.resposta[0])

    def test_nao_querer_cancelar_deixa_o_carrinho(self) -> None:
        self.conversa.propor()
        self.assertIsNotNone(self.conversa.turno("não quero cancelar")["cart"])

    def test_cancelar_outra_coisa_nao_larga_o_carrinho(self) -> None:
        self.conversa = self.nova(classificador_de_guarda=lambda _texto, _estado: "out_of_domain")
        self.conversa.propor()
        for texto in ("cancelaram o jogo do Petro ontem?", "cancelei a viagem ao Lubango"):
            with self.subTest(texto):
                self.assertIsNotNone(self.conversa.turno(texto)["cart"])

    def test_uma_pergunta_com_nao_quero_gastar_tem_resposta(self) -> None:
        self.com.registar("AAAA2222")
        self.assertEqual(self.conversa.turno("não quero gastar muito, tem camisa azul?")["intent"], "produto")


class TestSemOCom(ComEncomenda):
    def test_com_em_baixo_nao_diz_que_cancelou(self) -> None:
        self.com.em_baixo = True
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["por_confirmar"], COLEGA))
        self.assertEqual(self.com.contar("list-orders"), 2)

    def test_com_em_baixo_e_carrinho_larga_e_diz(self) -> None:
        self.conversa.propor()
        self.com.em_baixo = True
        final = self.conversa.turno("cancelar")
        self.assertEqual(self.ultima[0], f"{LARGOU} {TEXTOS_DO_CANCELAMENTO['por_confirmar']}")
        self.assertIsNone(final["cart"])

    def test_uma_criacao_incerta_nunca_da_cancelado(self) -> None:
        self.com.perder_a_resposta = True
        self.conversa.turno(botao=self.conversa.propor())
        self.com.perder_a_resposta = False
        self.com.registadas.clear()
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima[0], TEXTOS_DO_CANCELAMENTO["por_confirmar"])


class TestOColega(ComEncomenda):
    def resumo(self) -> str:
        return self.hnd.recebido[-1]["resumo"]

    def test_o_sim_e_o_botao_levam_a_referencia(self) -> None:
        for passo in ({"texto": "sim"}, {"botao": "falar_com_humano"}):
            with self.subTest(passo):
                self.setUp()
                self.com.registar("AAAA2222")
                self.conversa.turno("cancelar")
                self.conversa.turno(**passo)
                self.assertIn("O cliente quer cancelar o pedido AAAA2222.", self.resumo())

    def test_o_com_em_baixo_tambem_se_diz_ao_colega(self) -> None:
        self.com.em_baixo = True
        self.conversa.turno("cancelar")
        self.conversa.turno("sim")
        self.assertIn("O cliente quer cancelar um pedido, e o assistente não conseguiu ver qual.", self.resumo())

    def test_ao_fim_de_um_dia_ja_nao_se_diz(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.turno("cancelar")
        self.conversa.relogio.avancar(PRAZO_PARA_O_COLEGA_S + 1)
        self.conversa.turno(botao="falar_com_humano")
        self.assertNotIn("cancelar", self.resumo())

    def test_sem_encomenda_nao_ha_nada_a_dizer(self) -> None:
        self.conversa.propor()
        self.conversa.turno("cancelar")
        self.conversa.turno(botao="falar_com_humano")
        self.assertNotIn("cancelar", self.resumo())


class TestCancelarEOutraCoisa(ComEncomenda):
    """O lote do KAM-426: «cancela» e, a seguir, outro pedido."""

    def lote(self, *textos: str) -> dict[str, Any]:
        entrada = self.conversa.entrada(textos[-1])
        entrada["messages"] = [{"role": "user", "content": t, "id": f"m{i}"} for i, t in enumerate(textos)]
        entrada["mensagens_do_turno"] = tuple(m["id"] for m in entrada["messages"])
        return asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))

    def test_a_compra_segue_e_o_pedido_que_continua_diz_se(self) -> None:
        self.com.registar("AAAA2222")
        final = self.lote("cancela", "quero comprar uma camisa azul")
        self.assertIn(PEDIDO_CONTINUA_REGISTADO, final["avisos"])
        self.assertIn(TEXTOS_DO_CANCELAMENTO["aviso_continua"], self.ultima[0])
        self.assertNotIn(LARGOU, self.ultima[0])
        self.assertEqual(final["stage"], "awaiting_confirm")

    def test_uma_pesquisa_sem_resultado_tambem_o_diz(self) -> None:
        self.com.registar("AAAA2222")
        self.lote("cancela", "tem helicopteros?")
        self.assertTrue(self.ultima[0].startswith(TEXTOS_DO_CANCELAMENTO["aviso_continua"]))
        self.assertEqual(self.ultima[1], COLEGA)

    def test_o_carrinho_que_largou_tambem_se_diz(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.propor()
        self.lote("cancela", "qual e o horario?")
        self.assertTrue(self.ultima[0].startswith(f"{LARGOU}\n{TEXTOS_DO_CANCELAMENTO['aviso_continua']}"))

    def test_sem_o_com_diz_se_que_nao_se_sabe(self) -> None:
        self.com.em_baixo = True
        final = self.lote("cancela", "qual e o horario?")
        self.assertIn(CANCELAMENTO_POR_CONFIRMAR, final["avisos"])

    def test_o_pedido_de_colega_leva_a_referencia(self) -> None:
        self.com.registar("AAAA2222")
        self.lote("cancela a encomenda", "quero falar com uma pessoa")
        self.assertIn("O cliente quer cancelar o pedido AAAA2222.", self.hnd.recebido[-1]["resumo"])

    def test_sem_encomenda_nao_ha_aviso(self) -> None:
        final = self.lote("cancela", "quero comprar uma camisa azul")
        self.assertEqual(tuple(final["avisos"]), ())


class TestComVariasLinhas(ComEncomenda):
    """«cancela a encomenda da camisa azul» so mexia no carrinho, e calava a registada."""

    PORTAS = {"varias_linhas": True, "jornada": True}
    lote = TestCancelarEOutraCoisa.lote

    def test_a_encomenda_registada_diz_se_com_o_artigo_nomeado(self) -> None:
        for texto in ("cancela a encomenda da camisa azul", "já não quero a encomenda da camisa azul"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar("AAAA2222")
                self.conversa.propor()
                self.conversa.turno(texto)
                self.assertIn(TEXTOS_DO_CANCELAMENTO["aviso_continua"], self.ultima[0])
                self.assertEqual(self.ultima[1], COLEGA)
                self.conversa.turno(botao="falar_com_humano")
                self.assertIn("O cliente quer cancelar o pedido AAAA2222.", self.hnd.recebido[-1]["resumo"])

    def test_no_lote_tambem(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.propor()
        self.lote("cancela a encomenda da camisa azul", "qual e o horario?")
        self.assertIn(TEXTOS_DO_CANCELAMENTO["aviso_continua"], self.ultima[0])

    def test_sem_encomenda_nao_ha_aviso(self) -> None:
        self.conversa.propor()
        self.assertNotIn(PEDIDO_CONTINUA_REGISTADO, self.conversa.turno("cancela a camisa azul")["avisos"])

    def test_cancelar_so(self) -> None:
        self.com.registar("AAAA2222")
        self.conversa.propor()
        self.conversa.turno("cancelar")
        self.assertContinua("AAAA2222", largou=True)


class TestComOModeloEmBaixo(ComEncomenda):
    def test_o_cancelar_escrito_diz_a_verdade_e_nao_o_menu(self) -> None:
        base = {"intent": "outro", "degradado": {"motivo": "breaker"}, "input_kind": "text"}
        for texto, destino in (("cancelar", "other"), ("não quero cancelar", "other"), ("bla bla", "menu")):
            estado = {**base, "messages": [{"role": "user", "content": texto}]}
            self.assertEqual(encaminhadores.r_intent(estado), destino, texto)


if __name__ == "__main__":
    unittest.main()
