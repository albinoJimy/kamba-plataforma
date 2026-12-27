"""KAM-387: o que numa frase se le como a referencia de um artigo. As consultas ensaiam-se contra a
base, em `db/tests_produtos/test_ajuda.py`."""

from __future__ import annotations

import unittest

from kamba_core.idx.ajuda import codigos_de_barras, marcar_codigos, referencias, so_uma_referencia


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

    def test_uma_data_um_valor_um_telefone_e_um_iban_nao_o_sao(self) -> None:
        dias = [f"{d:02}-{m:02}-2027" for m in range(1, 13) for d in range(1, 29)]
        telefones = [f"244{n}" for n in range(923456700, 923456800)] + [f"00244 923 456 {n}" for n in range(700, 800)]
        valores = [f"{n} 500 000" for n in range(10, 100)]
        ibans = [f"AO06 0040 0000 {n} 5678 1012 3" for n in range(1234, 1334)]
        for texto in dias + telefones + valores + ibans:
            self.assertEqual(codigos_de_barras(texto), (), texto)

    def test_a_quantidade_ao_lado_nao_entra_no_codigo(self) -> None:
        for n in range(1, 100):
            with self.subTest(n=n):
                for escrito in ("036000291452", "4006381333931"):
                    self.assertEqual(codigos_de_barras(f"{n} {escrito}"), (escrito.zfill(14),))

    def test_marcar_poe_uma_palavra_no_lugar_do_codigo(self) -> None:
        marca = "gtineaagdibdddjdb"
        for texto, esperado in {
            "quero 4 006381 333931 já": f"quero {marca} já",
            "2 4 006381 333931": f"2 {marca}",
            "2x4006381333931": f"2x {marca}",
            "4.006381.333931 x2": f"{marca} x2",
            "2 do 4006381333930": "2 do gtineaagdibdddjda",
            "quero 2 camisas": "quero 2 camisas",
            "quero esse por 12500000": "quero esse por 12500000",
        }.items():
            with self.subTest(texto=texto):
                self.assertEqual(" ".join(marcar_codigos(texto).split()), esperado)
                self.assertEqual(marcar_codigos(marcar_codigos(texto)), marcar_codigos(texto))


if __name__ == "__main__":
    unittest.main()
