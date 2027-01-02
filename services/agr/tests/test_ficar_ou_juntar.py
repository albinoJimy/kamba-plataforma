"""KAM-685: «quero 4 carregadores» com tres no carrinho pergunta se sao quatro ao todo ou mais quatro.

As conversas correm no grafo inteiro, com o tradutor de escolhas ligado e desligado.
"""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.saida import MAXIMO_DO_TITULO, RespostaInvalidaError, titulo_do_botao
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.linhas import toque_do_carrinho
from kamba_agr.verticais.vendedor.perguntas import pergunta_dos_ids
from kamba_agr.verticais.vendedor.textos import TEXTOS_DO_CARRINHO
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, ComVariasLinhas
from test_escolhas import Conversa

CARREGADOR = Produto("carregador", "Carregador de Parede", "fixo", 250_000, 50)
CABO = Produto("cabo", "Cabo Preto", "fixo", 100_000, 50)
PERGUNTA = TEXTOS_DO_CARRINHO["ficar_ou_juntar"]


class ComTresNoCarrinho(unittest.TestCase):
    def abrir(self, tradutor: bool = True, *, com_cabo: bool = False) -> None:
        self.conversa = Conversa(CARREGADOR, CABO, tradutor=tradutor)
        self.final = self.conversa.turno("quero 3 carregadores de parede")
        if com_cabo:
            self.final = self.conversa.turno("quero 1 cabo preto")

    def linhas(self, final: dict[str, Any]) -> dict[str, int]:
        return {l["sku"]: l["qty"] for l in (final["cart"] or {}).get("linhas", ())}

    def assertPergunta(self, final: dict[str, Any], n: int = 4, tem: int = 3) -> None:
        self.assertEqual(self.linhas(final)["carregador"], tem)
        unidades = "1 unidade" if tem == 1 else f"{tem} unidades"
        self.assertEqual(self.conversa.texto, f"Carregador de Parede - {unidades}\n{PERGUNTA}")
        self.assertEqual(
            [titulo_do_botao(b) for b in self.conversa.saida.enviadas[-1][2]],
            [f"Ficar com {n}", f"Juntar mais {n}"],
        )

    def perguntar(self, tradutor: bool = True, **como: bool) -> dict[str, str]:
        self.abrir(tradutor, **como)
        self.assertPergunta(self.conversa.turno("quero 4 carregadores de parede"))
        return {titulo_do_botao(b): b for b in self.conversa.saida.enviadas[-1][2]}


class TestQuandoSePergunta(ComTresNoCarrinho):
    def test_um_numero_para_o_que_ja_la_esta(self) -> None:
        for tradutor in (False, True):
            for com_cabo in (False, True):
                with self.subTest(tradutor=tradutor, com_cabo=com_cabo):
                    self.perguntar(tradutor, com_cabo=com_cabo)

    def test_o_mesmo_numero_e_um_mais_pequeno_tambem(self) -> None:
        for n, frase in ((3, "quero 3 carregadores de parede"), (2, "quero 2 carregadores de parede"),
                         (1, "quero um carregador de parede"), (4, "quero 4 carregadores de parede e mais nada")):
            with self.subTest(frase):
                self.abrir()
                self.assertPergunta(self.conversa.turno(frase), n)

    def test_quem_diz_que_e_para_juntar_nao_e_perguntado(self) -> None:
        for frase in ("quero mais 4 carregadores de parede", "também quero 4 carregadores de parede",
                      "quero comprar outros 4 carregador de parede",
                      "quero + 4 carregadores de parede", "quero 4 carregadores de parede a mais"):
            for tradutor in (False, True):
                with self.subTest(frase, tradutor=tradutor):
                    self.abrir(tradutor)
                    self.assertEqual(self.linhas(self.conversa.turno(frase)), {"carregador": 7})
                    self.assertIn("Total", self.conversa.texto)

    def test_o_que_parece_juntar_e_nao_e_pergunta(self) -> None:
        for resto in (", sem juntar", ", não junta", " e não mais", ", o mais rápido possível", " para outra pessoa",
                      ", mais tarde pago", ", quero pagar junto"):
            with self.subTest(resto):
                self.abrir()
                self.assertPergunta(self.conversa.turno(f"quero 4 carregadores de parede{resto}"))

    def test_quem_ja_disse_que_e_o_total_nao_e_perguntado(self) -> None:
        for resto in ("ao todo", "no total", "em vez de 3"):
            with self.subTest(resto):
                self.abrir()
                self.assertEqual(self.linhas(self.conversa.turno(f"quero 4 carregadores de parede {resto}")), {"carregador": 4})

    def test_sem_numero_e_com_outro_artigo_tudo_como_antes(self) -> None:
        self.abrir()
        self.assertEqual(self.linhas(self.conversa.turno("quero 4 cabo preto")), {"carregador": 3, "cabo": 4})
        self.assertEqual(self.linhas(self.conversa.turno("2 unidades")), {"carregador": 3, "cabo": 2})
        self.assertEqual(self.linhas(self.conversa.turno("quero comprar carregador de parede"))["carregador"], 4)


