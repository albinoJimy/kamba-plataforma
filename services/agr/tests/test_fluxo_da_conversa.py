"""KAM-341: os cinco defeitos do fluxo da conversa do Vendedor, medidos em staging.

A demo de 2026-12-11 deu, por esta ordem: um carrinho de ontem em resposta ao
«Continuar» do consentimento (defeito 2), o texto de fora de ambito em resposta
ao «Cancelar» (defeito 5), «quero falar com dono» lido como procura de produto
(defeito 4), e um «Sim» e um «Colega» que voltavam a dar «So posso ajudar…»
porque a pergunta «Prefere falar com um colega?» nao trazia o botao (defeito 1).
O defeito 3 (a frase retida pelo gate) esta no bloco do ticket: aqui mede-se a
resposta ao «Continuar» que fica enquanto ele nao se decide.

Cada ensaio falha na arvore anterior ao ticket (controlo negativo, no bloco).
"""

from __future__ import annotations

import asyncio
import unittest

from apoio import invocacao_crua
from kamba_agr.contexto import ler_invocacao
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.textos import TEXTOS_DO_CANCELAMENTO
from test_vendedor import Handoff, _Conversa

HUMANO = nos_mod.BOTAO_HUMANO


def _toque(conversa: _Conversa, botao: str) -> dict:
    """Um toque como o processo o entrega: `botao` no estado, janela sem mensagem nova."""
    invocacao = ler_invocacao(
        invocacao_crua(type="interactive", tenant_id=conversa.tenant, contact_id=conversa.contacto)
    )
    entrada = {"turn_id": invocacao.turn_id, "input_kind": "interactive", "botao": botao}
    return asyncio.run(conversa.grafo.ainvoke(entrada, conversa.config))


class TestAPerguntaTemSaida(unittest.TestCase):
    """Defeito 1: a frase que oferece um colega leva o botao, e o «sim» a ela e humano."""

    def test_o_fora_de_ambito_leva_o_botao_de_humano(self) -> None:
        conversa = _Conversa()
        final = conversa.turno("bom dia")
        self.assertEqual(final["intent"], "outro")
        texto, _, botoes = conversa.saida.enviadas[-1]
        self.assertIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, (HUMANO,))

    def test_o_nao_entendi_leva_o_botao_de_humano(self) -> None:
        estado = {"avisos": ()}
        resposta = asyncio.run(nos_mod.unknown_reply(None)(estado))
        self.assertEqual(resposta["draft"]["texto"], nos_mod.MSG_NAO_ENTENDI)
        self.assertEqual(resposta["draft"]["botoes"], (HUMANO,))

    def test_so_as_frases_que_oferecem_levam_o_botao(self) -> None:
        for texto in (
            nos_mod.MSG_FORA_DE_AMBITO,
            nos_mod.MSG_NAO_ENTENDI,
            nos_mod.MSG_SAIDA_BLOQUEADA,
            nos_mod.MSG_ABUSO,
        ):
            self.assertEqual(nos_mod.botoes_seguros_da_guarda({}, texto), (HUMANO,), texto)
        for texto in (
            nos_mod.MSG_PAUSADA,
            nos_mod.MSG_CARTAO,
            nos_mod.MSG_DEGRADADO,
            nos_mod.MSG_HUMANO_A_CAMINHO,
            nos_mod.MSG_CANCELADO,
            nos_mod.MSG_DIGA_O_QUE_PROCURA,
        ):
            self.assertEqual(nos_mod.botoes_seguros_da_guarda({}, texto), (), texto)

    def test_o_sim_e_o_colega_a_oferta_pedem_humano(self) -> None:
        for resposta in ("Sim", "Colega", "sim, por favor"):
            with self.subTest(resposta=resposta):
                conversa = _Conversa(hnd=Handoff())
                conversa.turno("bom dia")
                final = conversa.turno(resposta)
                self.assertEqual(final["intent"], "humano")
                self.assertEqual(len(conversa.deps.hnd.abertos), 1)

    def test_um_ok_ao_nao_entendi_nao_abre_passagem(self) -> None:
        # Achado 3 da revisao: o `MSG_NAO_ENTENDI` oferece um colega mas nao
        # pergunta, e um «ok» a ele nao e um pedido de humano.
        estado = {"messages": [{"role": "assistant", "content": nos_mod.MSG_NAO_ENTENDI}]}
        self.assertFalse(nos_mod.aceitou_o_colega(estado, "ok"))
        estado = {"messages": [{"role": "assistant", "content": nos_mod.MSG_FORA_DE_AMBITO}]}
        self.assertTrue(nos_mod.aceitou_o_colega(estado, "sim, um colega"))

    def test_o_sim_sem_oferta_nao_e_humano(self) -> None:
        conversa = _Conversa(hnd=Handoff())
        final = conversa.turno("sim")
        self.assertNotEqual(final["intent"], "humano")

    def test_uma_frase_com_colega_depois_da_oferta_nao_e_humano(self) -> None:
        # Achado 13: o «colega» numa frase de compra nao e um pedido de humano,
        # nem logo depois de o oferecermos.
        conversa = _Conversa(hnd=Handoff())
        conversa.turno("bom dia")
        final = conversa.turno("quero comprar uma camisa azul para o meu colega")
        self.assertEqual(final["intent"], "comprar")


