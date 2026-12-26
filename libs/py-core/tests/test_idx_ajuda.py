"""KAM-387: o que numa frase se le como a referencia de um artigo. As consultas ensaiam-se contra a
base, em `db/tests_produtos/test_ajuda.py`."""

from __future__ import annotations

import unittest

from kamba_core.idx.ajuda import referencias, so_uma_referencia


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


if __name__ == "__main__":
    unittest.main()
