"""O dono aceita ou recusa um pedido no WhatsApp, e o que o cliente le (KAM-432), sem base.

Quem decide e o COM (`services/com/tests/aprovacao.test.ts`), e o aviso ao dono mede-se contra a base em
`db/tests_agr/test_pagamento_avisos_ao_dono.py`. Aqui mede-se a conversa: que pedido uma resposta decide,
e que nenhuma palavra solta decide por ninguem.

**Canario**: `test_o_botao_aceita_o_pedido_dele`. Sem ele, um no que nunca decide passava em tudo.
"""

from __future__ import annotations

import asyncio
import dataclasses
import unittest
from typing import Any

import test_consulta_da_encomenda as tc
from kamba_agr import aprovacao_da_loja as loja
from kamba_agr.eventos import ao_dono, handlers
from kamba_agr.eventos import envelope as env
from kamba_agr.tls.com import ErroDeBackend
from kamba_agr.tls.camada import ToolLayer
from kamba_agr.tls.especificacoes import Catalogo
from kamba_agr.tls.erros import NOT_FOUND, UPSTREAM_DOWN
from kamba_agr.verticais.dono import build_graph
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.vendedor import nos as nos_mod
from test_carrinho_entre_turnos import ComDoCarrinho, Conversa as Compra
from test_eventos import CONTACTO, CONVERSA, envelope_cru, subscricao_de
from test_tls import _Ligacao
from test_vendedor import PERSONA, Saida, estado_de

A = "11111111-1111-4111-8111-aaaaaaaaaaaa"
B = "22222222-2222-4222-8222-bbbbbbbbbbbb"
NA, NB = "K7PX2QA9", "9M3XTR4W"
ATE = "2026-12-27T22:00:00.000Z"
D, C = loja.TEXTOS_AO_DONO, loja.TEXTOS_AO_CLIENTE


class ComFalso:
    """A API interna do COM: as pendentes, e o que responde a cada decisao."""

    def __init__(self, *pendentes: dict[str, Any], resposta: Any = None, erro: Exception | None = None) -> None:
        self.pendentes, self.resposta, self.erro = list(pendentes), resposta, erro
        self.decisoes: list[dict[str, Any]] = []

    def chamar(self, rota: str, _ctx: Any, corpo: dict[str, Any], _ms: int) -> Any:
        if self.erro is not None:
            raise self.erro
        if rota == loja.ROTA_DAS_PENDENTES:
            return {"itens": self.pendentes}
        self.decisoes.append(corpo)
        return self.resposta


def pendente(order_id: str = A, numero: str = NA, modo: str = "entrega") -> dict[str, Any]:
    return {"orderId": order_id, "numeroPublico": numero, "ate": ATE, "entregaModo": modo}


def decidida(desfecho: str = "aceite", mudou: bool = True) -> dict[str, Any]:
    return {"numeroPublico": NA, "desfecho": desfecho, "mudou": mudou}


