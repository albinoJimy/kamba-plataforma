"""KAM-671: «voltar» recua um passo, pelo grafo inteiro, sem perder o carrinho nem registar um pedido."""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.saida import MODO_DE_ENTREGA, MODO_DE_LEVANTAMENTO, MODO_POR_MUDAR, PREFIXO_DE_CONFIRMACAO, PREFIXO_DE_MUDAR
from kamba_agr.saida import PREFIXO_DA_ZONA
from kamba_agr.verticais.vendedor import ponto_da_compra as p
from kamba_agr.verticais.vendedor.leitura import recua
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENTREGA
from test_saidas_do_ecra import NosEcras


class TestVoltar(NosEcras):
    barra: str | None = None

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        if self.barra:
            portas["classificador_de_guarda"] = lambda _t, _e: self.barra
        super().nova_conversa(produtos, **portas)

    def volta(self, dito: str = "voltar") -> tuple[str, list[str]]:
        antes = len(self.conversa.saida.enviadas)
        final = self.fala(dito)
        self.assertEqual(len(self.conversa.saida.enviadas), antes + 1, "uma resposta, e so uma")
        self.assertTrue(self.carrinho(final), "o carrinho fica")
        self.assertFalse(self.com.registados, "nada se regista")
        return self.ponto(final), self.ecra(antes)[0]

    def tem(self, prefixo: str, ids: list[str]) -> None:
        self.assertTrue(any(i.startswith(prefixo) for i in ids), f"sem {prefixo} em {ids}: {self.texto}")

    def test_na_entrega_passo_a_passo_ate_ao_alterar(self) -> None:
        for ponto in (p.MORADA, p.BAIRRO):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                onde, ids = self.volta()
                self.assertEqual(onde, p.ZONA)
                self.tem(PREFIXO_DA_ZONA, ids)
                self.assertNotIn(TEXTOS_DA_ENTREGA["fora_das_zonas"], self.texto)
                onde, ids = self.volta()
                self.assertEqual(onde, p.MODALIDADE)
                self.assertLessEqual({MODO_DE_LEVANTAMENTO, MODO_DE_ENTREGA}, set(ids))
                self.tem(PREFIXO_DE_MUDAR, self.volta()[1])
                self.assertIn(MODO_DE_ENTREGA, self.volta()[1], "do «Alterar» volta-se ao carrinho")

    def test_no_ponto_de_levantamento_volta_a_perguntar_como_quer_receber(self) -> None:
        self.ir_ate(p.PONTO_DE_LEVANTAMENTO)
        onde, ids = self.volta()
        self.assertEqual(onde, p.MODALIDADE)
        self.assertIn(MODO_DE_ENTREGA, ids)

    def test_no_resumo_abre_o_que_o_alterar_abre(self) -> None:
        self.ir_ate(p.POR_CONFIRMAR)
        ids = self.volta()[1]
        self.assertIn(MODO_POR_MUDAR, ids)
        self.tem(PREFIXO_DE_MUDAR, ids)
        self.tem(PREFIXO_DE_CONFIRMACAO, self.volta()[1])

    def test_com_o_nome_por_dizer_volta_ao_carrinho_e_o_nome_ainda_se_le(self) -> None:
        self.ir_ate(p.NOME)
        self.assertIn(MODO_POR_MUDAR, self.volta()[1])
        self.assertEqual(self.volta()[0], p.NOME)
        self.assertEqual(self.ponto(self.fala("Zuleica Ndembo")), p.CONTACTO)

    def test_no_numero_e_no_email_mostra_o_carrinho(self) -> None:
        for ponto in (p.CONTACTO, p.OUTROS_DADOS):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                self.assertEqual(self.volta()[0], ponto)
                self.assertIn("Total:", self.texto)

    def test_a_mudar_o_nome_volta_ao_resumo(self) -> None:
        self.ir_ate(p.POR_CONFIRMAR)
        self.fala("voltar")
        self.conversa.turno(botao=self.no_ecra("cart:nome:"))
        onde, ids = self.volta()
        self.assertEqual(onde, p.POR_CONFIRMAR)
        self.tem(PREFIXO_DE_CONFIRMACAO, ids)

    def test_sem_carrinho_abre_o_menu(self) -> None:
        for ponto in (p.SEM_CARRINHO, p.VARIANTE, p.QUANTIDADE, p.POR_PAGAR):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                pedidos = len(self.com.registados)
                antes = len(self.conversa.saida.enviadas)
                self.fala("voltar")
                self.assertIn("menu:comprar", self.ecra(antes)[0])
                self.assertEqual(len(self.com.registados), pedidos)

    def test_a_pergunta_da_morada_diz_como_se_volta(self) -> None:
        self.ir_ate(p.MORADA)
        self.assertIn("«voltar»", self.texto)

    def test_as_maneiras_de_o_dizer(self) -> None:
        for dito in ("voltar", "Voltar.", "volta atrás", "quero voltar"):
            self.assertTrue(recua(dito), dito)
        for dito in ("sair", "quero sair", "vou voltar amanhã", "voltar a comprar", "Rua do Voltar"):
            self.assertFalse(recua(dito), dito)

    def test_a_guarda_nao_barra_o_voltar(self) -> None:
        self.barra = "out_of_domain"
        self.ir_ate(p.ZONA)
        self.assertEqual(self.volta()[0], p.MODALIDADE)

    def test_sair_continua_a_repetir_a_pergunta(self) -> None:
        self.ir_ate(p.ZONA)
        self.assertEqual(self.volta("sair")[0], p.ZONA)


if __name__ == "__main__":
    unittest.main()