class TestAResposta(ComTresNoCarrinho):
    def test_os_dois_botoes_e_o_duplo_toque(self) -> None:
        for tradutor in (False, True):
            for titulo, ficam in (("Ficar com 4", 4), ("Juntar mais 4", 7)):
                with self.subTest(titulo, tradutor=tradutor):
                    botao = self.perguntar(tradutor, com_cabo=True)[titulo]
                    for _ in range(2):
                        final = self.conversa.toca(botao)
                        self.assertEqual(self.linhas(final), {"carregador": ficam, "cabo": 1})
                        self.assertIn("Total", self.conversa.texto)
                        self.assertEqual(final["stage"], "awaiting_confirm")

    def test_a_resposta_escrita(self) -> None:
        ficam = {
            "ficar com 4": 4, "4": 4, "4 ao todo": 4, "fico com 4": 4, "só 4": 4, "são 4": 4, "quero 4": 4,
            "não, só 4": 4, "não é para juntar": 4, "não quero mais 4": 4, "4 carregadores": 4, "fica": 4,
            "quero 4 carregadores de parede": 4, "4 no total": 4, "quatro": 4,
            "juntar": 7, "juntar mais 4": 7, "mais 4": 7, "junta": 7, "é para juntar": 7, "só mais 4": 7,
            "junta-as": 7, "sim, junta": 7, "mais 4 carregadores": 7, "outros 4": 7, "mais": 7,
            "7": 7, "7 ao todo": 7, "são 7": 7, "mais 2": 5, "5": 5, "junta 7 ao todo": 7,
            "não": 3, "deixa estar": 3, "não quero nada": 3,
            # Achados da revisao: o numero escrito vale sempre, e um «nao» nunca soma.
            "fico com 5": 5, "ficar com 2": 2, "fica com 10": 10, "trocar para 5": 5, "não, 4": 4, "não, 5": 5,
            "não é preciso juntar": 4, "não pode juntar": 4, "juntar não, ficar com 4": 4, "sem juntar": 4,
            "não, junta": 7, "juntar, ficam 7": 7, "juntar às 3": 7, "ficar com 4 em vez de 3": 4, "errei, são 4": 4,
            "fica com as que tenho": 3, "deixa como está": 3, "+ 4": 7,
        }
        for tradutor in (False, True):
            for frase, quantos in ficam.items():
                with self.subTest(frase, tradutor=tradutor):
                    self.perguntar(tradutor)
                    final = self.conversa.turno(frase)
                    self.assertEqual(self.linhas(final), {"carregador": quantos})
                    self.assertIn("Total", self.conversa.texto)

    def test_a_que_nao_diz_qual_pergunta_outra_vez(self) -> None:
        for tradutor in (False, True):
            for frase in ("sim", "quero", "pode ser 4?", "mais 1 ou 2", "mais 0", "menos 1", "não sei se junto",
                          "não quero ficar com 4, junta", "juntar as 5"):
                with self.subTest(frase, tradutor=tradutor):
                    self.perguntar(tradutor)
                    self.assertPergunta(self.conversa.turno(frase))

    def test_mudar_de_assunto_segue_e_o_carrinho_fica(self) -> None:
        for tradutor in (False, True):
            for frase in ("quanto custa o cabo preto?", "onde fica a loja?"):
                with self.subTest(frase, tradutor=tradutor):
                    self.perguntar(tradutor)
                    self.assertEqual(self.linhas(self.conversa.turno(frase)), {"carregador": 3})
                    self.assertNotIn(PERGUNTA, self.conversa.texto)
            self.perguntar(tradutor)
            self.assertEqual(self.linhas(self.conversa.turno("quero 2 cabo preto")), {"carregador": 3, "cabo": 2})

    def test_cancelar_continua_a_largar_tudo(self) -> None:
        self.perguntar()
        self.assertIsNone(self.conversa.turno("cancelar")["cart"])

    def test_um_botao_de_um_carrinho_que_mudou_nao_o_altera(self) -> None:
        botao = self.perguntar()["Juntar mais 4"]
        self.conversa.turno("quero 2 cabo preto")
        self.assertEqual(self.linhas(self.conversa.toca(botao)), {"carregador": 3, "cabo": 2})
        self.assertIn(TEXTOS_DO_CARRINHO["lista_antiga"], self.conversa.texto)

    def test_um_numero_que_nao_cabe_diz_se(self) -> None:
        self.perguntar()
        final = self.conversa.turno("20000")
        self.assertEqual(self.linhas(final), {"carregador": 3})
        self.assertIn("QUANTIDADE_ACIMA_DO_MAXIMO", final["avisos"])

    def test_mais_do_que_ha_diz_se_e_nao_se_junta(self) -> None:
        self.abrir()
        self.conversa.turno("quero 49 carregadores de parede")
        juntar = self.conversa.saida.enviadas[-1][2][1]
        self.assertEqual(titulo_do_botao(juntar), "Juntar mais 49")
        self.assertEqual(self.linhas(self.conversa.toca(juntar)), {"carregador": 3})


