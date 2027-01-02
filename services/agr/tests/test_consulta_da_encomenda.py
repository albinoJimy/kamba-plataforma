"""KAM-409: consultar as encomendas por concluir pela conversa, e retomar o pagamento.

Pelo grafo, com a porta das encomendas e a ToolLayer em duplo: o que o cliente ve no ecra e o que
o toque faz. O filtro na base esta em `db/tests_encomendas/test_leitura.py`, e a porta contra a
forma do COM no `TestAPorta`.
"""

from __future__ import annotations

import asyncio
import time
import unittest
from dataclasses import replace
from typing import Any
from unittest.mock import patch

from kamba_agr import encomendas_abertas as porta, escolhas
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.encomendas_abertas import EncomendaAberta, EncomendasAbertas, EncomendasPorLer
from kamba_agr.estado import ENTRADA_SEM_TEXTO
from kamba_agr.eventos import encomenda as enc
from kamba_agr.saida import MAXIMO_DO_TITULO, titulo_do_botao
from kamba_agr.tls.erros import NOT_FOUND, TOOL_NOT_ALLOWED, UPSTREAM_DOWN, Fact, ToolResult, falha
from kamba_agr.tls.pagamento_manual import DECLARADO, FORA_DO_PRAZO, QUAL_PEDIDO
from kamba_agr.validador import render
from kamba_agr.validador.veredicto import validar
from kamba_agr.verticais.vendedor import arestas, encomendas as modulo, escolha, pos_venda, textos
from kamba_agr.verticais.vendedor import leitura as leitura_do_texto
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.grafo import build_graph
from langgraph.checkpoint.memory import InMemorySaver
from test_referencia_ao_cliente import leitura, leitura_manual
from test_vendedor import PERSONA, Relogio, Saida, estado_de

TENANT = "11111111-1111-4111-8111-111111111111"
CONTACTO = "33333333-3333-4333-8333-333333333333"
T = textos.TEXTOS_DA_CONSULTA
F = textos.FRASE_DO_AVISO


def aberta(numero: str, estado: str = "aguarda_pagamento", total: int | None = 2_450_000) -> EncomendaAberta:
    return EncomendaAberta(f"id-{numero}", numero, estado, total)


A, B, C = aberta("K7Q2M9XA"), aberta("12345KZS", total=1_000_050), aberta("3HJKMNPQ", "paga")
VENCIDA = replace(aberta("B2B4B6B8"), cobranca_vencida=True)


class Encomendas:
    """A porta das encomendas por concluir. `None` e o COM em baixo."""

    def __init__(self, *lidas: EncomendaAberta) -> None:
        self.lidas: tuple[EncomendaAberta, ...] | None = lidas
        self.pedidos: list[dict[str, str]] = []

    def ler(self, **pedido: str) -> tuple[EncomendaAberta, ...]:
        self.pedidos.append(pedido)
        if self.lidas is None:
            raise EncomendasPorLer("com_indisponivel")
        return self.lidas


class Cobrancas:
    """A leitura da cobranca de uma encomenda."""

    def __init__(self, lida: Any) -> None:
        self.lida = lida
        self.pedidos: list[dict[str, str]] = []

    def ler(self, **pedido: str) -> Any:
        self.pedidos.append(pedido)
        if isinstance(self.lida, Exception):
            raise self.lida
        return self.lida


class Tools:
    """As duas tools do `order_status`. `estados` sao as encomendas do contacto, fechadas ou nao."""

    def __init__(self, declarar: Any = None, **estados: str) -> None:
        self.declarar = declarar
        self.estados = estados
        self.chamadas: list[tuple[str, dict[str, Any]]] = []

    async def invoke(self, _ctx: Any, nome: str, argumentos: dict[str, Any], **_: Any) -> ToolResult:
        self.chamadas.append((nome, dict(argumentos)))
        if nome == "declarar_pagamento":
            if self.declarar is None:
                return falha(TOOL_NOT_ALLOWED)
            desfecho = self.declarar(argumentos) if callable(self.declarar) else self.declarar
            return ToolResult(ok=True, data=desfecho if isinstance(desfecho, dict) else {"desfecho": desfecho})
        estado = self.estados.get(argumentos["order_id"])
        if estado == "em_baixo":
            return falha(UPSTREAM_DOWN)
        return ToolResult(ok=True, data={"estado": estado}) if estado else falha(NOT_FOUND)

    def de(self, nome: str) -> list[dict[str, Any]]:
        return [a for n, a in self.chamadas if n == nome]