class TestODonoResponde(unittest.TestCase):
    def turno(self, com: ComFalso | None, texto: str = "", botao: str | None = None) -> tuple[dict, dict]:
        saida = Saida()
        deps = nos_mod.Dependencias(
            tools=ToolLayer(Catalogo(()), abrir_ligacao=_Ligacao().nova_vaga),
            saida=saida,
            persona=PERSONA,
            tools_permitidas=nos_do_dono.TOOLS_DO_DONO,
            aprovacoes=None if com is None else loja.AprovacoesPeloCom(com),
        )
        estado = estado_de(texto or "toque", persona="dono")
        if botao is not None:
            estado.update(input_kind="interactive", botao=botao)
        estado["messages"] = [{"role": "assistant", "content": "Bom dia."}, {"role": "user", "content": texto}]
        final = asyncio.run(build_graph(deps).ainvoke(estado))
        return final, {"texto": saida.textos[-1], **final["draft"]}

    def test_o_botao_aceita_o_pedido_dele(self) -> None:
        com = ComFalso(pendente(), pendente(B, NB), resposta=decidida())
        final, dito = self.turno(com, botao=f"aprov:sim:{A}")
        self.assertEqual(final["intent"], "aprovar_pedido")
        self.assertEqual(com.decisoes, [{"order_id": A, "contact_id": final["contact_id"], "aceite": True}])
        self.assertEqual(dito["texto"], D["aceite"].format(numero=NA))

    def test_recusar_pergunta_primeiro_porque_e_a_razao_e_que_recusa(self) -> None:
        com = ComFalso(pendente(), resposta=decidida("recusada"))
        _, dito = self.turno(com, botao=f"aprov:nao:{A}")
        self.assertEqual(com.decisoes, [], "abrir a lista nao recusa")
        self.assertEqual(dito["texto"], D["porque"].format(numero=NA))
        self.assertEqual([o["id"] for o in dito["lista"]], [f"aprov:{m}:{A}" for m in loja.MOTIVOS])
        self.turno(com, botao=f"aprov:sem_stock:{A}")
        self.assertEqual((com.decisoes[0]["aceite"], com.decisoes[0]["motivo"]), (False, "sem_stock"))

    def test_no_levantamento_a_razao_da_entrega_nao_se_oferece(self) -> None:
        _, dito = self.turno(ComFalso(pendente(modo="levantamento")), botao=f"aprov:nao:{A}")
        self.assertNotIn(f"aprov:entrega:{A}", [o["id"] for o in dito["lista"]])

    def test_por_escrito_so_com_o_numero(self) -> None:
        for frase in (f"aceitar {NA}", f"Aceito o pedido {NA.lower()}.", f"aprovar {NA}"):
            with self.subTest(frase):
                com = ComFalso(pendente(B, NB), pendente(), resposta=decidida())
                self.turno(com, frase)
                self.assertEqual([d["order_id"] for d in com.decisoes], [A])
        com = ComFalso(pendente(), resposta=decidida())
        _, dito = self.turno(com, f"recusar {NA}")
        self.assertEqual((com.decisoes, dito["texto"]), ([], D["porque"].format(numero=NA)))

    def test_uma_palavra_solta_pergunta_qual_e_nao_decide_nem_com_um_so(self) -> None:
        """A licao do KAM-525: o «sim» podia ser a resposta ao pedido de outro cliente."""
        for frase in ("sim", "Não", "ok", "aceito", "recusar", "aceitar o pedido"):
            for pendentes in ((pendente(),), (pendente(), pendente(B, NB))):
                with self.subTest(frase=frase, quantos=len(pendentes)):
                    com = ComFalso(*pendentes, resposta=decidida())
                    _, dito = self.turno(com, frase)
                    self.assertEqual(com.decisoes, [])
                    self.assertEqual(dito["texto"], D["qual"].format(numero=NA))
                    self.assertEqual(len(dito["botoes"]) + len(dito["lista"]), 2 * len(pendentes))

    def test_o_numero_sem_verbo_e_a_frase_solta_mostram_os_botoes_e_nao_decidem(self) -> None:
        for frase in (f"sim {NA}", NA, f"não, {NA}", f"não aceito o {NA}", f"aceitar {NA} mas sem a camisa", f"aceitar {NA}?"):
            with self.subTest(frase):
                com = ComFalso(pendente(B, NB), pendente(), resposta=decidida())
                _, dito = self.turno(com, frase)
                self.assertEqual((com.decisoes, dito["texto"]), ([], D["qual"].format(numero=NA)))
                self.assertEqual(dito["botoes"], (f"aprov:sim:{A}", f"aprov:nao:{A}"), "so o pedido que ele disse")
        for frase in ("pode aceitar", "aceito os dois", "👍", "sim 👍"):
            with self.subTest(frase):
                com = ComFalso(pendente(), pendente(B, NB), resposta=decidida())
                _, dito = self.turno(com, frase)
                self.assertEqual((com.decisoes, len(dito["lista"])), ([], 4))

    def test_um_emoji_ou_uma_letra_que_se_confunde_nao_estraga_a_resposta(self) -> None:
        self.assertEqual(loja.ler_escrita("Aceitar K7PX2QA9 👍"), loja.Escrita(True, "K7PX2QA9"))
        self.assertEqual(loja.ler_escrita("aceitar ko7x2qal"), loja.Escrita(True, "K07X2QA1"))
        self.assertIsNone(loja.ler_escrita("aceitar K7PX2QA9?"))

    def test_sem_pedidos_a_espera_um_sim_fica_como_estava(self) -> None:
        self.assertEqual(self.turno(ComFalso(), "sim")[0]["intent"], self.turno(None, "sim")[0]["intent"])

    def test_uma_frase_com_mais_coisas_nao_responde_a_um_pedido(self) -> None:
        for frase in (f"aceitar {NA} mas sem a camisa", f"nao aceito {NA}", "aceito encomendas ao sabado"):
            with self.subTest(frase):
                self.assertIsNone(loja.ler_escrita(frase))

    def test_um_numero_que_ja_nao_espera_diz_se(self) -> None:
        com = ComFalso(pendente(), resposta=decidida())
        for texto, botao in ((f"aceitar {NB}", None), ("", f"aprov:nao:{B}")):
            _, dito = self.turno(com, texto, botao)
            self.assertEqual((dito["texto"], com.decisoes), (D["nao_encontrado"], []))

    def test_o_mesmo_botao_outra_vez_e_o_painel_primeiro(self) -> None:
        for desfecho, chave in (
            ("aceite", "ja_aceite"), ("recusada", "ja_recusada"), ("expirada", "expirada"),
            ("cancelada", "cancelada"), ("sem_stock", "sem_stock"),
        ):
            with self.subTest(desfecho):
                _, dito = self.turno(ComFalso(resposta=decidida(desfecho, False)), botao=f"aprov:sim:{A}")
                self.assertEqual(dito["texto"], D[chave].format(numero=NA))

    def test_quem_ja_nao_e_o_dono_nao_decide(self) -> None:
        com = ComFalso(erro=ErroDeBackend(NOT_FOUND, "x"))
        _, dito = self.turno(com, botao=f"aprov:sim:{A}")
        self.assertEqual(dito["texto"], D["nao_encontrado"])

    def test_sem_com_o_dono_ouve_que_o_pedido_continua_a_espera(self) -> None:
        for com in (
            None, ComFalso(erro=ErroDeBackend(UPSTREAM_DOWN, "x")), ComFalso(resposta={}), ComFalso(resposta=decidida("outro")),
        ):
            _, dito = self.turno(com, botao=f"aprov:sim:{A}")
            self.assertEqual(dito["texto"], D["indisponivel"])


