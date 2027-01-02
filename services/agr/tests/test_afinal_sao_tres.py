"""KAM-674: uma frase que ja diz o que se quer nao recebe de volta a pergunta. Pelo grafo inteiro."""

from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any

from kamba_agr import pagamento_por_concluir as ppc
from kamba_agr.verticais.vendedor import ponto_da_compra as p
from kamba_agr.verticais.vendedor.identificacao import ler_resposta
from kamba_agr.verticais.vendedor.leitura_da_entrega import FORA, ler as ler_da_entrega
from kamba_agr.verticais.vendedor.leitura import intencao_por_regras, regra_incerta, sem_o_rodeio
from kamba_agr.verticais.vendedor.pesquisa import _query_de
from kamba_agr.verticais.vendedor.quantidade import ACIMA_DO_MAXIMO, POR_PERGUNTAR, corrige_a_quantidade
from kamba_core.idx import usos
from test_menu_de_entrada import pagamento
from test_saidas_do_ecra import NosEcras


class TestAfinalSaoTres(NosEcras):
    def test_em_qualquer_ponto_muda_a_quantidade_e_o_ponto_fica(self) -> None:
        for ponto in sorted(p.COM_CARRINHO):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                final = self.fala("afinal são três")
                self.assertEqual(self.carrinho(final), {"SKU-1": 3})
                self.assertEqual(self.ponto(final), ponto)
                self.assertIn("37 500 Kz", self.texto)

    def test_as_maneiras_de_o_dizer_no_resumo(self) -> None:
        for dito in ("afinal são 3", "quero antes 3", "muda para 3", "são 3 camisas", "não, são 3"):
            with self.subTest(dito):
                self.ir_ate(p.POR_CONFIRMAR)
                self.assertEqual(self.carrinho(self.fala(dito)), {"SKU-1": 3})
                self.assertIn("confirm:", "".join(self.ecra(-1)[0]))

    def _dois_artigos(self) -> None:
        self.ir_ate(p.POR_CONFIRMAR)
        final = self.fala("quero 2 perfume rosa")
        self.assertEqual(len(self.carrinho(final)), 2, self.texto)

    def test_com_varios_pergunta_em_qual_e_o_numero_nao_se_perde(self) -> None:
        for responde in ("toque", "escrito"):
            with self.subTest(responde):
                self._dois_artigos()
                final = self.fala("afinal são 3")
                self.assertEqual(self.carrinho(final)["SKU-1"], 1, "ainda nao se sabe em qual")
                final = (
                    self.conversa.turno(botao=self.no_ecra("Camisa Azul")) if responde == "toque" else self.fala("camisa azul")
                )
                self.assertEqual(self.carrinho(final)["SKU-1"], 3)
                self.assertEqual(len(self.carrinho(final)), 2)

    def test_o_numero_nao_fica_para_outra_pergunta(self) -> None:
        self._dois_artigos()
        self.fala("afinal são 3")
        self.fala("ver carrinho")
        for toque in ("cart:rever:", "cart:mudar:", "cart:alterar:", "Camisa Azul"):
            final = self.conversa.turno(botao=self.no_ecra(toque))
        self.assertEqual(self.carrinho(final)["SKU-1"], 1)

    def test_um_numero_mais_novo_vence_o_que_ficou_a_espera(self) -> None:
        self._dois_artigos()
        for dito in ("afinal são 3", "quero 2"):
            self.fala(dito)
        self.assertNotEqual(self.carrinho(self.fala("camisa azul"))["SKU-1"], 3)

    def test_o_numero_e_o_artigo_no_mesmo_lote(self) -> None:
        for lote in (("afinal são 3", "da camisa azul"), ("camisa azul", "afinal são 3")):
            with self.subTest(lote):
                self._dois_artigos()
                self.assertEqual(self.carrinho(self.fala(*lote))["SKU-1"], 3)
                self.assertNotIn("outra vez", self.texto)

    def test_com_outro_artigo_a_vista_o_numero_e_dele(self) -> None:
        for dito in ("quero só 2", "afinal quero 2", "quero 2 por favor", "são 2"):
            with self.subTest(dito):
                self.ir_ate(p.POR_CONFIRMAR)
                self.fala("tem perfume rosa?")
                carrinho = self.carrinho(self.fala(dito))
                self.assertEqual(carrinho.pop("SKU-1"), 1)
                self.assertEqual(list(carrinho.values()), [2])

    def test_a_frente_de_uma_lista_e_a_posicao(self) -> None:
        for dito in ("2 por favor", "a 2 por favor", "prefiro a 2"):
            for ponto in (p.PONTO_DE_LEVANTAMENTO, p.BAIRRO):
                with self.subTest(dito=dito, ponto=ponto):
                    self.ir_ate(ponto)
                    final = self.fala(dito)
                    self.assertEqual(self.carrinho(final), {"SKU-1": 1})
                    self.assertNotEqual(self.ponto(final), ponto)

    def test_sao_dois_a_frente_de_uma_lista_e_a_quantidade(self) -> None:
        for ponto in (p.PONTO_DE_LEVANTAMENTO, p.BAIRRO, p.ZONA):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                final = self.fala("afinal são 2")
                self.assertEqual((self.carrinho(final), self.ponto(final)), ({"SKU-1": 2}, ponto))

    def test_dois_numeros_perguntam_se(self) -> None:
        for dito in ("são 2 ou 3", "em vez de 1 quero 4"):
            with self.subTest(dito):
                self.ir_ate(p.POR_CONFIRMAR)
                self.assertEqual(self.carrinho(self.fala(dito)), {"SKU-1": 1})
                self.assertIn("Quantas unidades", self.texto)