class Conversa:
    def __init__(
        self,
        *lidas: EncomendaAberta,
        tools: Tools | None = None,
        cobranca: Any = None,
        **extra: Any,
    ) -> None:
        self.saida, self.tools = Saida(), tools or Tools()
        self.encomendas, self.cobrancas = Encomendas(*lidas), Cobrancas(cobranca)
        self.relogio = Relogio()
        self.deps = Dependencias(
            **{
                "tools": self.tools,
                "saida": self.saida,
                "persona": PERSONA,
                "relogio": self.relogio,
                "checkpointer": InMemorySaver(),
                "encomendas_abertas": self.encomendas,
                "encomenda_a_pagar": self.cobrancas,
                "consulta_da_encomenda": True,
                "paguei_escolhe_o_pedido": True,
                "opcoes_abertas": self._no_ecra,
                **extra,
            }
        )
        self.grafo = build_graph(self.deps)
        self.turnos = 0

    def _no_ecra(self, _estado: Any) -> Any:
        (_, _, botoes), lista = self.saida.enviadas[-1], self.saida.listas[-1]
        pares = [b if isinstance(b, dict) else {"id": b, "titulo": titulo_do_botao(b)} for b in botoes]
        return escolhas.aberta_de(pares, lista)

    def diz(self, texto: str, tipo: str = "text", **mais: Any) -> dict[str, Any]:
        self.turnos += 1
        if self.turnos == 1:
            entrada = estado_de(texto, tipo=tipo, tenant_id=TENANT, contact_id=CONTACTO)
        else:
            entrada = {"input_kind": tipo, "botao": None}
            if texto:
                entrada["messages"] = [{"role": "user", "content": texto}]
        entrada["turn_id"] = f"wamid.{self.turnos}"
        config = {"configurable": {"thread_id": "conversa"}}
        return asyncio.run(self.grafo.ainvoke({**entrada, **mais}, config))

    def toca(self, botao: str) -> dict[str, Any]:
        """Como em producao: o toque traz o id e nenhum texto."""
        return self.diz("", "interactive", botao=botao)

    def estado(self) -> dict[str, Any]:
        return dict(asyncio.run(self.grafo.aget_state({"configurable": {"thread_id": "conversa"}})).values)

    @property
    def ecra(self) -> str:
        return self.saida.textos[-1]

    @property
    def botoes(self) -> tuple[Any, ...]:
        return self.saida.enviadas[-1][2]

    @property
    def lista(self) -> tuple[dict[str, str], ...]:
        return self.saida.listas[-1]


class TestOEstagioDepoisDePaga(unittest.TestCase):
    """KAM-508: a encomenda paga-se e entrega-se fora da conversa, e o `stage` nao pode ficar atras."""

    def depois_da_imagem(self, *lidas: EncomendaAberta, em_baixo: bool = False, **mais: Any) -> Conversa:
        c = Conversa(*lidas)
        if em_baixo:
            c.encomendas.lidas = None
        c.diz("", input_kind=ENTRADA_SEM_TEXTO, stage="awaiting_payment", asset_id="a-1", **mais)
        return c

    def test_paga_ou_entregue_a_imagem_ja_nao_fala_de_pagamento(self) -> None:
        a_caminho = replace(A, entrega="em_transito")
        for lidas in ((), (C,), (a_caminho,)):
            with self.subTest(lidas=lidas):
                c = self.depois_da_imagem(*lidas)
                self.assertIn(textos.MSG_IMAGEM_RECEBIDA, c.ecra)
                self.assertEqual(c.estado()["stage"], "done")

    def test_por_pagar_vencida_ou_sem_se_saber_continua(self) -> None:
        criada, por_confirmar = replace(A, estado="criada"), replace(A, estado="pendente_confirmacao")
        for lidas, em_baixo in (
            ((A,), False), ((C, A), False), ((VENCIDA,), False), ((criada,), False), ((por_confirmar,), False), ((), True)
        ):
            with self.subTest(lidas=lidas, em_baixo=em_baixo):
                c = self.depois_da_imagem(*lidas, em_baixo=em_baixo)
                self.assertIn(textos.MSG_IMAGEM_POR_PAGAR, c.ecra)
                self.assertEqual(c.estado()["stage"], "awaiting_payment")

    def test_uma_leitura_pendurada_nao_prende_a_resposta(self) -> None:
        c = Conversa(A)
        with patch.object(modulo, "PRAZO_DO_ESTAGIO_S", 0.01), patch.object(
            c.encomendas, "ler", side_effect=lambda **_: time.sleep(0.2) or ()
        ):
            c.diz("", input_kind=ENTRADA_SEM_TEXTO, stage="awaiting_payment", asset_id="a-1")
        self.assertIn(textos.MSG_IMAGEM_POR_PAGAR, c.ecra)

    def test_sem_nada_por_pagar_nao_se_pergunta_ao_com(self) -> None:
        c = Conversa(A)
        c.diz("", input_kind=ENTRADA_SEM_TEXTO, stage="browsing", asset_id="a-1")
        self.assertIn(textos.MSG_IMAGEM_RECEBIDA, c.ecra)
        self.assertEqual(c.encomendas.pedidos, [])

    def test_a_mensagem_sem_texto_e_a_legenda_tambem(self) -> None:
        c = Conversa(C)
        c.diz("", input_kind=ENTRADA_SEM_TEXTO, stage="awaiting_payment")
        self.assertIn(textos.MSG_SO_TEXTO, c.ecra)
        c = Conversa(C)
        c.diz("aqui está", stage="awaiting_payment", asset_id="a-1")
        self.assertIn(textos.MSG_IMAGEM_RECEBIDA, c.ecra)
        self.assertEqual(c.estado()["stage"], "done")


