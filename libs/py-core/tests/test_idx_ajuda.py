"""KAM-387: o que numa frase se le como a referencia de um artigo. As consultas ensaiam-se contra a
base, em `db/tests_produtos/test_ajuda.py`."""

from __future__ import annotations

import unittest

from kamba_core.idx.ajuda import codigos_de_barras, juntar_codigos, referencias, so_uma_referencia


class TestReferencias(unittest.TestCase):
    def test_o_que_e_uma_referencia(self) -> None:
        for texto, esperado in {
            "CAM-001": ("cam-001",),
            "quanto custa a NK270az?": ("nk270az",),
            "tem a cam-001 e a cam-002?": ("cam-001", "cam-002"),
            "ref. 12345": ("12345",),
            "referência n.º 88-12": ("88-12",),
            "código: azul": ("azul",),
            "4006381333931": ("4006381333931",),
            "stg-cabo": ("stg-cabo",),
            "a referência é cam-001": ("cam-001",),
        }.items():
            with self.subTest(texto=texto):
                self.assertEqual(referencias(texto), esperado)

    def test_o_que_nao_e(self) -> None:
        for texto in (
            "", "quero uma t-shirt azul", "camisa até 5000 kz", "2 camisas", "iphone 15", "tamanho 42",
            "tem pão?", "923 456 789", "a referência do pagamento",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(referencias(texto), ())

    def test_a_mensagem_que_e_so_uma(self) -> None:
        for texto in ("CAM-001", " cam-001. ", "ref. stg-cabo", "referência: 88-12", "código 12345", "NK270az?", "stg-cabo", "923456789"):
            with self.subTest(texto=texto):
                self.assertTrue(so_uma_referencia(texto))
        for texto in (
            "", "arroz", "a referência multicaixa", "2 camisas",
            "quero a cam-001", "cam-001\ncam-002", "ref",
        ):
            with self.subTest(texto=texto):
                self.assertFalse(so_uma_referencia(texto))

    def test_uma_mensagem_comprida_nao_faz_uma_consulta_comprida(self) -> None:
        self.assertEqual(len(referencias(" ".join(f"ref-{n}" for n in range(100)))), 5)


class TestCodigosDeBarras(unittest.TestCase):
    """KAM-385. O algarismo de controlo e o do GTIN: «4006381333931» e o exemplo de um codigo impresso."""

    def test_os_que_a_frase_diz(self) -> None:
        for texto, esperado in {
            "4006381333931": ("04006381333931",),
            "tem o 4 006381 333931?": ("04006381333931",),
            "quero 2 do 4006381333931": ("04006381333931",),
            "2 4006381333931": ("04006381333931",),
            "4006381-333931": ("04006381333931",),
            "036000291452": ("00036000291452",),
            "0036000291452": ("00036000291452",),
            "96385074": ("00000096385074",),
            "10614141000415": ("10614141000415",),
        }.items():
            with self.subTest(texto=texto):
                self.assertEqual(codigos_de_barras(texto), esperado)

    def test_os_que_nao_sao(self) -> None:
        for texto in (
            "", "camisa azul", "4006381333930", "0000000000000", "923456789", "+244923456789", "+4006381333931",
            "400638133393100000", "5000 kz", "400\n6381333931",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(codigos_de_barras(texto), ())

    def test_escrito_as_partes_junta_se_e_o_resto_fica(self) -> None:
        for texto, esperado in {
            "quero 4 006381 333931 já": "quero 4006381333931 já",
            "2 4 006381 333931": "2 4006381333931",
            "quero 2 camisas": "quero 2 camisas",
            "9638 5074": "9638 5074",
        }.items():
            with self.subTest(texto=texto):
                self.assertEqual(juntar_codigos(texto), esperado)


if __name__ == "__main__":
    unittest.main()
