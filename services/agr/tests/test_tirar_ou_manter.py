"""KAM-461: com a lista de remover aberta, so tira um artigo a frase que o diz sem duvida.

Cada frase corre duas vezes no grafo inteiro: com o tradutor de escolhas ligado e desligado.
"""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.saida import MAXIMO_DO_TITULO, titulo_do_botao
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.textos import TEXTOS_DO_CARRINHO
from test_escolhas import Conversa

AZUL = Produto("camisa-azul", "Camisa Azul", "fixo", 1_250_000, 7)
VERDE = Produto("camisa-verde", "Camisa Verde", "fixo", 1_250_000, 7)
ARROZ = Produto("arroz", "Saco Arroz", "fixo", 500_000, 9)
PERGUNTA = TEXTOS_DO_CARRINHO["tirar_ou_manter"]
QUAL = TEXTOS_DO_CARRINHO["remover_qual"]

TIRAM = (
    "a azul", "Azul", "a camisa azul", "a azul, por favor", "quero tirar a azul", "tira a azul",
    "retirar a azul", "remove a camisa azul", "não, tira a azul", "não quero a azul", "já não quero a azul",
    "não quero ficar com a azul",
)
PERGUNTAM = (
    "quero a azul", "fico com a azul", "deixa a azul", "a azul não", "mantém a azul", "a azul fica",
    "não tires a azul", "não quero tirar a azul", "tira tudo menos a azul", "todos menos a azul",
    "prefiro a azul", "quero comprar a azul", "nunca tires a azul", "fico com a azul, tira as outras",
    "tira tudo e deixa a azul", "a azul é para ficar, tira o resto", "não é a azul que quero tirar",
    "não quero ficar sem a azul", "não quero perder a azul", "tira o resto, só quero a azul",
)


class ComAListaAberta(unittest.TestCase):
    def abrir(self, tradutor: bool, *catalogo: Produto) -> None:
        catalogo = catalogo or (AZUL, VERDE, ARROZ)
        self.conversa = Conversa(*catalogo, tradutor=tradutor)
        for produto in catalogo:
            final = self.conversa.turno(f"quero comprar {produto.designacao}")
        self.cart_id = final["cart"]["cart_id"]
        self.conversa.toca(f"cart:remover:{self.cart_id}")
        self.assertIn(QUAL, self.conversa.texto)

    def skus(self, final: dict[str, Any]) -> set[str]:
        return {l["sku"] for l in final["cart"]["linhas"]}

    def em_todas(self, frases: tuple[str, ...]):
        for tradutor in (False, True):
            for frase in frases:
                with self.subTest(frase, tradutor=tradutor):
                    self.abrir(tradutor)
                    yield frase, self.conversa.turno(frase)

    def assertPergunta(self, final: dict[str, Any]) -> None:
        self.assertEqual(self.skus(final), {"camisa-azul", "camisa-verde", "arroz"})
        self.assertEqual(self.conversa.texto, f"Camisa Azul\n{PERGUNTA}")
        botoes = self.conversa.saida.enviadas[-1][2]
        self.assertEqual([titulo_do_botao(b) for b in botoes], ["Tirar", "Manter"])
        self.assertTrue(all(len(titulo_do_botao(b)) <= MAXIMO_DO_TITULO for b in botoes))
        self.assertFalse(self.conversa.saida.listas[-1])