class TestConsulta(unittest.TestCase):
    PERGUNTA = "como está a minha encomenda?"

    def test_sem_encomendas_diz_o(self) -> None:
        c = Conversa()
        c.diz(self.PERGUNTA)
        self.assertIn(T["sem_pedidos"], c.ecra)
        self.assertEqual(
            c.encomendas.pedidos,
            # A segunda e a do KAM-675: a ver se ha uma ja entregue, com o «recebeu?» por responder.
            [{"tenant_id": TENANT, "contact_id": CONTACTO, "turn_id": "wamid.1", **mais} for mais in ({}, {"com_concluidas": True})],
        )

    def test_uma_por_pagar_mostra_se_logo_com_o_botao(self) -> None:
        c = Conversa(A)
        c.diz(self.PERGUNTA)
        linhas = c.ecra.split("\n")[-3:]
        self.assertEqual(
            linhas, ["Pedido K7Q2M9XA", textos.FRASE_DO_ESTADO["aguarda_pagamento"], "Total: 24 500 Kz"]
        )
        self.assertEqual(c.botoes, ("pagar:K7Q2M9XA", "falar_com_humano"))
        self.assertEqual(c.lista, ())

    def test_cada_estado_por_concluir_se_diz_e_so_o_por_pagar_leva_o_botao(self) -> None:
        for estado in textos.ROTULO_DO_ESTADO:
            with self.subTest(estado=estado):
                c = Conversa(aberta("K7Q2M9XA", estado))
                c.diz(self.PERGUNTA)
                frase = textos.FRASE_DO_ESTADO.get(estado, textos.MSG_PEDIDO_REGISTADO)
                self.assertIn(f"Pedido K7Q2M9XA\n{frase}\nTotal: 24 500 Kz", c.ecra)
                self.assertEqual(
                    c.botoes,
                    (("pagar:K7Q2M9XA",) if estado == "aguarda_pagamento" else ()) + ("falar_com_humano",),
                )

    def test_com_o_prazo_terminado_diz_se_logo_e_so_ha_o_colega(self) -> None:
        """KAM-471: sem um «Ver como pagar» que so podia recusar."""
        c = Conversa(VENCIDA)
        c.diz(self.PERGUNTA)
        self.assertEqual(c.ecra.split("\n")[-3:], ["Pedido B2B4B6B8", "Total: 24 500 Kz", T["prazo_passou"]])
        self.assertEqual(c.botoes, ("falar_com_humano",))
        c = Conversa(C, VENCIDA, A)
        c.diz(self.PERGUNTA)
        self.assertEqual([l["id"] for l in c.lista], ["enc:K7Q2M9XA", "enc:B2B4B6B8", "enc:3HJKMNPQ", "falar_com_humano"])
        self.assertEqual(c.lista[1]["descricao"], "Prazo de pagamento terminado · 24 500 Kz")
        # Um pago cujo prazo ja la vai continua a ser um pago.
        c = Conversa(replace(C, cobranca_vencida=True))
        c.diz(self.PERGUNTA)
        self.assertIn(textos.FRASE_DO_ESTADO["paga"], c.ecra)

    def test_sem_total_legivel_nao_se_diz_nenhum(self) -> None:
        c = Conversa(aberta("K7Q2M9XA", total=None))
        c.diz(self.PERGUNTA)
        self.assertNotIn("Total", c.ecra)
        self.assertIn("Pedido K7Q2M9XA", c.ecra)

    def test_varias_saem_em_lista_com_as_por_pagar_primeiro(self) -> None:
        c = Conversa(C, A, B)
        c.diz(self.PERGUNTA)
        self.assertIn(T["escolha_o_pedido"], c.ecra)
        self.assertEqual(
            c.lista,
            (
                {"id": "enc:K7Q2M9XA", "titulo": "Pedido K7Q2M9XA",
                 "descricao": "À espera do pagamento · 24 500 Kz"},
                {"id": "enc:12345KZS", "titulo": "Pedido 12345KZS",
                 "descricao": "À espera do pagamento · 10 000,50 Kz"},
                {"id": "enc:3HJKMNPQ", "titulo": "Pedido 3HJKMNPQ", "descricao": "Pago · 24 500 Kz"},
                {"id": "falar_com_humano", "titulo": "Falar com um colega"},
            ),
        )
        self.assertEqual(c.botoes, ())

    def test_mais_de_cinco_diz_que_ha_outras_e_a_referencia_escrita_serve(self) -> None:
        muitas = [aberta(f"K7Q2M9X{n}", "paga") for n in range(7)]
        c = Conversa(*muitas)
        c.diz(self.PERGUNTA)
        self.assertIn(T["ha_mais_pedidos"], c.ecra)
        self.assertEqual(len(c.lista), 6)  # cinco e o colega
        c.diz("K7Q2M9X6")
        self.assertIn("Pedido K7Q2M9X6\n", c.ecra)

    def test_quanto_falta_pagar_mostra_o_valor_e_nao_o_catalogo(self) -> None:
        """KAM-640, staging, 2027-01-01: «quanto falta pagar?» recebia «Não encontrei esse artigo no catálogo»."""
        for frase in ("quanto falta pagar?", "quanto falta?", "vou pagar logo", "pago amanhã", "quanto devo?", "qual é o valor em falta?"):
            with self.subTest(frase):
                c = Conversa(A, C)
                c.diz(frase)
                self.assertIn("Pedido K7Q2M9XA", c.ecra)
                self.assertIn("24 500 Kz", c.ecra)
                self.assertEqual(c.tools.de("search_catalog"), [])
                self.assertEqual(c.tools.de("declarar_pagamento"), [], "ninguem disse que pagou")

    def test_com_varios_por_pagar_vale_o_que_esta_em_conversa(self) -> None:
        c = Conversa(A, B, C, VENCIDA, jornada=True, tradutor=True, varias_linhas=True, estado_da_conversa=True)
        c.diz("vou pagar logo")
        self.assertEqual([o["id"] for o in c.lista], ["enc:K7Q2M9XA", "enc:12345KZS", "falar_com_humano"])
        c.toca("enc:12345KZS")
        c.diz("quanto falta pagar?")
        self.assertIn("Pedido 12345KZS", c.ecra)
        self.assertEqual(c.lista, ())

    def test_so_com_o_prazo_passado_diz_se_o_que_ha(self) -> None:
        c = Conversa(VENCIDA, C)
        c.diz("quanto falta pagar?")
        self.assertEqual(len(c.lista), 3)

    def test_falta_de_outra_coisa_nao_fala_de_pedidos(self) -> None:
        for frase in ("quanto falta para chegar?", "vou pagar com multicaixa", "vou pagar amanhã o carregador", "quanto tenho de pagar pela camisa?",
                      "quanto tenho de pagar por 2 camisas?", "quanto devo pagar pela entrega?"):
            self.assertFalse(leitura_do_texto.fala_do_que_falta_pagar(frase), frase)
        self.assertFalse(leitura_do_texto.fala_do_que_falta_pagar("já paguei, quanto falta pagar?"))

    def test_o_toque_numa_linha_mostra_essa(self) -> None:
        c = Conversa(A, B)
        c.diz(self.PERGUNTA)
        c.toca("enc:12345KZS")
        # O numero parece dinheiro («12345KZS»), e sai na mesma: e um *fact*.
        self.assertIn("Pedido 12345KZS\n", c.ecra)
        self.assertIn("Total: 10 000,50 Kz", c.ecra)
        self.assertEqual(c.botoes[0], "pagar:12345KZS")

    def test_escrever_a_posicao_vale_pelo_toque(self) -> None:
        c = Conversa(A, B, tradutor=True, jornada=True)
        c.diz(self.PERGUNTA)
        c.diz("o segundo")
        self.assertIn("Pedido 12345KZS\n", c.ecra)

    def test_as_perguntas_de_todos_os_dias_chegam_a_consulta(self) -> None:
        for frase in (
            "quero saber dos meus pedidos", "as minhas encomendas", "meus pedidos",
            "consultar encomenda", "estado do pedido", "tenho pedidos pendentes?",
            "a minha encomenda da PS5 já saiu?", "e a minha encomenda do Galaxy S24?",
        ):
            with self.subTest(frase):
                c = Conversa(A)
                c.diz(frase)
                self.assertIn("Pedido K7Q2M9XA\n", c.ecra)
        for frase in ("fazem encomendas?", "quero encomendar uma camisa", "aceitam pedidos ao domingo?"):
            with self.subTest(frase):
                self.assertNotEqual(leitura_do_texto.intencao_por_regras(frase), "encomenda")

    def test_uma_referencia_so_de_letras_responde_a_lista(self) -> None:
        for frase in ("HJKMNPQR", "hjkmnpqr", "o HJKMNPQR"):
            with self.subTest(frase):
                c = Conversa(A, aberta("HJKMNPQR"), tradutor=True, jornada=True)
                c.diz(self.PERGUNTA)
                c.diz(frase)
                self.assertIn("Pedido HJKMNPQR\n", c.ecra)

    def test_depois_de_nao_haver_pedidos_uma_palavra_e_uma_pesquisa(self) -> None:
        estado = {"messages": [{"role": "assistant", "content": T["sem_pedidos"]}]}
        self.assertFalse(pos_venda.da_o_numero_do_pedido(estado, "mercedes", None))
        self.assertTrue(pos_venda.da_o_numero_do_pedido(estado, "HJKMNPQR", None))

    def test_a_opcao_do_menu_nao_le_uma_frase_de_outro_turno(self) -> None:
        c = Conversa(A, tools=Tools(DECLARADO))
        c.diz("ja paguei")
        self.assertEqual(len(c.tools.de("declarar_pagamento")), 1)
        c.toca("menu:pedido")
        self.assertEqual(len(c.tools.de("declarar_pagamento")), 1)
        self.assertIn("Pedido K7Q2M9XA", c.ecra)

    def test_a_referencia_de_uma_ja_fechada_continua_a_responder(self) -> None:
        c = Conversa(A, tools=Tools(**{"B2B4B6B8": "entregue"}))
        c.diz("e o pedido B2B4B6B8?")
        self.assertIn(textos.FRASE_DO_ESTADO["entregue"], c.ecra)

    def test_quem_ja_pagou_um_cancelado_sabe_com_quem_falar(self) -> None:
        """KAM-554: com a janela fechada o aviso nao sai, e a loja pode ainda nao ter visto a transferencia."""
        for frase in ("já paguei o pedido B2B4B6B8", "e o pedido B2B4B6B8?"):
            with self.subTest(frase):
                c = Conversa(tools=Tools(**{"B2B4B6B8": "cancelada"}))
                c.diz(frase)
                self.assertIn("foi cancelado. Se já o pagou, fale com um colega da loja.", c.ecra)

    def test_o_com_em_baixo_pergunta_a_referencia_como_antes(self) -> None:
        c = Conversa()
        c.encomendas.lidas = None
        c.diz(self.PERGUNTA)
        self.assertIn(F[arestas.REFERENCIA_EM_FALTA], c.ecra)

    def test_um_com_anterior_ao_filtro_nao_mostra_as_concluidas(self) -> None:
        c = Conversa(aberta("B2B4B6B8", "entregue"), A)
        c.diz(self.PERGUNTA)
        self.assertIn("Pedido K7Q2M9XA", c.ecra)
        self.assertEqual(c.lista, ())

    def test_com_a_flag_desligada_nada_muda(self) -> None:
        c = Conversa(A, consulta_da_encomenda=False)
        c.diz(self.PERGUNTA)
        self.assertIn(F[arestas.REFERENCIA_EM_FALTA], c.ecra)
        self.assertEqual(c.encomendas.pedidos, [])

    def test_com_o_modelo_em_baixo_a_consulta_e_os_toques_servem(self) -> None:
        degradacao = DetectorDeDegradacao(relogio=lambda: 0.0)
        for _ in range(50):
            degradacao.registar_falha(TENANT, _TempoEsgotado())
        c = Conversa(A, B, cobranca=leitura_do_contacto(), degradacao=degradacao)
        c.diz(self.PERGUNTA, degradado={"motivo": "breaker"})
        self.assertEqual(len(c.lista), 3)
        c.toca("pagar:K7Q2M9XA")
        self.assertIn("999 000 123", c.ecra)