class TestUmToqueNaoReleAFraseAntiga(unittest.TestCase):
    """Defeito 2: o «Continuar» do consentimento chegava ao `classify`, que relia ontem."""

    def test_um_botao_desconhecido_nao_reclassifica_a_frase_de_ontem(self) -> None:
        conversa = _Conversa()
        conversa.turno("quero comprar uma camisa azul")
        propostas = conversa.backend.chamadas.copy()

        final = _toque(conversa, "continuar")

        self.assertEqual(final["intent"], "outro")
        self.assertEqual(conversa.backend.chamadas, propostas)
        texto, _, botoes = conversa.saida.enviadas[-1]
        self.assertIn(nos_mod.MSG_DIGA_O_QUE_PROCURA, texto)
        self.assertNotIn("Camisa Azul", texto)
        self.assertEqual(botoes, ())

    def test_o_texto_do_turno_de_um_toque_e_vazio(self) -> None:
        estado = {
            "input_kind": "interactive",
            "messages": [{"role": "user", "content": "quero comprar uma camisa azul"}],
        }
        self.assertEqual(nos_mod._texto_do_turno(estado), "")


class TestOFimDeAmbitoSoMudaPeloClassify(unittest.TestCase):
    """Achados 1 e 2 da revisao: o texto novo so sai quando o `classify` decidiu."""

    def test_a_guarda_de_entrada_com_nao_quero_continua_fora_de_ambito(self) -> None:
        estado = {
            "intent": None,
            "guard": {"veredicto": "out_of_domain"},
            "messages": [{"role": "user", "content": "nao quero saber de futebol"}],
        }
        self.assertEqual(nos_mod._fora_de_ambito_do_turno(estado), nos_mod.MSG_FORA_DE_AMBITO)

    def test_um_aceito_que_nao_se_leu_nao_agradece(self) -> None:
        estado = {
            "intent": "outro",
            "input_kind": "interactive",
            "botao": f"{nos_mod.PREFIXO_DO_ACEITO_ORCAMENTO}ORC-ABCDEFGH",
        }
        self.assertEqual(nos_mod._fora_de_ambito_do_turno(estado), nos_mod.MSG_FORA_DE_AMBITO)

    def test_o_cancelar_pela_janela_como_nas_baterias(self) -> None:
        conversa = _Conversa()
        conversa.turno("quero comprar uma camisa azul")
        final = conversa.turno(nos_mod.BOTAO_CANCELAR, tipo="interactive")
        self.assertIsNone(final["cart"])
        self.assertIn(TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"], conversa.saida.textos[-1])


class TestQuemSoTemOColega(unittest.TestCase):
    """KAM-471: sem outra saida pergunta-se, e o «sim» leva la; com outra, o «sim» nao."""

    def test_o_sim_so_vale_quando_se_perguntou(self) -> None:
        from kamba_agr.verticais.vendedor import textos as t

        meios, pontos = t.TEXTOS_DOS_MEIOS, t.TEXTOS_DO_LEVANTAMENTO
        for texto, aceita in (
            (meios["sem_meios"], True), (meios["nao_ha_outra"], True), (meios["ja_nao_muda"], True),
            (pontos["sem_pontos"], True), (t.TEXTOS_DO_CARRINHO["por_verificar"], True),
            (meios["por_mudar"], False), (pontos["ponto_por_ler"], False),
            (t.TEXTOS_DO_CARRINHO["por_actualizar"], False), (t.MSG_NAO_ENTENDI, False),
            (t.TEXTOS_DA_ENCOMENDA["falha_de_momento"], False),
        ):
            with self.subTest(texto):
                estado = {"messages": [{"role": "assistant", "content": texto}]}
                self.assertEqual(nos_mod.aceitou_o_colega(estado, "sim"), aceita)
                self.assertEqual(nos_mod.botoes_seguros_da_guarda({}, texto), (HUMANO,))


class TestARegraHumanoApanhaODonoEALoja(unittest.TestCase):
    """Defeito 4, sem reabrir o achado 13."""

    def test_falar_com_o_dono_ou_a_loja_e_humano(self) -> None:
        for frase in (
            "Quero falar com dono",
            "quero falar com o dono",
            "posso falar com a dona?",
            "quero falar com a loja",
        ):
            self.assertEqual(nos_mod.intencao_por_regras(frase), "humano", frase)

    def test_o_dono_e_a_loja_fora_do_falar_com_nao_sao_humano(self) -> None:
        self.assertEqual(
            nos_mod.intencao_por_regras("quero comprar uma camisa para o meu colega"), "comprar"
        )
        self.assertNotEqual(nos_mod.intencao_por_regras("a loja tem camisas?"), "humano")
        self.assertNotEqual(nos_mod.intencao_por_regras("o dono vende sapatos?"), "humano")


class TestOCancelarConfirma(unittest.TestCase):
    """Defeito 5: o «Cancelar» confirma e larga o carrinho."""

    def test_o_botao_cancelar_confirma_o_cancelamento(self) -> None:
        conversa = _Conversa()
        conversa.turno("quero comprar uma camisa azul")
        final = _toque(conversa, nos_mod.BOTAO_CANCELAR)
        self.assertIsNone(final["cart"])
        texto, _, botoes = conversa.saida.enviadas[-1]
        self.assertIn(TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"], texto)
        self.assertNotIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, ())

    def test_o_cancelar_escrito_tambem(self) -> None:
        conversa = _Conversa()
        conversa.turno("quero comprar uma camisa azul")
        final = conversa.turno("cancela")
        self.assertIsNone(final["cart"])
        self.assertIn(TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"], conversa.saida.textos[-1])


if __name__ == "__main__":
    unittest.main()