class TestALeitura(unittest.TestCase):
    def test_o_que_corrige(self) -> None:
        for dito, valor in (
            ("afinal são 3", 3), ("são 3", 3), ("quero antes 3", 3), ("muda para 3", 3), ("põe três", 3), ("só 2 unidades", 2),
            ("não, são 3", 3), ("não é 1, são 3", 3), ("afinal são 3, obrigado", 3), ("afinal vão ser 3", 3), ("na verdade são 3", 3),
            ("enganei-me, são 3", 3), ("aumenta para 3", 3), ("afinal são 3 pares", 3), ("afinal quero 2", 2), ("quero só 2", 2),
            ("afinal é só uma", 1), ("desculpa, são vinte e cinco", 25),
        ):
            lida = corrige_a_quantidade(dito)
            self.assertIsNotNone(lida, dito)
            self.assertEqual(lida.valor, valor, dito)  # type: ignore[union-attr]
        self.assertEqual(corrige_a_quantidade("são 2 ou 3"), POR_PERGUNTAR)
        self.assertEqual(corrige_a_quantidade("afinal são 0"), POR_PERGUNTAR)
        self.assertEqual(corrige_a_quantidade("afinal são 20000"), ACIMA_DO_MAXIMO)
        self.assertEqual(corrige_a_quantidade("muda para 42"), POR_PERGUNTAR, "pode ser o tamanho")

    def test_o_que_nao_corrige(self) -> None:
        for dito in (
            "3", "quero 3", "mais 3", "não são 3", "são 3?", "são 3 horas", "afinal são 3 pessoas", "muda para a rua 3",
            "a 2 por favor", "2 por favor", "quero 2 por favor", "prefiro a 2", "afinal a 2", "faz a 8000", "deixa em 8 mil", "passa às 3",
            "fica para as 3", "faz 10 mil", "troca para 42", "afinal é 923 456 789", "são 923456789", "afinal quero um vestido", "afinal não quero", "são 5000 kz", "muda o nome", "casa 3", "só um momento",
        ):
            self.assertIsNone(corrige_a_quantidade(dito), dito)


    def test_nao_e_um_dado_do_cliente(self) -> None:
        """O `turno.py` tira da janela o que estas duas leituras tomam por um dado, e o grafo ja nao o via."""
        for dito in ("afinal são 3", "são três", "afinal são três", "muda para duas"):
            self.assertEqual(ler_da_entrega(dito).tipo, FORA, dito)
            self.assertIsNone(ler_resposta("nome", dito), dito)


class TestAndaAProcura(unittest.TestCase):
    def test_e_o_mesmo_que_procurar(self) -> None:
        for dito in (
            "ando atrás de uns fones", "estou à procura de fones", "tou a procura duns fones", "ando a procurar uns fones",
            "ando a ver se encontro uns fones",
        ):
            with self.subTest(dito):
                self.assertEqual(intencao_por_regras(dito), "produto")
                self.assertFalse(regra_incerta(dito, "produto"))
                self.assertEqual(usos.ler(_query_de(dito)).tipos, usos.ler("quanto custam os fones").tipos)

    def test_o_que_fala_de_outra_coisa_fica_como_estava(self) -> None:
        for dito in ("ando atrás do meu pedido", "estou atrás de vocês desde ontem", "fica atrás de uma farmácia", "estou a procurar o pedido",
            "estou à procura de um colega", "ando à procura de uma pessoa para me atender", "ando a procurar quem me ajude",
            "ando atrás de uma resposta vossa", "estou à procura duma encomenda que fiz", "estou à procura de trabalho"):
            self.assertEqual(sem_o_rodeio(dito), dito)
        self.assertEqual(intencao_por_regras("ando atrás do meu pedido"), "encomenda")


class TestAteQuandoPago(NosEcras):
    def _por_pagar(self, **mais: Any) -> None:
        self.ir_ate(p.POR_PAGAR)
        self.encomendas.lidas = tuple(replace(e, **{"pagamento": pagamento(ppc.EM_PROCESSAMENTO), **mais}) for e in self.encomendas.lidas)

    def test_diz_o_prazo(self) -> None:
        for dito in ("até quando posso pagar?", "quando tenho de pagar?", "até que horas posso pagar?", "qual é o prazo para pagar?"):
            with self.subTest(dito):
                self._por_pagar()
                self.fala(dito)
                self.assertIn("Pode pagar até: 01/01/2099 às 01h00", self.texto)

    def test_sem_se_saber_ou_ja_passado_nao_se_diz(self) -> None:
        passado = replace(pagamento(ppc.EM_PROCESSAMENTO), tentar_ate="2020-01-01T00:00:00+00:00")
        for mais in ({"pagamento": None}, {"pagamento": passado}, {"entrega": "em_transito"}):
            with self.subTest(mais):
                self._por_pagar(**mais)
                self.fala("até quando posso pagar?")
                self.assertNotIn("Pode pagar até", self.texto)


if __name__ == "__main__":
    unittest.main()