def _TempoEsgotado() -> Exception:  # noqa: N802 — o nome do erro que faz
    from kamba_agr.llm.erros import TempoEsgotado

    return TempoEsgotado("t")


class TestIsolamento(unittest.TestCase):
    """O id volta do canal: um numero de outra pessoa nao se ve, nao se paga e nao se declara."""

    def test_um_toque_no_pedido_de_outro_contacto_e_recusado(self) -> None:
        for prefixo in ("enc:", "pago:", "pagar:"):
            with self.subTest(prefixo=prefixo):
                c = Conversa(A, tools=Tools(DECLARADO), cobranca=leitura_do_contacto())
                c.toca(f"{prefixo}3HJKMNPQ")
                self.assertIn(F[arestas.PEDIDO_NAO_ENCONTRADO], c.ecra)
                self.assertNotIn("3HJKMNPQ", c.ecra)
                self.assertEqual(c.tools.de("declarar_pagamento"), [])
                self.assertEqual(c.cobrancas.pedidos, [])

    def test_a_cobranca_de_outro_contacto_nao_sai(self) -> None:
        c = Conversa(A, cobranca=leitura())  # o contacto da leitura e outro
        c.toca("pagar:K7Q2M9XA")
        self.assertIn(F[arestas.PEDIDO_NAO_ENCONTRADO], c.ecra)
        self.assertNotIn("999", c.ecra)

    def test_um_id_sem_a_forma_do_numero_nao_e_nosso(self) -> None:
        for id_ in ("enc:", "pagar:K7Q2", "pago:K7Q2M9XA;1", "enc:k7q2m9xa"):
            with self.subTest(id=id_):
                c = Conversa(A)
                c.toca(id_)
                self.assertEqual(c.encomendas.pedidos, [])


