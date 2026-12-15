"""KAM-333 (1A): a primitiva `id_estavel` do padrão P1."""

from __future__ import annotations

import hashlib
import unittest

from kamba_core.id_estavel import id_estavel


class TestIdEstavel(unittest.TestCase):
    def test_a_forma_e_sha256_de_dominio_e_semente(self) -> None:
        esperado = hashlib.sha256(b"handoff:t:c:wamid.1").hexdigest()
        self.assertEqual(id_estavel("handoff", "t:c:wamid.1"), esperado)

    def test_a_mesma_semente_da_o_mesmo_id(self) -> None:
        self.assertEqual(id_estavel("handoff", "m1"), id_estavel("handoff", "m1"))

    def test_semente_ou_dominio_diferente_da_id_diferente(self) -> None:
        self.assertNotEqual(id_estavel("handoff", "m1"), id_estavel("handoff", "m2"))
        self.assertNotEqual(id_estavel("handoff", "m1"), id_estavel("draft", "m1"))

    def test_recusa_contador_vazio_e_dominio_com_separador(self) -> None:
        for dominio, semente in (("handoff", 0), ("handoff", ""), ("", "m1"), ("a:b", "m1")):
            with self.subTest(dominio=dominio, semente=semente):
                with self.assertRaises(ValueError):
                    id_estavel(dominio, semente)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