class TestAFrase(ComAListaAberta):
    def test_as_que_tiram(self) -> None:
        for frase, final in self.em_todas(TIRAM):
            self.assertEqual(self.skus(final), {"camisa-verde", "arroz"}, frase)

    def test_as_que_perguntam(self) -> None:
        for _, final in self.em_todas(PERGUNTAM):
            self.assertPergunta(final)

    def test_dois_artigos_com_a_mesma_palavra(self) -> None:
        for frase, final in self.em_todas(("a camisa", "tira a camisa", "quero a camisa")):
            self.assertEqual(len(self.skus(final)), 3, frase)
            self.assertIn(QUAL, self.conversa.texto)

    def test_quem_nao_quer_tirar_nenhum_ve_o_carrinho(self) -> None:
        for frase, final in self.em_todas(("não quero tirar nada", "já não quero tirar", "nenhuma", "deixa estar")):
            self.assertEqual(len(self.skus(final)), 3, frase)
            self.assertIn("Total", self.conversa.texto)

    def test_o_toque_na_lista_tira(self) -> None:
        for tradutor in (False, True):
            self.abrir(tradutor)
            azul = next(l["id"] for l in self.conversa.saida.listas[-1] if l["titulo"] == "Camisa Azul")
            self.assertEqual(self.skus(self.conversa.toca(azul)), {"camisa-verde", "arroz"})

    def test_mudar_de_assunto_segue(self) -> None:
        for frase, final in self.em_todas(("quanto custa a azul?", "tem calça preta?")):
            self.assertEqual(len(self.skus(final)), 3, frase)
            self.assertNotIn(PERGUNTA, self.conversa.texto)

    def test_sem_a_lista_aberta_o_nao_tirar_tambem_pergunta(self) -> None:
        for frase in ("não tires a azul", "tira tudo menos a azul", "fico com a azul, tira as outras"):
            self.conversa = Conversa(AZUL, VERDE, ARROZ)
            for produto in (AZUL, VERDE, ARROZ):
                self.conversa.turno(f"quero comprar {produto.designacao}")
            self.assertPergunta(self.conversa.turno(frase))


class TestAResposta(ComAListaAberta):
    def perguntar(self, tradutor: bool) -> dict[str, str]:
        self.abrir(tradutor)
        self.assertPergunta(self.conversa.turno("quero a azul"))
        return {titulo_do_botao(b): b for b in self.conversa.saida.enviadas[-1][2]}

    def test_os_dois_botoes(self) -> None:
        for tradutor in (False, True):
            for titulo, ficam in (("Tirar", 2), ("Manter", 3)):
                with self.subTest(titulo, tradutor=tradutor):
                    botao = self.perguntar(tradutor)[titulo]
                    final = self.conversa.toca(botao)
                    self.assertEqual(len(self.skus(final)), ficam)
                    self.assertIn("Total", self.conversa.texto)
                    self.assertEqual(final["stage"], "awaiting_confirm")

    def test_a_resposta_escrita(self) -> None:
        ficam = {
            "tirar": 2, "é para tirar": 2, "tira a azul": 2, "sim, tira": 2,
            "manter": 3, "não": 3, "deixa estar": 3, "fico com ela": 3, "quero a azul": 3, "não quero tirar": 3,
            "mantê-lo": 3, "tira-a": 2, "não, tira": 2, "já não quero": 2, "não a quero": 2, "não quero essa": 2,
            "não fico com ela": 2, "não quero ficar com ela": 2, "não mantenhas": 2,
        }
        for tradutor in (False, True):
            for frase, quantos in ficam.items():
                with self.subTest(frase, tradutor=tradutor):
                    self.perguntar(tradutor)
                    final = self.conversa.turno(frase)
                    self.assertIsNotNone(final["cart"])
                    self.assertEqual(len(self.skus(final)), quantos)
                    self.assertIn("Total", self.conversa.texto)

    def test_um_sim_nao_diz_qual_e_pergunta_se_outra_vez(self) -> None:
        for tradutor in (False, True):
            self.perguntar(tradutor)
            self.assertPergunta(self.conversa.turno("sim"))

    def test_o_manter_de_um_carrinho_antigo_mostra_o_de_agora(self) -> None:
        manter = self.perguntar(True)["Manter"]
        self.conversa.turno("tira a azul")
        final = self.conversa.toca(manter)
        self.assertEqual(self.skus(final), {"camisa-verde", "arroz"})
        self.assertIn(TEXTOS_DO_CARRINHO["lista_antiga"], self.conversa.texto)

    def test_cancelar_continua_a_largar_tudo(self) -> None:
        self.perguntar(True)
        self.assertIsNone(self.conversa.turno("cancelar")["cart"])


if __name__ == "__main__":
    unittest.main()