def leitura_do_contacto(**mudancas: Any) -> enc.LeituraDaEncomenda:
    return replace(leitura(**mudancas), contact_id=CONTACTO)


class TestRetomarOPagamento(unittest.TestCase):
    def _toca(self, cobranca: Any, *lidas: EncomendaAberta, **extra: Any) -> Conversa:
        c = Conversa(*(lidas or (A,)), cobranca=cobranca, **extra)
        c.toca("pagar:K7Q2M9XA")
        return c

    def test_a_referencia_sai_outra_vez(self) -> None:
        c = self._toca(leitura_do_contacto())
        for pedaco in ("Entidade: 09999", "Referência: 999 000 123", "24 500 Kz", "03/12/2026"):
            self.assertIn(pedaco, c.ecra)
        self.assertEqual(
            c.cobrancas.pedidos,
            [{"tenant_id": TENANT, "order_id": "id-K7Q2M9XA", "event_id": "wamid.1"}],
        )

    def test_as_instrucoes_da_conta_manual_saem_com_a_flag_desligada(self) -> None:
        # O botao fica no ecra depois de a flag se desligar.
        manual = replace(leitura_manual(), contact_id=CONTACTO)
        c = self._toca(manual, consulta_da_encomenda=False)
        self.assertIn(manual.cobranca.instrucoes, c.ecra)
        self.assertEqual(c.botoes, ())

    def test_com_a_flag_do_comprovativo_levam_o_ja_paguei_da_cobranca(self) -> None:
        """KAM-402. A do facilitador confirma-se sozinha, e nao o leva."""
        manual = replace(leitura_manual(), contact_id=CONTACTO)
        c = self._toca(manual, comprovativo_de_transferencia=True)
        self.assertEqual(c.botoes, (f"paguei:{manual.cobranca.charge_id}",))
        self.assertEqual(self._toca(leitura_do_contacto(), comprovativo_de_transferencia=True).botoes, ())

    def test_o_que_nao_se_paga_diz_o_e_oferece_o_colega(self) -> None:
        casos = {
            "prazo": (leitura_do_contacto(valida_ate="2026-12-02T09:59:59.000Z"), T["prazo_passou"]),
            "sem cobranca": (leitura_do_contacto(com_cobranca=False), T["pagamento_indisponivel"]),
            "com em baixo": (enc.EncomendaPorLer("com_indisponivel"), T["pagamento_indisponivel"]),
            "sem entidade": (leitura_do_contacto(entidade=None), T["pagamento_indisponivel"]),
            "pagou entretanto": (leitura_do_contacto(estado="paga"), textos.FRASE_DO_ESTADO["paga"]),
        }
        for nome, (cobranca, frase) in casos.items():
            with self.subTest(nome):
                c = self._toca(cobranca)
                self.assertIn(frase, c.ecra)
                self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_um_botao_antigo_diz_o_estado_de_agora(self) -> None:
        c = self._toca(leitura_do_contacto(), aberta("K7Q2M9XA", "paga"))
        self.assertIn(textos.FRASE_DO_ESTADO["paga"], c.ecra)
        c = self._toca(leitura_do_contacto(), B, tools=Tools(K7Q2M9XA="expirada"))
        self.assertIn(textos.FRASE_DO_ESTADO["expirada"], c.ecra)
        self.assertEqual(c.cobrancas.pedidos, [])

    def test_sem_as_portas_ligadas_nao_fica_calado(self) -> None:
        for sem in ({"encomendas_abertas": None}, {"encomenda_a_pagar": None}):
            with self.subTest(sem):
                c = self._toca(leitura_do_contacto(), **sem)
                self.assertIn(T["pagamento_indisponivel"], c.ecra)
        c = self._toca(None, B, tools=Tools(K7Q2M9XA="em_baixo"))
        self.assertIn(T["pagamento_indisponivel"], c.ecra)