class TestOsBotoes(unittest.TestCase):
    def test_um_pedido_leva_botoes_e_varios_uma_lista_que_a_meta_aceita(self) -> None:
        self.assertEqual(loja.opcoes([(A, NA)]), ((f"aprov:sim:{A}", f"aprov:nao:{A}"), ()))
        botoes, lista = loja.opcoes([(A, NA)] * 7)
        self.assertEqual((botoes, len(lista)), ((), 10))
        for titulo in [linha["titulo"] for linha in lista] + list(loja.MOTIVOS.values()):
            self.assertLessEqual(len(titulo), 24)

    def test_so_se_leem_os_nossos(self) -> None:
        for cru in ("", f"aprov:talvez:{A}", "aprov:sim:x", f"x-aprov:sim:{A}", f"aprov:sim:{A}\n"):
            self.assertIsNone(loja.do_botao(cru), cru)


class TestOAvisoAoDono(unittest.TestCase):
    def encomenda(self, **mais: Any) -> ao_dono._Encomenda:
        linhas = ({"sku": "C1", "qty": 2, "nome": "Camisa azul"},)
        ate = ao_dono.datetime.datetime.fromisoformat(ATE)
        return dataclasses.replace(ao_dono._Encomenda(NA, "criada", 2_500_000, linhas, "pendente", ate), **mais)

    def test_pede_a_resposta_com_os_artigos_e_o_prazo_e_sem_o_valor(self) -> None:
        texto = ao_dono._bloco_da_encomenda(self.encomenda(), paga=False, curto=False)
        self.assertEqual(
            texto.split("\n"),
            [D["pedido"].format(numero=NA), "2 x Camisa azul", D["ate"].format(ate="27/12/2026 às 23h00")],
        )
        self.assertNotIn("25", texto.replace("27/12/2026", ""))

    def test_sem_resposta_a_tempo_diz_que_caiu(self) -> None:
        caida = self.encomenda(estado="cancelada", confirmacao="expirada")
        self.assertEqual(
            ao_dono._bloco_da_encomenda(caida, paga=False, curto=False),
            ao_dono.TEXTOS_AO_DONO["encomenda_sem_resposta"].format(numero=NA),
        )

    def test_sem_prazo_de_resposta_e_o_aviso_de_sempre(self) -> None:
        antiga = self.encomenda(ate=None)
        self.assertFalse(antiga.por_aceitar)
        self.assertIn(f"Novo pedido: {NA}", ao_dono._bloco_da_encomenda(antiga, paga=False, curto=False))


