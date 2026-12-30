"""KAM-399: o cliente cancela uma encomenda na conversa.

O arnes e o do `test_cancelar_com_encomenda`, com o COM a dizer quem cancela cada encomenda e a
responder ao `/internal/cancel-order`. Os casos sao os do ticket.
"""

from __future__ import annotations

import unittest
from typing import Any

import test_com
from kamba_agr import escolhas
from kamba_agr.cancelamento_da_encomenda import (
    DESFECHOS,
    RECUSAS,
    CancelamentoPorConfirmar,
    CancelamentosPeloCom,
)
from kamba_agr.saida import MAXIMO_DO_TEXTO_COM_BOTOES, titulo_do_botao
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.tls.erros import UPSTREAM_DOWN
from kamba_agr.verticais.vendedor import cancelar_encomenda, encaminhadores
from kamba_agr.verticais.vendedor.arestas import CARRINHO_LARGADO, PEDIDO_POR_CANCELAR
from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada
from kamba_agr.verticais.vendedor.estado_da_venda import CANCELAMENTO, passo_do_turno
from kamba_agr.verticais.vendedor.textos import (
    FRASE_DO_AVISO,
    TEXTOS_DE_CANCELAR_A_ENCOMENDA as TEXTOS,
    TEXTOS_DO_CANCELAMENTO,
)
from test_cancelar_com_encomenda import COLEGA, OUTRO_CONTACTO, ComComLista, ComEncomenda, Conversa

ROTA = "/internal/cancel-order"
A, B = "AAAA2222", "BBBB3333"
SIM, NAO = f"desistir:sim:{A}", f"desistir:nao:{A}"
TOTAL = "12 500 Kz"


class ComQueCancela(ComComLista):
    def __init__(self) -> None:
        super().__init__()
        self.canceladas: list[str] = []
        #: O desfecho por encomenda; a omissao e `cancelada`.
        self.desfechos: dict[str, dict[str, Any]] = {}
        self.sem_resposta = 0
        #: O que se perde e so a resposta: a encomenda cancelou-se.
        self.perde_so_a_resposta = False

    def registar(self, numero: str, estado: str = "aguarda_pagamento", contacto: str = test_com.CONTACTO,
                 quem: str | None = "cliente", **mais: Any) -> None:
        super().registar(numero, estado, contacto)
        self.registadas[0].update(mais, **({"cancelamento": quem} if quem else {}))

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        if not url.endswith(ROTA):
            resposta = super().transporte(url, cabecalhos, corpo, timeout)
            if url.endswith("/internal/list-orders") and resposta.estado == 200:
                vivas = [e for e in self.registadas if e["estado"] != "cancelada"]
                resposta.corpo["valor"]["itens"] = vivas
            if url.endswith("/internal/get-order") and resposta.estado == 200:
                da_loja = [e for e in self.registadas if e["numeroPublico"] == corpo.get("order_id")]
                resposta.corpo["valor"].update(da_loja[0] if da_loja else {})
            return resposta
        self.pedidos.append({"rota": ROTA, "corpo": dict(corpo)})
        encomenda = next(
            (e for e in self.registadas
             if (e["orderId"], e["contactId"]) == (corpo["order_id"], corpo["contact_id"])),
            None,
        )
        if self.sem_resposta:
            self.sem_resposta -= 1
            if self.perde_so_a_resposta:
                encomenda["estado"] = "cancelada"
            return RespostaDoCom(503, {"tipo": "erro", "erro": UPSTREAM_DOWN})
        desfecho = self.desfechos.get(encomenda["numeroPublico"], {"feito": True, "desfecho": "cancelada"})
        if desfecho.get("desfecho") == "cancelada":
            encomenda["estado"] = "cancelada"
        self.canceladas.append(encomenda["numeroPublico"])
        return RespostaDoCom(200, {"tipo": "ok", "valor": {**desfecho, "numeroPublico": A}})