class TestOPagueiComVariosPedidos(unittest.TestCase):
    @staticmethod
    def _declarar(argumentos: dict[str, Any]) -> str:
        return DECLARADO if argumentos.get("pedido") in ("K7Q2M9XA", "12345KZS") else QUAL_PEDIDO

    def _pagou(self, *lidas: EncomendaAberta, **extra: Any) -> Conversa:
        c = Conversa(*(lidas or (C, A, B)), tools=Tools(self._declarar), **extra)
        self.final = c.diz("ja paguei")
        return c

    def test_escolhe_se_na_lista_so_com_os_por_pagar(self) -> None:
        c = self._pagou()
        self.assertIn(T["qual_pagou"], c.ecra)
        self.assertEqual(
            [l["id"] for l in c.lista], ["pago:K7Q2M9XA", "pago:12345KZS", "falar_com_humano"]
        )
        final = c.toca("pago:12345KZS")
        self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "12345KZS"})
        self.assertEqual(final["avisos"], (arestas.PAGAMENTO_DECLARADO,))
        self.assertIsNone(final["pedido_por_escolher"])

    def test_a_referencia_escrita_continua_a_servir(self) -> None:
        c = self._pagou()
        c.diz("K7Q2M9XA")
        self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "K7Q2M9XA"})
        self.assertIn(F[arestas.PAGAMENTO_DECLARADO], c.ecra)

    def test_o_que_nao_se_declara_mostra_o_pedido_com_o_pagamento(self) -> None:
        # Uma cobranca por referencia Multicaixa nao se declara: confirma-a o PAY.
        c = self._pagou(tools_permitidas=("get_order_status",))
        c.toca("pago:K7Q2M9XA")
        self.assertIn("Pedido K7Q2M9XA\n", c.ecra)
        # A quem diz que pagou nao se oferece pagar outra vez.
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_um_algarismo_da_referencia_nao_escolhe_o_pedido(self) -> None:
        c = self._pagou(A, B, tradutor=True, jornada=True)
        antes = len(c.tools.chamadas)
        for fora in ("7", "9", "o 7"):
            with self.subTest(fora):
                c.diz(fora)
                self.assertEqual(len(c.tools.chamadas), antes)
        c = self._pagou(A, B, tradutor=True, jornada=True)
        c.diz("2")  # o «2» tambem esta dentro de K7Q2M9XA
        self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "12345KZS"})

    def test_paguei_o_segundo_declara_esse(self) -> None:
        c = self._pagou(A, B, tradutor=True, jornada=True)
        c.diz("paguei o segundo")
        self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "12345KZS"})
        # Respondida a pergunta, a lista antiga ja nao declara outro.
        aberta = escolhas.Aberta((escolhas.Opcao("pago:K7Q2M9XA", "Pedido K7Q2M9XA"),), True)
        self.assertEqual(escolha.opcoes_que_o_texto_escolhe(c.deps, {}, "o primeiro", aberta), ())

    def test_paguei_os_dois_diz_que_e_um_de_cada_vez(self) -> None:
        c = self._pagou(A, B, tradutor=True, jornada=True)
        c.diz("paguei os dois")
        self.assertIn(T["um_de_cada_vez"], c.ecra)
        self.assertEqual(len(c.lista), 3)
        c.diz("K7Q2M9XA")
        self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "K7Q2M9XA"})

    def test_com_o_com_em_baixo_o_toque_declara_na_mesma(self) -> None:
        c = self._pagou(A, B)
        c.encomendas.lidas = None
        final = c.toca("pago:12345KZS")
        self.assertEqual(final["avisos"], (arestas.PAGAMENTO_DECLARADO,))
        self.assertIsNone(final["pedido_por_escolher"])

    def test_uma_avaria_nao_gasta_a_pergunta(self) -> None:
        c = self._pagou(A, B)
        c.encomendas.lidas = None
        c.tools.declarar, c.tools.estados = QUAL_PEDIDO, {"12345KZS": "em_baixo"}
        self.assertIsNotNone(c.toca("pago:12345KZS")["pedido_por_escolher"])
        c.tools.declarar = self._declarar
        c.diz("12345KZS")
        self.assertIn(F[arestas.PAGAMENTO_DECLARADO], c.ecra)

    def test_paguei_sem_pedidos_abertos_tem_a_saida_do_colega(self) -> None:
        c = Conversa()
        c.diz("ja paguei")
        self.assertIn(T["sem_pedidos"], c.ecra)
        self.assertEqual(c.botoes, ("falar_com_humano",))

    def test_o_pedido_que_ainda_esta_a_nascer_entra_na_lista(self) -> None:
        """KAM-535: o segundo pedido acabou de se fazer, e ainda nao espera pagamento."""
        # O 3HJKMNPQ tambem esta em `criada`, a espera da loja: sem cobranca, nao se pagou.
        c, _tools = self._com_um_a_nascer(replace(C, estado="criada"), A)
        c.diz("ja paguei")
        self.assertIn(T["qual_pagou"], c.ecra)
        self.assertEqual(
            [l["id"] for l in c.lista], ["pago:K7Q2M9XA", "pago:12345KZS", "falar_com_humano"]
        )

    def _com_um_a_nascer(self, *outras: EncomendaAberta) -> tuple[Conversa, Tools]:
        tools = Tools(lambda argumentos: DECLARADO if argumentos.get("pedido") == "K7Q2M9XA" else {
            "desfecho": QUAL_PEDIDO, "a_nascer": ["12345KZS"]})
        return Conversa(*outras, replace(B, estado="criada"), tools=tools), tools

    def test_quem_escolhe_o_que_esta_a_nascer_volta_a_ser_perguntado(self) -> None:
        """KAM-535: sem isto lia «a loja confirma o pagamento», e nada se tinha declarado."""
        escolhe = {
            "o toque": lambda c: c.toca("pago:12345KZS"),
            "o numero": lambda c: c.diz("12345KZS"),
        }
        for como, faz in escolhe.items():
            with self.subTest(como):
                c, tools = self._com_um_a_nascer(A)
                c.diz("ja paguei")
                final = faz(c)
                self.assertEqual(tools.de("declarar_pagamento")[-1], {"pedido": "12345KZS"})
                self.assertIn(T["qual_pagou"], c.ecra)
                self.assertNotIn("confirma o pagamento", c.ecra)
                self.assertEqual(len(c.lista), 3)
                self.assertIsNotNone(final["pedido_por_escolher"])
                tools.declarar = DECLARADO
                self.assertEqual(faz(c)["avisos"], (arestas.PAGAMENTO_DECLARADO,))

    def test_o_que_fechou_por_prazo_vem_na_lista_a_frente_do_por_pagar(self) -> None:
        """KAM-584: o aviso do M9N2B3C4 mandou escrever «já paguei», e declarava-se o K7Q2M9XA."""
        def declarar(argumentos: dict[str, Any]) -> Any:
            if argumentos.get("pedido") == "M9N2B3C4":
                return {"desfecho": FORA_DO_PRAZO, "order_id": "o-fechado", "numero_publico": "M9N2B3C4"}
            if argumentos.get("pedido"):
                return {"desfecho": DECLARADO, "numero_publico": argumentos["pedido"]}
            return {"desfecho": QUAL_PEDIDO,
                    "fora_do_prazo": [{"order_id": "o-fechado", "numero_publico": "M9N2B3C4"}]}

        for escolhe, declarado in (("pago:K7Q2M9XA", True), ("pago:M9N2B3C4", False)):
            with self.subTest(escolhe):
                c = Conversa(A, tools=Tools(declarar, M9N2B3C4="expirada"))
                c.diz("ja paguei")
                self.assertIn(T["qual_pagou"], c.ecra)
                self.assertEqual(
                    [l["id"] for l in c.lista], ["pago:M9N2B3C4", "pago:K7Q2M9XA", "falar_com_humano"]
                )
                final = c.toca(escolhe)
                self.assertIn(f"Pedido {escolhe[5:]}\n", c.ecra)
                self.assertEqual(arestas.PAGAMENTO_DECLARADO in final["avisos"], declarado)

    def test_sem_dois_por_pagar_fica_a_pergunta_escrita(self) -> None:
        c = self._pagou(A, C)
        self.assertIn(F[arestas.PAGAMENTO_QUAL_PEDIDO], c.ecra)
        self.assertIsNotNone(self.final["pedido_por_escolher"])

    def test_com_a_flag_desligada_fica_a_pergunta_escrita(self) -> None:
        c = self._pagou(consulta_da_encomenda=False)
        self.assertIn(F[arestas.PAGAMENTO_QUAL_PEDIDO], c.ecra)

    def test_o_modelo_nunca_escolhe_o_que_se_pagou(self) -> None:
        opcoes = tuple(escolhas.Opcao(f"pago:{n}", f"Pedido {n}") for n in ("K7Q2M9XA", "12345KZS"))
        self.assertEqual(escolhas.Aberta(opcoes, True).para_o_modelo, ())
        self.assertEqual(escolhas.Aberta(opcoes, True).por_escrito, opcoes)


