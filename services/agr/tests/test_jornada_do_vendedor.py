"""KAM-358 — as tres respostas erradas da conversa de staging de 2026-12-15.

Cada familia mede o caso com a flag `jornada` ligada **e** desligada: desligada,
o comportamento e o de antes (o ensaio que falharia com o codigo actual e o
ligado; o desligado prova que a flag e a unica porta).
"""

from __future__ import annotations

import unittest

from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.arestas import ARTIGO_EM_FALTA, AVISOS

from test_vendedor import Relogio, _Conversa, correr, estado_de, montar

BOAS_VINDAS = nos_mod.TEXTOS_PROPOSTOS["boas_vindas"]
QUAL_ARTIGO = nos_mod.TEXTOS_PROPOSTOS["qual_artigo"]
PASSO_SEGUINTE = nos_mod.TEXTOS_PROPOSTOS["passo_seguinte"]


class TestSaudacao(unittest.TestCase):
    """Defeito 1: «ola» recebia o fora de ambito com o botao de colega."""

    def test_ola_recebe_as_boas_vindas_sem_botao_de_colega(self) -> None:
        chamadas: list[str] = []
        grafo, _, _, saida, _ = montar(jornada=True, classificador=chamadas.append)
        correr(grafo, estado_de("Ola"))
        texto, _, botoes = saida.enviadas[-1]
        self.assertIn(BOAS_VINDAS, texto)
        self.assertNotIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, ())
        # A saudacao nao vai ao modelo.
        self.assertEqual(chamadas, [])

    def test_sem_a_flag_fica_o_fora_de_ambito(self) -> None:
        grafo, _, _, saida, _ = montar()
        correr(grafo, estado_de("ola"))
        texto, _, botoes = saida.enviadas[-1]
        self.assertIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, ("falar_com_humano",))

    def test_saudacao_com_pedido_segue_o_pedido(self) -> None:
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("ola, quanto custa a camisa azul?"))
        self.assertNotIn(BOAS_VINDAS, saida.textos[-1])
        self.assertIn("Camisa Azul", saida.textos[-1])

    def test_formas_de_saudacao(self) -> None:
        for texto in ("ola", "Olá!", "oi", "Bom dia", "boa tarde, tudo bem?", "boas 👋", "  OI  "):
            with self.subTest(texto=texto):
                self.assertTrue(nos_mod.e_saudacao(texto))
        for texto in ("ola, tem camisas?", "bom dia quero comprar", "olaria", "", "obrigado"):
            with self.subTest(texto=texto):
                self.assertFalse(nos_mod.e_saudacao(texto))


class TestArtigoDoTurnoAnterior(unittest.TestCase):
    """Defeito 2: «quero comprar 1» pesquisava a frase e respondia `NOT_FOUND`."""

    def test_quero_comprar_um_usa_o_artigo_mostrado_antes(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar 1")
        self.assertNotIn("NOT_FOUND", final["avisos"])
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))
        self.assertEqual(final["stage"], "awaiting_confirm")

    def test_a_quantidade_reclamada_vale(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero 3")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 3),))

    def test_sem_a_flag_continua_not_found(self) -> None:
        conversa = _Conversa()
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar 1")
        self.assertIn("NOT_FOUND", final["avisos"])

    def test_sem_artigo_anterior_pergunta_qual(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))
        self.assertIn(QUAL_ARTIGO, conversa.saida.textos[-1])
        self.assertIsNone(final.get("cart"))

    def test_o_artigo_anterior_expira_com_o_prazo_do_carrinho(self) -> None:
        relogio = Relogio()
        conversa = _Conversa(jornada=True, relogio=relogio)
        conversa.turno("quanto custa a camisa azul?")
        relogio.avancar(nos_mod.TTL_DO_CARRINHO_S + 1)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))

    def test_um_artigo_nomeado_que_nao_existe_continua_not_found(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar sapatos")
        self.assertIn("NOT_FOUND", final["avisos"])
        self.assertIsNone(final.get("cart"))

    def test_com_dois_artigos_mostrados_pergunta_qual(self) -> None:
        conversa = _Conversa(jornada=True)
        meio = conversa.turno("quanto custa a camisa azul e o vestido de festa?")
        self.assertEqual(len(meio["ofertas"]), 2)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))

    def test_um_turno_sem_artigos_nao_apaga_o_anterior(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        conversa.turno("ola")
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))

    def test_palavras_que_nao_nomeiam_artigo(self) -> None:
        for texto in ("quero comprar 1", "levo esse", "sim, quero duas", "quero 2 unidades"):
            with self.subTest(texto=texto):
                self.assertFalse(nos_mod.nomeia_artigo(texto))
        for texto in ("quero comprar sapatos", "quero a camisa", "levo o carregador"):
            with self.subTest(texto=texto):
                self.assertTrue(nos_mod.nomeia_artigo(texto))

    def test_o_aviso_novo_esta_no_dominio_e_tem_frase(self) -> None:
        self.assertIn(ARTIGO_EM_FALTA, AVISOS)
        self.assertEqual(nos_mod.FRASE_DO_AVISO[ARTIGO_EM_FALTA], QUAL_ARTIGO)


class TestPassoSeguinte(unittest.TestCase):
    """Defeito 3: a listagem do artigo acabava sem passo seguinte."""

    def test_artigo_com_stock_propoe_encomendar(self) -> None:
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_sem_a_flag_nao_ha_passo_seguinte(self) -> None:
        grafo, _, _, saida, _ = montar()
        correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertNotIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_artigo_sem_fact_de_stock_nao_propoe(self) -> None:
        # O `sob_consulta` tem stock zero e a oferta de orcamento com botoes.
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("quanto custa o fato por medida?"))
        self.assertNotIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_com_o_carrinho_no_turno_nao_propoe(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quero comprar uma camisa azul")
        self.assertNotIn(PASSO_SEGUINTE, conversa.saida.textos[-1])

    def test_os_textos_propostos_nao_levam_digitos(self) -> None:
        for chave, texto in nos_mod.TEXTOS_PROPOSTOS.items():
            with self.subTest(chave=chave):
                self.assertNotRegex(texto, r"\d")


if __name__ == "__main__":
    unittest.main()