class TestOCliente(unittest.TestCase):
    def test_ao_registar_sabe_que_falta_a_loja_e_ate_quando(self) -> None:
        class ComQuePergunta(ComDoCarrinho):
            def transporte(self, url: str, *resto: Any) -> Any:
                resposta = super().transporte(url, *resto)
                if url.endswith("/internal/create-order") and resposta.estado == 200:
                    resposta.corpo["valor"].update(confirmacaoDono="pendente", aprovacaoAte=ATE, numeroPublico=NA)
                return resposta

        compra = Compra(com=ComQuePergunta())
        final = compra.turno(botao=compra.propor())
        self.assertTrue(final["draft"]["ok"])
        texto = compra.saida.enviadas[-1][0]
        self.assertIn(C["registado"], texto)
        self.assertIn(f"Pedido: {NA}", texto)
        self.assertIn(C["ate"].format(ate="27/12/2026 às 23h00"), texto)

    def test_na_consulta_diz_se_a_espera_e_nao_como_pagar(self) -> None:
        a_espera = dataclasses.replace(tc.aberta(NA, "criada"), aprovacao_ate=ATE)
        conversa = tc.Conversa(a_espera)
        conversa.diz("o meu pedido")
        self.assertIn(C["a_espera"], conversa.ecra)
        self.assertIn(C["ate"].format(ate="27/12/2026 às 23h00"), conversa.ecra)
        self.assertNotIn("order:pagar", str(conversa.botoes))

    def test_ja_paguei_antes_de_a_loja_aceitar_ouve_que_nada_ha_a_pagar(self) -> None:
        a_espera = dataclasses.replace(tc.aberta(NA, "criada"), aprovacao_ate=ATE)
        conversa = tc.Conversa(a_espera)
        conversa.diz("já paguei")
        self.assertIn(C["a_espera"], conversa.ecra)

    def test_um_botao_antigo_de_pagar_ouve_que_falta_a_loja(self) -> None:
        a_espera = dataclasses.replace(tc.aberta(NA, "criada"), aprovacao_ate=ATE)
        conversa = tc.Conversa(a_espera)
        conversa.toca(f"pagar:{NA}")
        self.assertIn(C["a_espera"], conversa.ecra)

    def test_a_razao_da_loja_chega_ao_cliente(self) -> None:
        def dito(motivo: str) -> str:
            cru = envelope_cru(tipo="order.cancelled", payload={"order_id": CONTACTO, "motivo": motivo})
            aviso = handlers.accoes_de(
                env.ler_envelope(cru),
                subscricao=subscricao_de("vendedor", "order.cancelled", "cliente"),
                contact_id=CONTACTO,
                conversation_id=CONVERSA,
            ).cliente
            self.assertIsNotNone(aviso, motivo)
            return aviso.texto

        for motivo, texto in loja.TEXTO_DO_MOTIVO.items():
            self.assertEqual(dito(motivo), texto)
        self.assertEqual(dito("ttl"), handlers.TEXTOS[("vendedor", "order.cancelled")])


if __name__ == "__main__":
    unittest.main()