class TestOEcra(unittest.TestCase):
    """O *renderer*, o validador e os tectos da Meta."""

    FACTS = (Fact("o1", "order_number", "12345KZS", "t"), Fact("o1", "total", 100_000, "t"))

    def test_o_numero_so_passa_se_for_o_do_fact(self) -> None:
        texto = render.renderizar([{"type": "encomenda", "fact_id": "o1"}], self.FACTS).texto
        self.assertEqual(texto, "Pedido 12345KZS")
        self.assertTrue(validar(texto, self.FACTS).ok)
        self.assertFalse(validar("Pedido 12346KZS", self.FACTS).ok)
        self.assertFalse(validar(texto, ()).ok)

    def test_um_bloco_sem_fact_ou_com_digitos_no_estado_levanta(self) -> None:
        lista = {"type": "lista", "opcoes": "enc"}
        for bloco in (
            {"type": "encomenda"},
            {"type": "encomenda", "fact_id": "o2"},
            {**lista, "linhas": ()},
            {**lista, "linhas": ({"fact_id": "o2", "estado": "Pago"},)},
            {**lista, "linhas": ({"fact_id": "o1", "estado": "Pago em 2 vezes"},)},
        ):
            with self.subTest(bloco), self.assertRaises(render.BlocoInvalidoError):
                render.renderizar([bloco], self.FACTS)

    def test_os_rotulos_cabem_e_cobrem_os_estados_por_concluir(self) -> None:
        self.assertEqual(
            set(textos.ROTULO_DO_ESTADO),
            {"criada", *textos.FRASE_DO_ESTADO} - {"expirada", "entregue", "reembolsada", "cancelada"},
        )
        maior = max(textos.ROTULO_DO_ESTADO.values(), key=len)
        self.assertLessEqual(len(f"{maior} · 999 999 999 999,99 Kz"), render.MAXIMO_DA_DESCRICAO)
        self.assertLessEqual(len(titulo_do_botao("pagar:K7Q2M9XA")), MAXIMO_DO_TITULO)