class Cancelar(ComEncomenda):
    def setUp(self) -> None:
        super().setUp()
        self.com = ComQueCancela()
        #: O que saiu entre dois turnos, e o *checkpoint* nao sabe: um evento, ou um colega.
        self.fora_do_turno: tuple[str, ...] | None = None
        self.conversa = self.nova()

    def nova(self, **portas: Any) -> Conversa:
        portas = {"ultima_resposta": self.no_ecra, **portas}
        return super().nova(cancelamentos=CancelamentosPeloCom(self.com.cliente()), **portas)

    def no_ecra(self, _estado: Any) -> tuple[str, ...]:
        return tuple(self.conversa.saida.enviadas[-1][2]) if self.fora_do_turno is None else self.fora_do_turno

    @property
    def lista(self) -> tuple[str, ...]:
        return tuple(l["id"] for l in self.conversa.saida.listas[-1])

    def assertPergunta(self, numero: str = A) -> None:
        texto, botoes = self.ultima
        self.assertTrue(texto.endswith(f"o pedido {numero}?"), texto)
        self.assertIn(TOTAL, texto)
        self.assertEqual(botoes, (f"desistir:sim:{numero}", f"desistir:nao:{numero}"))
        self.assertEqual(self.com.canceladas, [])


class TestUma(Cancelar):
    def test_pergunta_com_a_referencia_e_o_total_e_cancela_no_sim(self) -> None:
        self.com.registar(A)
        self.conversa.turno("quero cancelar a minha encomenda")
        self.assertPergunta()
        self.assertEqual([titulo_do_botao(b) for b in self.ultima[1]], ["Sim, cancelar", "Manter pedido"])
        final = self.conversa.turno(botao=SIM)
        self.assertEqual(self.ultima, (TEXTOS["cancelada"].format(pedido=A), ()))
        self.assertEqual(self.com.canceladas, [A])
        self.assertIsNone(final["cancelamento_pedido"])
        self.assertEqual(self.modelo, [])

    def test_so_o_cancelado_deixa_de_esperar_pelo_pagamento(self) -> None:
        """KAM-597. Uma fotografia a seguir ao «não» ainda ouve que nao confirma o pagamento."""
        for resposta, estagio in (("não", "awaiting_payment"), ("sim", "done")):
            with self.subTest(resposta):
                self.setUp()
                self.confirmar()
                self.assertEqual(self.conversa.turno("cancelar")["stage"], "awaiting_payment")
                self.assertEqual(self.conversa.turno(resposta)["stage"], estagio)

    def test_cancelar_um_nao_esquece_o_outro_por_pagar(self) -> None:
        self.com.registar("BBBB3333")
        self.confirmar()
        final = self.conversa.turno(botao="desistir:sim:BBBB3333")
        self.assertEqual((self.com.canceladas, final["stage"]), (["BBBB3333"], "awaiting_payment"))

    def test_um_pedido_que_ja_acabou_deixa_de_se_esperar(self) -> None:
        self.confirmar()
        self.com.registadas.clear()
        self.assertEqual(self.conversa.turno("cancelar")["stage"], "browsing")

    def test_por_aceitar_nao_fala_de_artigos_guardados(self) -> None:
        """KAM-586: a reserva so nasce quando a loja aceita."""
        self.com.registar(B, aprovacaoAte="2030-01-01T10:00:00Z")
        self.com.registadas[:] = [r for r in self.com.registadas if r["numeroPublico"] == B]
        self.conversa.turno("cancelar")
        self.assertIn(TEXTOS["confirmar_por_aceitar"].partition("{")[0], self.ultima[0])
        self.assertNotIn("guardados", self.ultima[0])
        self.conversa.turno("sim")
        self.assertEqual(self.com.canceladas, [B])

    def test_manter_nao_muda_nada(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.conversa.turno(botao=NAO)
        self.assertEqual(self.ultima, (TEXTOS["mantida"].format(pedido=A), ()))
        self.assertEqual((self.com.canceladas, self.com.registadas[0]["estado"]), ([], "aguarda_pagamento"))
        self.conversa.turno(botao="falar_com_humano")
        self.assertNotIn("cancelar", self.hnd.recebido[-1]["resumo"])

    def test_dois_toques_no_sim_dao_um_cancelamento(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        for _ in range(2):
            self.conversa.turno(botao=SIM)
        self.assertEqual(self.com.canceladas, [A])
        self.assertIn("cancelad", self.ultima[0])

    def test_manter_depois_de_cancelar_nao_diz_que_continua(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.conversa.turno(botao=SIM)
        self.conversa.turno(botao=NAO)
        self.assertNotIn("continua", self.ultima[0])

    def test_o_sim_escrito_vale_pelo_toque(self) -> None:
        for texto in ("sim", "Sim, cancelar", "sim, por favor", "Confirmo", "pode cancelar", "quero", "claro",
                      "sim, quero cancelar o pedido", "podem cancelar a encomenda", "sim, pode"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar(A)
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual((self.com.canceladas, self.modelo), ([A], []))

    def test_querer_o_pedido_nao_o_cancela(self) -> None:
        for texto in ("sim, quero o pedido", "confirmo a encomenda", "confirmo o pedido", "sim quero a encomenda",
                      "sim o pedido", "quero o pedido"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar(A)
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual(self.com.canceladas, [])

    def test_o_sim_a_outra_mensagem_volta_a_perguntar(self) -> None:
        """Entre a pergunta e o «sim» chegou um aviso, ou falou um colega: so um toque cancela."""
        def em_baixo(_estado: Any) -> Any:
            raise ConnectionError("sem base")

        for depois in ((), ("falar_com_humano",), (f"desistir:sim:{B}",), em_baixo):
            with self.subTest(depois):
                self.setUp()
                self.com.registar(A)
                if callable(depois):
                    self.conversa = self.nova(ultima_resposta=depois)
                self.conversa.turno("cancelar")
                self.fora_do_turno = depois if isinstance(depois, tuple) else None
                self.conversa.turno("sim")
                self.assertPergunta()
                self.fora_do_turno = None
                self.conversa.turno(botao=SIM)
                self.assertEqual(self.com.canceladas, [A])

    def test_o_nao_a_outra_mensagem_nao_fala_de_cancelar(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.fora_do_turno = ("falar_com_humano",)
        self.conversa.turno("não")
        self.assertNotEqual(self.ultima[0], TEXTOS["mantida"].format(pedido=A))

    def test_nao_querer_mais_nada_nao_pergunta_se_cancela(self) -> None:
        for texto in ("não quero mais nada, obrigado", "deixa estar"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar(A)
                self.conversa.turno(texto)
                self.assertEqual(self.ultima[0], TEXTOS["aviso_por_cancelar"])
                self.conversa.turno("cancelar")
                self.assertPergunta()

    def test_o_nao_escrito_mantem(self) -> None:
        for texto in ("não", "Manter pedido", "deixe estar", "não quero cancelar", "não, obrigado", "quero manter"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar(A)
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual((self.com.canceladas, self.modelo), ([], []))
                self.assertEqual(self.ultima[0], TEXTOS["mantida"].format(pedido=A))

    def test_cancelar_outra_vez_volta_a_perguntar(self) -> None:
        for texto in ("cancelar", "quero cancelar", "cancela o pedido", "não quero o pedido"):
            with self.subTest(texto):
                self.setUp()
                self.com.registar(A)
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual(self.com.canceladas, [])
        self.setUp()
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.conversa.turno("cancelar")
        self.assertPergunta()

    def test_o_sim_so_vale_logo_a_seguir_a_pergunta(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.conversa.turno("qual é o horário?")
        self.conversa.turno("sim")
        self.assertEqual(self.com.canceladas, [])

    def test_sim_e_nao_no_mesmo_lote_nao_decidem(self) -> None:
        estado = {"messages": [{"role": "assistant", "id": "r", "content": TEXTOS["confirmar"].format(valor="", pedido=A)}]}
        for textos, esperado in ((("sim", "não"), None), (("sim", "por favor"), SIM), (("sim?",), None)):
            with self.subTest(textos):
                novo = {
                    "messages": [*estado["messages"], *({"role": "user", "id": t, "content": t} for t in textos)],
                    "mensagens_do_turno": textos,
                }
                self.assertEqual(cancelar_encomenda.resposta_escrita(novo), esperado)

    def test_o_modelo_de_guarda_nao_tira_a_resposta(self) -> None:
        self.com.registar(A)
        self.conversa = self.nova(classificador_de_guarda=lambda _t, _e: "out_of_domain")
        self.conversa.turno("cancelar")
        self.conversa.turno("sim")
        self.assertEqual(self.com.canceladas, [A])

    def test_sem_total_em_kwanzas_pergunta_na_mesma(self) -> None:
        self.com.registar(A, currency="USD")
        self.conversa.turno("cancelar")
        self.assertNotIn("Kz", self.ultima[0])
        self.assertEqual(self.ultima[1], (SIM, NAO))

    def test_a_de_outra_pessoa_nao_se_cancela(self) -> None:
        self.com.registar(A)
        self.conversa.turno(botao="desistir:sim:HJKMNPQR")
        self.assertEqual(self.com.canceladas, [])
        self.com.registar(B, contacto=OUTRO_CONTACTO)
        self.conversa.turno(botao=f"desistir:sim:{B}")
        self.assertEqual(self.com.canceladas, [])


class TestVarias(Cancelar):
    def setUp(self) -> None:
        super().setUp()
        self.com.registar(A)
        self.com.registar(B, "paga", quem="loja")

    def test_escolhe_na_lista_e_so_depois_confirma(self) -> None:
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima[0], TEXTOS["qual_cancelar"])
        self.assertEqual(self.lista, (f"desistir:{B}", f"desistir:{A}", "falar_com_humano"))
        linha = self.conversa.saida.listas[-1][1]
        self.assertEqual((linha["titulo"], linha["descricao"]), (f"Pedido {A}", f"À espera do pagamento, {TOTAL}"))
        self.conversa.turno(botao=f"desistir:{A}")
        self.assertPergunta()
        self.conversa.turno(botao=SIM)
        self.assertEqual(self.com.canceladas, [A])

    def test_a_referencia_escrita_escolhe(self) -> None:
        for abrir in ("cancelar", f"cancela a encomenda {B}"):
            with self.subTest(abrir):
                self.setUp()
                self.conversa.turno(abrir)
                self.conversa.turno(A)
                self.assertPergunta()
                self.assertEqual(self.modelo, [])

    def test_deixar_estar_com_a_lista_aberta_nao_volta_a_ela(self) -> None:
        for texto in ("não quero", "deixa estar", "não", "não, obrigado"):
            with self.subTest(texto):
                self.setUp()
                self.conversa = self.nova(classificador_de_guarda=lambda _t, _e: "out_of_domain")
                self.conversa.turno("cancelar")
                self.conversa.turno(texto)
                self.assertEqual(self.ultima[0], TEXTOS_DO_CANCELAMENTO["fica_como_esta"])
                self.assertEqual((self.com.canceladas, self.modelo), ([], []))

    def test_a_posicao_escrita_escolhe_e_nao_cancela(self) -> None:
        def no_ecra(_estado: Any) -> Any:
            (_, _, botoes), lista = self.conversa.saida.enviadas[-1], self.conversa.saida.listas[-1]
            return escolhas.aberta_de([{"id": b, "titulo": titulo_do_botao(b)} for b in botoes], lista)

        self.conversa = self.nova(jornada=True, tradutor=True, opcoes_abertas=no_ecra)
        self.conversa.turno("cancelar")
        self.conversa.turno("a segunda")
        self.assertPergunta()

    def test_mais_do_que_cabem_dizem_se_as_mais_recentes(self) -> None:
        for n in "23456789HJKM":
            self.com.registar(f"CCCC444{n}")
        self.conversa.turno("cancelar")
        self.assertEqual(len(self.lista), escolhas.MAXIMO_DE_OPCOES)
        self.conversa.turno(A)
        self.assertPergunta()

    def test_so_uma_se_cancela_por_aqui(self) -> None:
        self.com.registadas.clear()
        self.com.registar(B, "em_entrega", quem=None)
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.assertPergunta()


class TestJaSaiu(Cancelar):
    """KAM-408: uma que saiu, mesmo por pagar, nao se cancela, e o cliente ouve porque."""

    def test_diz_que_ja_saiu_ou_se_entregou_e_oferece_o_colega(self) -> None:
        for estado, entrega, texto in (
            ("aguarda_pagamento", "em_transito", "recusa_em_entrega"),
            ("aguarda_pagamento", "entregue", "recusa_entregue"),
            ("em_entrega", None, "recusa_em_entrega"),
        ):
            with self.subTest(estado=estado, entrega=entrega):
                self.com.registadas.clear()
                self.com.registar(A, estado, quem=None, entregaEstado=entrega)
                self.conversa = self.nova()
                self.conversa.turno("cancelar")
                self.assertEqual(self.ultima, (TEXTOS[texto].format(pedido=A), COLEGA))
                self.assertEqual(self.com.canceladas, [])

    def test_com_outra_que_se_cancela_pergunta_por_essa(self) -> None:
        self.com.registar(A)
        self.com.registar(B, quem=None, entregaEstado="em_transito")
        self.conversa.turno("cancelar")
        self.assertPergunta()

    def test_uma_que_falhou_nao_diz_que_vai_a_caminho(self) -> None:
        self.com.registar(A, quem=None, entregaEstado="falhada")
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima[0], TEXTOS_DO_CANCELAMENTO["continua"].format(pedido=A))


class TestPaga(Cancelar):
    def setUp(self) -> None:
        super().setUp()
        self.com.registar(A, "paga", quem="loja")

    def test_o_pedido_vai_a_loja(self) -> None:
        self.com.desfechos[A] = {"feito": True, "desfecho": "pedido"}
        self.conversa.turno("cancelar")
        self.assertPergunta()
        self.assertIn("é a loja que decide", self.ultima[0])
        self.conversa.turno(botao=SIM)
        self.assertEqual(self.ultima, (TEXTOS["pedido"].format(pedido=A), COLEGA))
        self.com.registadas[0]["cancelamento"] = "pedido"
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima, (TEXTOS["ja_pedido"].format(pedido=A), COLEGA))

    def test_manter_depois_de_pedir_nao_diz_que_nada_se_pediu(self) -> None:
        self.com.registadas[0]["cancelamento"] = "pedido"
        self.conversa.turno(botao=NAO)
        self.assertEqual(self.ultima, (TEXTOS["ja_pedido"].format(pedido=A), COLEGA))

    def test_manter_uma_que_ja_se_reembolsa_diz_o_estado_dela(self) -> None:
        self.com.registadas[0].update(estado="reembolso_pendente", cancelamento=None)
        self.conversa.turno(botao=NAO)
        self.assertNotIn("não cancelei", self.ultima[0])
        self.assertNotIn("continua registado", self.ultima[0])

    def test_a_regra_da_loja_reembolsa(self) -> None:
        self.com.desfechos[A] = {"feito": True, "desfecho": "reembolso"}
        self.conversa.turno("cancelar")
        self.conversa.turno("sim")
        self.assertEqual(self.ultima, (TEXTOS["reembolso"].format(pedido=A), COLEGA))


class TestQuandoNaoSePode(Cancelar):
    def test_o_que_mudou_entretanto_diz_se_com_o_motivo(self) -> None:
        for motivo in RECUSAS:
            with self.subTest(motivo):
                self.setUp()
                self.com.registar(A)
                self.com.desfechos[A] = {"feito": False, "motivo": motivo}
                self.conversa.turno("cancelar")
                self.conversa.turno(botao=SIM)
                self.assertEqual(self.ultima, (TEXTOS[f"recusa_{motivo}"].format(pedido=A), COLEGA))

    def test_sem_resposta_do_com_nao_diz_que_cancelou(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.com.sem_resposta = 2
        self.conversa.turno(botao=SIM)
        self.assertEqual(
            self.ultima, (TEXTOS["cancelar_por_confirmar"].format(pedido=A), (SIM, "falar_com_humano"))
        )
        self.conversa.turno("sim")
        self.assertEqual(self.com.canceladas, [A])

    def test_uma_falha_so_repete_se_sozinha(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.com.sem_resposta = 1
        self.conversa.turno(botao=SIM)
        self.assertEqual(self.ultima[0], TEXTOS["cancelada"].format(pedido=A))

    def test_a_leitura_em_baixo_da_o_mesmo_botao(self) -> None:
        self.com.registar(A)
        self.conversa.turno("cancelar")
        self.com.em_baixo = True
        for botao, texto in ((SIM, "cancelar_por_confirmar"), (f"desistir:{A}", "cancelar_por_ler")):
            with self.subTest(botao):
                self.conversa.turno(botao=botao)
                self.assertEqual(self.ultima, (TEXTOS[texto].format(pedido=A), (botao, "falar_com_humano")))
        self.conversa.turno(botao=NAO)
        # Sem se ver a encomenda nao se diz que nada se cancelou.
        self.assertEqual(self.ultima, (TEXTOS["mantida_por_ler"].format(pedido=A), COLEGA))


class TestComCarrinho(Cancelar):
    def test_quem_larga_o_carrinho_nao_e_perguntado_pela_encomenda(self) -> None:
        self.com.registar(A)
        self.conversa.propor()
        final = self.conversa.turno(botao="cancelar")
        self.assertIsNone(final["cart"])
        self.assertEqual(self.ultima, (TEXTOS["continua_outro"].format(pedido=A), (f"desistir:{A}",)))
        self.conversa.turno("sim")
        self.assertEqual(self.com.canceladas, [])
        self.conversa.turno(botao=f"desistir:{A}")
        self.assertPergunta()

    def test_com_varias_a_lista_diz_que_se_esvaziou(self) -> None:
        self.com.registar(A)
        self.com.registar(B)
        self.conversa.propor()
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima[0], TEXTOS["qual_tambem"])
        self.assertEqual(self.lista[:2], (f"desistir:{B}", f"desistir:{A}"))

    def test_cancelar_e_outro_pedido_no_mesmo_lote_diz_como_se_cancela(self) -> None:
        self.com.registar(A)
        pedido = {"pedidos": (A,), "por_cancelar": ({"numero": A, "quem": "cliente"},), "carrinho": True,
                  "por_confirmar": False, "por_achar": None, "guardado": False}
        from kamba_agr.verticais.vendedor.cancelamento import avisos_do_cancelar

        avisos = avisos_do_cancelar({}, {"cancelamento_pedido": pedido})
        self.assertEqual(set(avisos), {CARRINHO_LARGADO, PEDIDO_POR_CANCELAR})
        self.assertNotIn("não o consigo cancelar", FRASE_DO_AVISO[PEDIDO_POR_CANCELAR])


class TestSemAFlagDoCom(Cancelar):
    def test_ficam_os_textos_de_antes(self) -> None:
        self.com.registar(A, quem=None)
        self.conversa.turno("cancelar")
        self.assertEqual(self.ultima, (TEXTOS_DO_CANCELAMENTO["continua"].format(pedido=A), COLEGA))


class TestAsPecas(unittest.TestCase):
    def test_as_perguntas_acabam_como_o_sim_escrito_as_le(self) -> None:
        for chave in ("confirmar", "confirmar_por_aceitar", "confirmar_paga", "cancelar_por_confirmar"):
            texto = TEXTOS[chave].format(pedido=A, valor=", no valor de 12 500 Kz,")
            self.assertEqual(cancelar_encomenda.pedido_da_pergunta(texto), A)
        outros = set(TEXTOS) - {"confirmar", "confirmar_por_aceitar", "confirmar_paga", "cancelar_por_confirmar"}
        for chave in outros:
            self.assertIsNone(cancelar_encomenda.pedido_da_pergunta(TEXTOS[chave].format(pedido=A)))

    def test_ha_um_texto_por_resposta_do_com_e_todos_cabem(self) -> None:
        self.assertLessEqual({*DESFECHOS, *(f"recusa_{r}" for r in RECUSAS)}, set(TEXTOS))
        for texto in TEXTOS.values():
            self.assertLess(len(texto) + 60, MAXIMO_DO_TEXTO_COM_BOTOES)

    def test_a_porta_so_acredita_no_vocabulario(self) -> None:
        class Cliente:
            def __init__(self, valor: Any) -> None:
                self.valor = valor

            def chamar(self, *_args: Any) -> Any:
                return self.valor

        pedido = {"tenant_id": "t", "contact_id": "c", "order_id": "o", "turn_id": "u"}
        for mau in ({}, {"feito": True}, {"feito": True, "desfecho": "entregue"}, {"feito": False, "motivo": "x"},
                    {"feito": "true", "desfecho": "cancelada"}):
            with self.subTest(mau), self.assertRaises(CancelamentoPorConfirmar):
                CancelamentosPeloCom(Cliente(mau)).cancelar(**pedido)

    def test_a_forma_do_id(self) -> None:
        for bom in (f"desistir:{A}", SIM, NAO):
            self.assertEqual(opcao_seleccionada(bom), ("desistir:", bom.removeprefix("desistir:")))
            self.assertEqual(encaminhadores.r_intent(
                {"intent": "encomenda", "input_kind": "interactive", "botao": bom}), "pay")
        for mau in ("desistir:", "desistir:sim:", f"desistir:talvez:{A}", f"desistir:sim:sim:{A}", SIM + "0"):
            self.assertIsNone(opcao_seleccionada(mau), mau)

    def test_nenhum_destes_ids_chega_ao_modelo(self) -> None:
        linhas = [{"id": f"desistir:{n}", "titulo": f"Pedido {n}"} for n in (A, B)]
        self.assertEqual(escolhas.aberta_de([], linhas).para_o_modelo, ())
        for so_tocado in (SIM, NAO):
            self.assertTrue(escolhas.so_por_toque(so_tocado))

    def test_a_venda_passa_a_falar_desta_encomenda(self) -> None:
        fim = {"vertical": "vendedor", "persona": "cliente", "turn_id": "t", "input_kind": "interactive"}
        for botao in (f"desistir:{A}", SIM, NAO):
            passo = passo_do_turno({**fim, "botao": botao}, 0.0)
            self.assertEqual((passo.estado, passo.encomenda), (CANCELAMENTO, A))


if __name__ == "__main__":
    unittest.main()
