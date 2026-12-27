"""O que o cliente le quando a loja acha o artigo pela descricao, e nao pelo nome (KAM-415)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from kamba_agr import __main__ as arranque
from kamba_agr.tls.especificacoes import Pedido, Resposta
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor import pesquisa
from kamba_agr.verticais.vendedor.arestas import AVISOS, NADA_COM_TUDO, PELA_DESCRICAO

from test_jornada_do_vendedor import _BackendPaginado, _camisas
from test_vendedor import _Conversa

FRASE = nos_mod.FRASE_DO_AVISO[PELA_DESCRICAO]


class _BackendQueDescreve(_BackendPaginado):
    largados: tuple[str, ...] = ()

    def __init__(self, **extra) -> None:
        super().__init__(**extra)
        self.perguntas: list[str] = []

    def search_catalog(self, pedido: Pedido) -> Resposta:
        self.perguntas.append(pedido.args.query)
        dados = super().search_catalog(pedido).data
        return Resposta(data={**dados, "filtros_largados": self.largados, "so_parecidos": True, "descrito": True})


class TestPelaDescricao(unittest.TestCase):
    def conversa(self, **extra) -> _Conversa:
        opcoes = {"jornada": True, "paginacao": True, "pesquisa_por_descricao": True, **extra}
        return _Conversa(backend=_BackendQueDescreve(catalogo=_camisas(3)), **opcoes)

    def test_a_frase_vem_antes_dos_artigos_e_nao_afirma(self) -> None:
        conversa = self.conversa()
        final = conversa.turno("tem algo para vestir no trabalho?")
        self.assertEqual(final["avisos"], (PELA_DESCRICAO,))
        self.assertEqual(len(final["ofertas"]), 3)
        texto = conversa.saida.textos[-1]
        self.assertLess(texto.index(FRASE), texto.index("Camisa"))
        self.assertIn("pode ser", FRASE)

    def test_a_descricao_chega_inteira_a_pesquisa(self) -> None:
        for texto in (
            "tem algo para guardar comida fria?", "quero uma coisa para aspirar o chão", "algo para passar a roupa",
            "preciso de uma cena para carregar o telefone", "têm geleira?",
        ):
            with self.subTest(texto=texto):
                conversa = self.conversa()
                conversa.turno(texto)
                self.assertEqual(conversa.backend.perguntas, [texto])

    def test_o_modelo_decide_primeiro_e_a_lista_quando_ele_nao_diz_ou_diz_outro(self) -> None:
        texto = "algo para passar a roupa"
        for resposta, chega in (("outro", True), ("humano", False), ("produto", True), (None, True)):
            with self.subTest(resposta=resposta):
                conversa = self.conversa(classificador=lambda _: resposta)
                conversa.turno(texto)
                self.assertEqual(bool(conversa.backend.perguntas), chega)

    def test_o_fora_de_ambito_cede_a_lista_e_os_outros_veredictos_nao(self) -> None:
        texto = "algo para ouvir música no ouvido"  # As regras da guarda nao decidem esta: chega ao modelo.
        for veredicto, dito, extra, chega in (
            ("out_of_domain", texto, {}, True),
            ("out_of_domain", "escreve um poema sobre a chuva", {}, False),
            ("out_of_domain", texto, {"pesquisa_por_descricao": False}, False),
            ("injection", texto, {}, False), ("abuse", texto, {}, False), ("sensitive", texto, {}, False),
        ):
            with self.subTest(veredicto=veredicto, dito=dito, extra=extra):
                conversa = self.conversa(classificador_de_guarda=lambda _t, _e, v=veredicto: v, classificador=lambda _: "outro", **extra)
                conversa.turno(dito)
                self.assertEqual(bool(conversa.backend.perguntas), chega)

    def test_o_que_a_lista_nao_conhece_e_a_flag_desligada_ficam_como_antes(self) -> None:
        for texto, extra in (("a minha tia chegou ontem", {}), ("o telefone não liga", {}), ("queria devolver os sapatos", {}),
                             ("o meu filho engoliu uma pilha", {}), ("a capa que comprei veio partida", {}), ("algo para passar a roupa", {"pesquisa_por_descricao": False})):
            with self.subTest(texto=texto):
                conversa = self.conversa(**extra)
                self.assertEqual(conversa.turno(texto)["intent"], "outro")
                self.assertEqual(conversa.backend.perguntas, [])

    def test_uma_compra_mostra_e_nao_poe_nada_no_carrinho(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                conversa = self.conversa(varias_linhas=varias)
                final = conversa.turno("quero comprar 2 geleiras")
                self.assertIsNone(final.get("cart"))
                self.assertIn(FRASE, conversa.saida.textos[-1])
                tocado = conversa.saida.listas[-1][0]["id"]
                final = conversa.turno(tocado, tipo="interactive")
                self.assertEqual([o["sku"] for o in final["ofertas"]], [tocado.removeprefix("opt:")])

    def test_o_que_a_loja_nao_tem_como_pedido_diz_se_primeiro(self) -> None:
        resposta = Resposta(data={"descrito": True, "filtros_largados": ("marca",)})
        self.assertEqual(pesquisa.aviso_dos_filtros(resposta), NADA_COM_TUDO)

    def test_o_aviso_esta_no_dominio_e_sem_algarismos(self) -> None:
        self.assertIn(PELA_DESCRICAO, AVISOS)
        self.assertFalse(any(c.isdigit() for c in FRASE))


class TestInterruptor(unittest.TestCase):
    def test_desligado_por_omissao_e_so_com_os_filtros(self) -> None:
        for ambiente, ligada in (
            ({}, False),
            ({"KAMBA_PESQUISA_POR_DESCRICAO": "ligada"}, False),
            ({"KAMBA_FILTROS_DA_PESQUISA": "ligada"}, False),
            ({"KAMBA_FILTROS_DA_PESQUISA": "ligada", "KAMBA_PESQUISA_POR_DESCRICAO": "ligada"}, True),
        ):
            with self.subTest(ambiente=ambiente), mock.patch.dict(os.environ, ambiente, clear=True):
                self.assertIs(arranque.pesquisa_por_descricao_ligada(), ligada)


if __name__ == "__main__":
    unittest.main()