class TestORepetido(ComVariasLinhas):
    """O turno volta a fila quando o envio falha, e corre sobre o que a primeira volta deixou."""

    def test_a_pergunta_e_a_mesma(self) -> None:
        self.diz("quero comprar uma camisa azul")
        for _ in range(2):
            final = self.diz("quero comprar 2 camisa azul", wamid=O_MESMO)
            self.assertEqual(self.linhas(final), {CAMISA: 1})
            self.assertIn(PERGUNTA, self.texto)

    def test_a_mesma_frase_outra_vez_e_o_total_e_repetida_fica_na_mesma(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero comprar 2 camisa azul")
        for _ in range(2):
            self.assertEqual(self.linhas(self.diz("quero comprar 2 camisa azul", wamid=O_MESMO)), {CAMISA: 2})
            self.assertIn("Total", self.texto)
        self.assertEqual(self.linhas(self.diz("mais 2")), {CAMISA: 4})

    def test_a_resposta_nao_soma_duas_vezes(self) -> None:
        for resposta in ("Juntar mais 2", "juntar", "mais 2"):
            with self.subTest(resposta):
                self.setUp()
                self.diz("quero comprar uma camisa azul")
                self.diz("quero comprar 2 camisa azul")
                como = {"botao": self.opcao(resposta)} if resposta[0] == "J" else {"texto": resposta}
                for _ in range(2):
                    final = self.diz(**como, wamid=O_MESMO)
                    self.assertEqual(self.linhas(final), {CAMISA: 3})


class TestOsIds(unittest.TestCase):
    def test_o_total_e_as_que_se_juntam(self) -> None:
        for mau in ("cart:ficar:C1:0:4:4", "cart:somar:C1:0:7", "cart:ficar:C1:0:0", "cart:somar:C1:0:10000:1", "cart:ficar:C1:4"):
            with self.subTest(mau):
                self.assertIsNone(toque_do_carrinho(mau))
                self.assertRaises(RespostaInvalidaError, titulo_do_botao, mau)
        self.assertEqual(toque_do_carrinho("cart:somar:C1:2:7:4"), {"accao": "qtd", "cart_id": "C1", "linha": 2, "n": 7})
        self.assertLessEqual(len(titulo_do_botao("cart:somar:C1:0:9999:9998")), MAXIMO_DO_TITULO)
        for botao in ("cart:ficar:C1:0:4", "cart:somar:C1:0:7:4"):
            self.assertEqual(pergunta_dos_ids([botao]), "ficar_ou_juntar")


if __name__ == "__main__":
    unittest.main()