class ClienteDoCom:
    def __init__(self, *itens: Any) -> None:
        self.itens = itens
        self.chamadas: list[tuple[str, dict[str, Any]]] = []

    def chamar(self, rota: str, _ctx: Any, corpo: dict[str, Any], _tecto: int) -> dict[str, Any]:
        self.chamadas.append((rota, corpo))
        return {"itens": list(self.itens)}


def linha(**mudancas: Any) -> dict[str, Any]:
    return {
        "orderId": "o1", "numeroPublico": "K7Q2M9XA", "estado": "paga", "contactId": CONTACTO.upper(),
        "totalMinor": "2450000", "currency": "AOA", **mudancas,
    }


class TestAPorta(unittest.TestCase):
    def _ler(self, *itens: Any) -> tuple[EncomendaAberta, ...]:
        self.com = ClienteDoCom(*itens)
        return EncomendasAbertas(self.com).ler(tenant_id=TENANT, contact_id=CONTACTO, turn_id="t")

    def test_le_as_por_concluir_do_contacto(self) -> None:
        self.assertEqual(self._ler(linha()), (EncomendaAberta("o1", "K7Q2M9XA", "paga", 2_450_000),))
        self.assertEqual(
            self.com.chamadas,
            [(porta.ROTA, {"contact_id": CONTACTO, "nao_concluidas": True, "limite": porta.LIMITE})],
        )

    def test_a_cobranca_vencida_so_com_um_verdadeiro_do_com(self) -> None:
        for bruto, lido in ((True, True), (False, False), ("true", False), (None, False)):
            self.assertIs(self._ler(linha(cobrancaVencida=bruto))[0].cobranca_vencida, lido)

    def test_uma_linha_de_outro_contacto_deita_fora_a_leitura(self) -> None:
        for itens in ((linha(), linha(contactId=TENANT)), (linha(numeroPublico=None),), ("x",)):
            with self.subTest(itens), self.assertRaises(EncomendasPorLer):
                self._ler(*itens)

    def test_um_total_que_nao_e_em_kwanzas_ou_em_digitos_nao_se_diz(self) -> None:
        for mudanca in ({"currency": "USD"}, {"totalMinor": 5}, {"totalMinor": "-1"}):
            with self.subTest(mudanca):
                self.assertIsNone(self._ler(linha(**mudanca))[0].total_minor)


if __name__ == "__main__":
    unittest.main()
