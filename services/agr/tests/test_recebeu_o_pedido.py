"""KAM-675: «Recebeu o seu pedido?», o «Sim, recebi» e o «Não recebi».

O aviso pelo consumidor de eventos real, e a resposta pelo grafo, com o COM em duplo. A guarda da base e a
rota correm em `db/tests/test_entrega_schema.py` e `db/tests_entrada/test_entrega.py`; a subida de nivel em
`packages/core-ts/tests_bd/confianca.bd.test.ts`.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from kamba_agr import escolhas, saida
from kamba_agr.eventos import encomenda as enc
from kamba_agr.tls import preparacao as p
from kamba_agr.tls import saida_da_encomenda as e
from kamba_agr.tls.erros import ToolResult
from kamba_agr.verticais.vendedor import textos
from kamba_agr.verticais.vendedor.grafo import build_graph
from kamba_agr.verticais.vendedor.degradado.intencoes import intencao_da_opcao, opcao_seleccionada
from test_consulta_da_encomenda import Conversa, Tools, aberta
from test_entrega_da_encomenda import PEDIDO, Porta, lida, mudou
from test_eventos import CONTACTO, TENANT
from test_preparacao_da_encomenda import ComEventos
from test_referencia_ao_cliente import ORDEM
from test_vendedor import Handoff

T = e.TEXTOS_DA_ENTREGA_FEITA
SIM, NAO = OS_IDS = ("recebi:sim:K7Q2M9XA", "recebi:nao:K7Q2M9XA")
TODOS = (*OS_IDS, "falar_com_humano")
#: O contacto com que o `Conversa` abre o turno.
CONTACTO_DO_TURNO = "33333333-3333-4333-8333-333333333333"
ENTREGUE = replace(aberta("K7Q2M9XA", "entregue"), entrega="entregue", por_confirmar=True)
OUTRA_ENTREGUE = replace(aberta("3HJKMNPQ", "entregue"), entrega="entregue", por_confirmar=True)
POR_PAGAR = aberta("12345KZS")


def entregue(encomenda: str = "entregue", **mais: Any) -> enc.LeituraDaEncomenda:
    return lida(encomenda, **{"estado": "entregue", "version": 2, "recebeu": None, **mais})


class TestOAviso(ComEventos):
    def test_entregue_e_levantado_perguntam_se_recebeu(self) -> None:
        for modo, frase in (("entrega", "diz_entregue"), ("levantamento", "diz_levantado")):
            with self.subTest(modo=modo):
                self.setUp()
                self.assertEqual(self.entrega(mudou("entregue", 2), entregue(entregaModo=modo)), "aplicado")
                [aviso] = self.enviadas
                self.assertEqual(aviso.texto, f"{T[frase]}\n{PEDIDO}\n\n{T['recebeu']}")
                self.assertEqual(
                    [(o.id, o.rotulo) for o in aviso.opcoes],
                    [(SIM, "Sim, recebi"), (NAO, "Não recebi"), ("falar_com_humano", saida.titulo_do_botao("falar_com_humano"))],
                )
                botoes, lista = aviso.accao()
                self.assertEqual((len(botoes), len(lista)), (3, 0))
                self.assertTrue(aviso.so_na_janela)

    def test_paga_ao_receber_pergunta_o_mesmo(self) -> None:
        self.entrega(mudou("entregue", 2), entregue("aguarda_pagamento"))
        self.assertTrue(self.enviadas[0].texto.endswith(T["recebeu"]))

    def test_sem_a_pergunta_ligada_ou_ja_respondida_fica_o_aviso_de_antes(self) -> None:
        sem = lida("entregue", estado="entregue", version=2)
        for resposta in (sem, entregue(recebeu=True)):
            self.setUp()
            self.entrega(mudou("entregue", 2), resposta)
            self.assertEqual(self.enviadas[0].texto, f"{T['entregue']}\n{PEDIDO}")
            self.assertEqual([o.id for o in self.enviadas[0].opcoes], ["falar_com_humano"])


#: Como as pessoas o escrevem.
SO_COM_O_VERBO = (
    "nao recebi", "nao nao recebi", "nao ainda nao recebi", "nunca recebi", "nao foi entregue", "nao me entregaram", "ainda nao chegou",
    "nao recebi nenhuma encomenda", "afinal nao recebi", "nao recebi a minha encomenda", "a minha encomenda nao chegou",
    "o pedido ainda nao foi entregue", "a encomenda nunca apareceu", "nao me entregaram a encomenda",
)


class TestALeitura(unittest.TestCase):
    def test_so_se_pergunta_de_uma_entregue_e_enquanto_nao_disse_que_sim(self) -> None:
        for recebeu, pergunta in ((None, True), (False, True), (True, False)):
            self.assertIs(entregue(recebeu=recebeu).saida.por_confirmar, pergunta, recebeu)
        self.assertFalse(lida("em_entrega", recebeu=None).saida.por_confirmar)

    def test_o_toque_so_vale_com_a_nossa_forma(self) -> None:
        self.assertEqual(opcao_seleccionada(SIM), ("recebi:", "sim:K7Q2M9XA"))
        self.assertEqual((intencao_da_opcao(SIM), intencao_da_opcao(NAO)), ("encomenda", "humano"))
        for mau in ("recebi:", "recebi:K7Q2M9XA", "recebi:talvez:K7Q2M9XA", SIM + "x", "recebi:nao:k7q2m9xa"):
            with self.subTest(id=mau):
                self.assertIsNone(opcao_seleccionada(mau))
                self.assertIsNone(intencao_da_opcao(mau))
        self.assertIn(saida.PREFIXO_DO_RECEBEU, escolhas.SO_POR_TOQUE)

    def test_por_escrito_so_a_resposta(self) -> None:
        for frase in ("sim", "ja recebi", "recebi", "sim recebi", "recebi sim obrigado", "ja chegou", "chegou tudo bem",
                      "recebi o pedido", "boa tarde ja recebi a minha encomenda"):
            self.assertEqual(e.respondeu_se_recebeu(OS_IDS, frase), SIM, frase)
        for frase in ("nao", "nao recebi", "ainda nao", "ainda nao recebi", "nao recebi nada", "ola nao recebi o meu pedido",
                      "nao chegou ainda", "nao recebi ate agora", *SO_COM_O_VERBO):
            self.assertEqual(e.respondeu_se_recebeu(OS_IDS, frase), NAO, frase)
        for frase in ("recebi mas veio partido", "sim quero mais um", "quero uma camisa", "nao quero", "boa tarde", "ok",
                      "obrigado", "nao obrigado", "nao recebi o troco", "", "sim nao", "recebi a fatura",
                      "nao recebi o codigo", "nao chegou a referencia", "nunca comprei aqui"):
            self.assertIsNone(e.respondeu_se_recebeu(OS_IDS, frase), frase)
        self.assertIsNone(e.respondeu_se_recebeu(("falar_com_humano",), "sim"))
        # Uma frase comprida nao prende o processo.
        for comprida in ("sim " * 20000 + "x", ("ainda nao " * 8)[:79], ("nao me " * 12)[:79], "nao recebi " + ("a encomenda " * 6)[:60] + "x"):
            self.assertIsNone(e.respondeu_se_recebeu(OS_IDS, comprida))

    def test_sem_a_pergunta_a_vista_so_vale_o_que_diz_o_verbo(self) -> None:
        for frase in SO_COM_O_VERBO:
            self.assertTrue(e.diz_que_nao_recebeu(frase), frase)
        for frase in ("nao", "ainda nao", "recebi", "nao recebi o troco", "nao recebi a referencia", "nao quero", ""):
            self.assertFalse(e.diz_que_nao_recebeu(frase), frase)

    def test_a_porta_grava_no_com_e_nao_inventa_o_desfecho(self) -> None:
        class Cliente:
            pedidos: list[Any] = []
            resposta: dict[str, Any] = {"numeroPublico": "K7Q2M9XA", "feito": True, "recebeu": False}

            def chamar(self, rota: str, ctx: Any, corpo: Any, _tecto: int) -> Any:
                self.pedidos.append((rota, ctx.tenant_id, dict(corpo)))
                return self.resposta

        cliente, pedido = Cliente(), dict(tenant_id=TENANT, contact_id=CONTACTO, order_id=ORDEM, recebeu=False, turn_id="wamid.1")
        porta = enc.EncomendaPeloCom(cliente)
        self.assertIs(porta.responder_se_recebeu(**pedido), True)
        self.assertEqual(
            cliente.pedidos, [(enc.ROTA_DO_RECEBEU, TENANT, {"order_id": ORDEM, "contact_id": CONTACTO, "recebeu": False})])
        cliente.resposta = {"feito": False, "motivo": "ainda_nao_entregue"}
        self.assertIs(porta.responder_se_recebeu(**pedido), False)
        for mau in ({}, {"feito": True}, {"feito": True, "recebeu": True}, {"feito": False, "motivo": "outro"}):
            with self.subTest(corpo=mau), self.assertRaises(enc.EncomendaPorLer):
                cliente.resposta = mau
                porta.responder_se_recebeu(**pedido)


class OCom(Porta):
    """O COM: a leitura, e o que ele responde a gravar. Uma excepcao e ele em baixo."""

    def __init__(self, resposta: Any, gravou: Any = True) -> None:
        super().__init__(resposta)
        self.gravou, self.gravados = gravou, []

    def responder_se_recebeu(self, **pedido: Any) -> bool:
        self.gravados.append(pedido)
        if isinstance(self.gravou, Exception):
            raise self.gravou
        return self.gravou


class DoContacto(Tools):
    """A consulta do pedido com o `order_id`, como o COM a da. So ve os deste contacto."""

    async def invoke(self, ctx: Any, nome: str, argumentos: dict[str, Any], **mais: Any) -> ToolResult:
        r = await super().invoke(ctx, nome, argumentos, **mais)
        return replace(r, data={**r.data, "order_id": f"id-{argumentos['order_id']}"}) if r.ok and nome == "get_order_status" else r


def conversa(gravou: Any = True, leitura: Any = None, *, hnd: Any = None, lidas: tuple = (ENTREGUE,), **mais: Any) -> Conversa:
    return Conversa(
        *lidas, tools=DoContacto(K7Q2M9XA="entregue"), encomenda_a_pagar=OCom(leitura or entregue(), gravou),
        hnd=hnd or Handoff(), **mais,
    )


class TestAResposta(unittest.TestCase):
    def gravados(self, c: Conversa) -> list[tuple[Any, ...]]:
        return [(g["order_id"], g["contact_id"], g["recebeu"]) for g in c.deps.encomenda_a_pagar.gravados]

    def test_o_sim_fica_registado_e_agradece_se(self) -> None:
        c = conversa()
        c.toca(SIM)
        self.assertEqual(self.gravados(c), [("id-K7Q2M9XA", CONTACTO_DO_TURNO, True)])
        self.assertTrue(c.ecra.endswith(f"{T['recebi']}\n{PEDIDO}"), c.ecra)
        self.assertEqual((c.botoes, c.deps.hnd.recebido), (("falar_com_humano",), []))

    def test_o_nao_recebi_fica_registado_e_passa_a_uma_pessoa(self) -> None:
        c = conversa()
        c.toca(NAO)
        self.assertEqual(self.gravados(c), [("id-K7Q2M9XA", CONTACTO_DO_TURNO, False)])
        [passagem] = c.deps.hnd.recebido
        self.assertEqual(passagem["motivo"], "reclamacao_grave")
        self.assertTrue(passagem["mensagem"].endswith(T["nao_recebi"]), passagem["mensagem"])
        self.assertTrue(
            passagem["resumo"].startswith("O cliente diz que não recebeu o pedido K7Q2M9XA, que a loja marcou como entregue."),
            passagem["resumo"])

    def test_o_nao_recebi_passa_mesmo_sem_ficar_registado_e_nao_o_promete(self) -> None:
        for gravou in (False, enc.EncomendaPorLer("com_UPSTREAM_DOWN")):
            with self.subTest(gravou=gravou):
                c = conversa(gravou)
                c.toca(NAO)
                [passagem] = c.deps.hnd.recebido
                self.assertEqual(passagem["motivo"], "reclamacao_grave")
                self.assertNotIn("registado", passagem["mensagem"])
                self.assertIn(T["nao_recebi_por_registar"], passagem["mensagem"])
                self.assertTrue(passagem["resumo"].startswith("O cliente diz que não recebeu o pedido K7Q2M9XA."))

    def test_o_sim_que_nao_ficou_registado_nao_diz_que_ficou(self) -> None:
        for gravou, dito in (
            (False, f"{PEDIDO}\n{T['por_entregar']}"),
            (enc.EncomendaPorLer("com_NOT_IMPLEMENTED"), p.TEXTOS_DA_PREPARACAO["por_registar"]),
        ):
            with self.subTest(dito=dito):
                c = conversa(gravou)
                c.toca(SIM)
                self.assertTrue(c.ecra.endswith(dito), c.ecra)
                self.assertNotIn("Ficou registado", c.ecra)

    def test_o_pedido_de_outra_pessoa_nao_se_confirma(self) -> None:
        c = conversa()
        c.toca("recebi:sim:ZZZZZZZ1")
        self.assertEqual(self.gravados(c), [])
        self.assertNotIn("Ficou registado", c.ecra)

    def test_o_nao_recebi_de_um_pedido_que_nao_e_dele_nao_e_queixa_da_loja(self) -> None:
        c = conversa()
        c.toca("recebi:nao:ZZZZZZZ1")
        [passagem] = c.deps.hnd.recebido
        self.assertEqual((passagem["motivo"], self.gravados(c)), ("pedido_humano", []))
        self.assertNotIn("ZZZZZZZ1", passagem["resumo"])
        self.assertNotIn("recebeu", passagem["resumo"] + passagem["mensagem"])

    def test_com_o_modelo_em_baixo_os_dois_toques_servem_se(self) -> None:
        for toque, recebeu in ((SIM, True), (NAO, False)):
            with self.subTest(toque=toque):
                c = conversa()
                c.diz("", "interactive", botao=toque, degradado={"motivo": "disjuntor"})
                self.assertEqual([g["recebeu"] for g in c.deps.encomenda_a_pagar.gravados], [recebeu])
                self.assertEqual([h["motivo"] for h in c.deps.hnd.recebido], [] if recebeu else ["reclamacao_grave"])

    def test_sem_ninguem_para_atender_a_reclamacao_fica_registada(self) -> None:
        c = conversa(hnd=Handoff(disponivel=False))
        c.toca(NAO)
        self.assertEqual([g[2] for g in self.gravados(c)], [False])
        self.assertTrue(c.ecra.endswith(T["nao_recebi_sem_colega"]), c.ecra)
        # O botao volta a tentar, e da segunda vez chega a uma pessoa com o mesmo motivo.
        self.assertEqual(c.botoes, (NAO,))
        c.deps.hnd.disponivel = True
        c.toca(NAO)
        self.assertEqual([h["motivo"] for h in c.deps.hnd.recebido], ["reclamacao_grave"])

    def test_sem_atendimento_ligado_o_nao_recebi_grava_se_na_mesma(self) -> None:
        c = conversa()
        c.deps = replace(c.deps, hnd=None)
        c.grafo = build_graph(c.deps)
        c.toca(NAO)
        self.assertEqual([g[2] for g in self.gravados(c)], [False])
        self.assertTrue(c.ecra.endswith(T["nao_recebi_sem_colega"]), c.ecra)

    def test_sem_registo_nem_colega_nao_se_diz_que_ficou_registado(self) -> None:
        c = conversa(enc.EncomendaPorLer("com_UPSTREAM_DOWN"), hnd=Handoff(disponivel=False))
        c.toca(NAO)
        self.assertTrue(c.ecra.endswith(textos.MSG_DEGRADADO), c.ecra)


class TestAConsulta(unittest.TestCase):
    def test_quem_escreve_no_dia_seguinte_ve_a_pergunta_outra_vez(self) -> None:
        """Os avisos fora das 24 horas nao saem, e um pedido entregue nao esta entre os por concluir."""
        for frase in ("não recebi a minha encomenda", "como está a minha encomenda?", "qual é o estado do pedido K7Q2M9XA?"):
            with self.subTest(frase=frase):
                c = conversa(tradutor=True)
                c.encomendas.ler = lambda com_concluidas=False, **_: (ENTREGUE,) if com_concluidas else ()
                c.diz(frase)
                self.assertTrue(c.ecra.endswith(T["recebeu"]), c.ecra)
                self.assertEqual(tuple(c.botoes), TODOS)
                c.diz("não recebi")
                self.assertEqual([h["motivo"] for h in c.deps.hnd.recebido], ["reclamacao_grave"])

    def test_sem_a_pergunta_a_consulta_e_a_de_antes(self) -> None:
        # O COM so diz `por_confirmar` com a pergunta ligada e enquanto o cliente nao disser que sim.
        for frase in ("como está a minha encomenda?", "não recebi"):
            c = conversa()
            c.encomendas.ler = lambda com_concluidas=False, **_: (replace(ENTREGUE, por_confirmar=False),) if com_concluidas else ()
            c.diz(frase)
            self.assertNotIn(T["recebeu"], c.ecra)
            if frase != "não recebi":
                self.assertIn(textos.TEXTOS_DA_CONSULTA["sem_pedidos"], c.ecra)

    def com(self, fechadas: tuple, abertas: tuple = (), **mais: Any) -> Conversa:
        c = conversa(tradutor=True, **mais)
        c.encomendas.ler = lambda com_concluidas=False, **_: (*abertas, *fechadas) if com_concluidas else abertas
        return c

    def test_quem_nao_recebeu_um_e_tem_outro_por_concluir_escolhe_de_qual_fala(self) -> None:
        for frase in ("não recebi a minha encomenda", "não, ainda não recebi"):
            with self.subTest(frase=frase):
                c = self.com((ENTREGUE,), (POR_PAGAR,))
                c.diz(frase)
                self.assertIn(textos.ROTULO_POR_CONFIRMAR, str(c.lista))
                self.assertIn("12345KZS", str(c.lista))
                c.toca(next(linha["id"] for linha in c.lista if "K7Q2M9XA" in linha["id"]))
                self.assertTrue(c.ecra.endswith(T["recebeu"]), c.ecra)
                c.diz("não me entregaram")
                self.assertEqual([h["motivo"] for h in c.deps.hnd.recebido], ["reclamacao_grave"])

    def test_com_dois_entregues_escolhe_se_e_um_ja_confirmado_nao_tapa_o_outro(self) -> None:
        c = self.com((OUTRA_ENTREGUE, ENTREGUE))
        c.diz("nunca recebi")
        self.assertEqual([p for p in ("K7Q2M9XA", "3HJKMNPQ") if p not in str(c.lista)], [])
        c = self.com((replace(OUTRA_ENTREGUE, por_confirmar=False), ENTREGUE))
        c.diz("nunca recebi")
        self.assertEqual(tuple(c.botoes), TODOS)

    def test_entregue_e_por_pagar_diz_as_duas_coisas(self) -> None:
        c = conversa(leitura=entregue("aguarda_pagamento"), lidas=(replace(ENTREGUE, estado="aguarda_pagamento"),), tradutor=True)
        c.diz("como está a minha encomenda?")
        self.assertTrue(c.ecra.endswith(f"{T['falta_confirmar']}\n{T['recebeu']}"), c.ecra)
        c.diz("sim, já recebi")
        self.assertEqual([g["recebeu"] for g in c.deps.encomenda_a_pagar.gravados], [True])

    def test_quem_pede_o_comprovativo_recebe_o_botao_dele(self) -> None:
        c = conversa(comprovativo=True)
        c.encomendas.ler = lambda com_concluidas=False, **_: (ENTREGUE,) if com_concluidas else ()
        c.diz("quero o comprovativo do meu pedido")
        self.assertIn("comprovativo:K7Q2M9XA", c.botoes)
        self.assertNotIn(T["recebeu"], c.ecra)


if __name__ == "__main__":
    unittest.main()
