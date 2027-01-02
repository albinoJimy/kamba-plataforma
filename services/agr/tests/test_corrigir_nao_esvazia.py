"""KAM-684: uma correccao da quantidade nao esvazia o carrinho, e quem o quer esvaziar continua a poder."""

from __future__ import annotations

import unittest

from kamba_agr.verticais.vendedor.quantidade import nucleo_do_nome
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, ComVariasLinhas
from test_ficar_ou_juntar import ComTresNoCarrinho

TRES = {"carregador": 3}


class TestUmArtigo(ComTresNoCarrinho):
    def ficam(self, casos: dict[str, int], *, com_cabo: bool = False) -> None:
        for tradutor in (False, True):
            for frase, quantas in casos.items():
                with self.subTest(frase, tradutor=tradutor):
                    self.abrir(tradutor, com_cabo=com_cabo)
                    final = self.conversa.turno(frase)
                    esperadas = {"carregador": quantas} if quantas else {}
                    self.assertEqual(self.linhas(final), esperadas | ({"cabo": 1} if com_cabo else {}))

    def test_a_correccao_deixa_o_numero_novo(self) -> None:
        self.ficam({
            "não quero 3, quero 4 carregadores de parede": 4, "não quero 3 carregadores de parede, quero 4": 4,
            "não quero 3, quero 4": 4, "já não quero 3, quero 2": 2, "não quero 3, só 2": 2,
            "não quero 3 carregadores, só 2": 2, "não quero 3 carregadores de parede, são 2": 2, "não quero 3 mas sim 4": 4,
        })

    def test_tirar_unidades_deixa_as_outras(self) -> None:
        self.ficam({
            "tira 1": 2, "tira um": 2, "tirar 1 unidade": 2, "remove 2": 1, "tira mais 1": 2, "tira 1 desses": 2,
            "tira 1 carregador": 2, "tira 2 carregadores": 1, "cancela 1": 2, "cancela 2 carregadores": 1,
        })

    def test_quem_quer_esvaziar_esvazia(self) -> None:
        self.ficam({
            "tira 3": 0, "tira os 3": 0, "tira os 3 artigos": 0, "Tirar um artigo": 0, "cancela 3": 0, "tira": 0, "tira o carregador": 0, "tira os carregadores": 0,
            "não quero o carregador": 0, "já não quero": 0, "não quero nada": 0, "apaga o carrinho": 0, "cancelar": 0,
        })

    def test_com_uma_so_unidade_tirar_uma_esvazia(self) -> None:
        for frase in ("tira 1", "tira um artigo", "não quero 1 carregador", "tira 1 carregador"):
            with self.subTest(frase):
                self.abrir()
                self.conversa.turno("tira 2")
                self.assertEqual(self.linhas(self.conversa.turno(frase)), {})

    def test_o_que_nao_diz_com_quantas_fica_pergunta(self) -> None:
        for frase in ("tira um artigo", "tira 5", "tira 5 carregadores", "não quero 3 carregadores", "tira 1 ou 2",
                      "tira 1 ou 2 carregadores", "não quero 20000 carregadores", "não quero 3, quero mais 1"):
            with self.subTest(frase):
                self.abrir()
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES)
                self.assertIn("QUANTIDADE_EM_FALTA", final["avisos"])
                self.assertEqual(self.linhas(self.conversa.turno("2")), {"carregador": 2})
                self.abrir()
                self.conversa.turno(frase)
                self.assertEqual(self.linhas(self.conversa.turno("nenhuma")), {})

    def test_com_dois_artigos(self) -> None:
        self.ficam({"não quero 3, quero 4 carregadores de parede": 4, "tira 1 carregador": 2, "tira os carregadores": 0}, com_cabo=True)

    def test_com_dois_artigos_o_numero_sem_nome_pergunta_em_qual(self) -> None:
        for frase in ("tira 1", "não quero 3, quero 4"):
            with self.subTest(frase):
                self.abrir(com_cabo=True)
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES | {"cabo": 1})
                self.assertIn("ALTERAR_QUAL", final["avisos"])
        # As que recusa sao as do artigo mostrado: e dele que fala.
        self.abrir(com_cabo=True)
        self.assertEqual(self.linhas(self.conversa.turno("não quero 1, quero 2")), TRES | {"cabo": 2})

    def test_com_dois_artigos_as_unidades_a_tirar_esperam_pelo_artigo(self) -> None:
        for resposta in ("carregador", "1 do carregador", "toque"):
            with self.subTest(resposta):
                self.abrir(com_cabo=True)
                perguntou = self.conversa.turno("tira 1")
                if resposta == "toque":
                    final = self.conversa.toca(f"cart:alterar:{perguntou['cart']['cart_id']}:1")
                else:
                    final = self.conversa.turno(resposta)
                self.assertEqual(self.linhas(final), {"carregador": 2, "cabo": 1})
        self.abrir(com_cabo=True)
        self.conversa.turno("tira 1")
        self.assertEqual(self.linhas(self.conversa.turno("cabo")), TRES)
        self.abrir(com_cabo=True)
        self.conversa.turno("tira as 2")
        self.assertEqual(self.linhas(self.conversa.turno("carregador")), {"carregador": 1, "cabo": 1})
        for pedido, resposta in (("tira 5", "carregador"), ("tira 1", "2 do carregador")):
            with self.subTest(resposta):
                self.abrir(com_cabo=True)
                self.conversa.turno(pedido)
                final = self.conversa.turno(resposta)
                self.assertEqual(self.linhas(final), TRES | {"cabo": 1})
                self.assertIn("QUANTIDADE_EM_FALTA", final["avisos"])

    def test_a_resposta_a_que_artigo_quer_tirar_pode_trazer_unidades(self) -> None:
        for resposta, quantas in {"2 carregadores": 1, "1 carregador": 2, "carregador": 0, "3 carregadores": 0}.items():
            with self.subTest(resposta):
                self.abrir(com_cabo=True)
                self.assertIn("REMOVER_QUAL", self.conversa.turno("tira um artigo")["avisos"])
                esperadas = {"carregador": quantas} if quantas else {}
                self.assertEqual(self.linhas(self.conversa.turno(resposta)), esperadas | {"cabo": 1})

    def test_o_plural_em_es(self) -> None:
        self.assertLessEqual({"carregador", "carregadore"}, nucleo_do_nome("Carregador de Parede"))
        self.assertNotIn("camisae", nucleo_do_nome("Camisa Azul"))


class TestORepetido(ComVariasLinhas):
    """O turno volta a fila quando o envio falha: as unidades tiram-se uma vez."""

    def test_nao_tira_outra_vez(self) -> None:
        self.diz("quero 4 camisa azul")
        for _ in range(3):
            self.assertEqual(self.linhas(self.diz("tira 1", wamid=O_MESMO)), {CAMISA: 3})
        self.assertEqual(self.linhas(self.diz("tira 1")), {CAMISA: 2})


if __name__ == "__main__":
    unittest.main()
