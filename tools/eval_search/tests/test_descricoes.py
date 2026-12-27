"""Os conjuntos de perguntas por descricao (KAM-415): sem dados pessoais, e com respostas que a loja tem."""

from __future__ import annotations

import unittest

from eval_search import dataset, descricoes


class TestCegas(unittest.TestCase):
    def test_cada_conjunto_esta_inteiro_e_sem_dados_pessoais(self) -> None:
        ficheiros = sorted((dataset.DADOS.parent / "descricoes").glob("*.json"))
        self.assertEqual([f.name for f in ficheiros], ["cegas-1.json", "cegas-2.json", "cegas-3.json"])
        for numero, ficheiro in enumerate(ficheiros, 1):
            with self.subTest(ficheiro=ficheiro.name):
                self.assertEqual(dataset.pii_em(ficheiro.read_text(encoding="utf-8")), [])
                lojas, perguntas = descricoes.cegas(numero)
                self.assertTrue(perguntas)
                for pergunta in perguntas:
                    self.assertLessEqual(set(pergunta.certos), set(lojas[pergunta.catalogo]), pergunta.texto)
                    if pergunta.grupo == descricoes.NAO_HA:
                        self.assertFalse(pergunta.certos, pergunta.texto)


if __name__ == "__main__":
    unittest.main()
