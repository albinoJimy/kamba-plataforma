"""A lista de usos e quem a le (KAM-415). Sem base: a consulta tem os ensaios dela em `db/tests_produtos`."""

from __future__ import annotations

import doctest
import sys
import unittest
from pathlib import Path

from kamba_core.idx import usos
from kamba_core.idx.normalizacao import passo_1
from kamba_core.idx.usos_dados import DADOS

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))

from eval_search import dataset, descricoes  # noqa: E402


class TestLista(unittest.TestCase):
    def test_os_exemplos_do_modulo(self) -> None:
        falhas, corridos = doctest.testmod(usos)
        self.assertEqual(falhas, 0)
        self.assertGreater(corridos, 0)

    def test_cada_linha_se_le(self) -> None:
        for quem, (nomes, usos_escritos, fora) in DADOS.items():
            with self.subTest(tipo=quem):
                self.assertTrue(nomes.strip())
                for lista in (nomes, usos_escritos, fora):
                    self.assertNotRegex(lista, r";\s*;", "ha um item vazio")
                for uso in usos._tipos()[quem].usos:
                    self.assertTrue(uso.grupos, "um uso so com o que nao pode estar casa com tudo")
                for nome in nomes.split(";"):
                    self.assertTrue(passo_1(nome), nome)

    def test_cada_nome_da_lista_le_se_num_artigo(self) -> None:
        """Um nome que outro mais curto ou uma exclusao tapasse nunca servia."""
        for quem, (nomes, _, _) in DADOS.items():
            for nome in nomes.split(";"):
                with self.subTest(tipo=quem, nome=nome.strip()):
                    self.assertIn(quem, usos.tipos_do_artigo(nome))


class TestArtigo(unittest.TestCase):
    def test_o_que_o_artigo_e_e_nao_aquilo_para_que_serve(self) -> None:
        for nome, tipo in (
            ("Frigorífico Samsung 250L", "frigorifico"),
            ("Capa para telemóvel Samsung", "capa-telemovel"),
            ("Pasta de dentes Colgate", "pasta-dentes"),
            ("Mini frigorífico", "frigorifico"),
            ("Kit 3 panelas inox", "panela"),
            ("Leite condensado 397 g", "leite-condensado"),
        ):
            with self.subTest(nome=nome):
                self.assertIn(tipo, usos.tipos_do_artigo(nome))
        for nome, tipo in (
            ("Capa para telemóvel Samsung", "telemovel"),
            ("Tampa de panela", "panela"),
            ("Ventoinha para computador", "computador"),
            ("Leite corporal", "leite"),
            ("Comando TV universal", "televisor"),
        ):
            with self.subTest(nome=nome, nao_e=tipo):
                self.assertNotIn(tipo, usos.tipos_do_artigo(nome))


class TestMensagem(unittest.TestCase):
    def test_o_que_nao_e_pedido_de_um_artigo_nao_se_le(self) -> None:
        for texto in ("quero esse", "sim", "2", "obrigado", "quero mais", "", "👍", "quanto custa?"):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).tipos, ())

    def test_o_que_o_cliente_recusa_nao_se_oferece(self) -> None:
        leitura = usos.ler("tem alguma coisa para adoçar o café que não seja açúcar?")
        self.assertNotIn("acucar", leitura.tipos)

    def test_o_nome_de_outra_coisa_nao_e_o_do_artigo(self) -> None:
        self.assertNotIn("leite", usos.ler("leite de coco").tipos)
        self.assertIn("meias", usos.ler("umas meias pretas").tipos)

    def test_qual_so_quando_diz_qual(self) -> None:
        for texto, qual in (
            ("feijão preto", "preto"), ("capa para iphone", "iphone"), ("vinho para o jantar", None),
            ("tinta brnca", None), ("frigorífico até 200 mil", None), ("camisa", None),
        ):
            with self.subTest(texto=texto):
                self.assertEqual(usos.ler(texto).qual, qual)


class TestConjuntos(unittest.TestCase):
    """Os pisos sao os numeros de hoje, menos dois: seguram a lista quando alguem a rever, e nao dizem que ela acerta."""

    def _contar(self, catalogos, perguntas) -> dict[str, tuple[int, int]]:
        conta: dict[str, tuple[int, int]] = {}
        for q in perguntas:
            pedidos = set(usos.ler(q.texto).tipos)
            achados = {ref for ref, nome in catalogos[q.catalogo].items() if pedidos & set(usos.tipos_do_artigo(nome))}
            certos, errados = conta.get(q.grupo, (0, 0))
            conta[q.grupo] = (certos + bool(achados & set(q.certos)), errados + bool(achados and not q.certos))
        return conta

    def test_os_tres_conjuntos(self) -> None:
        minhas = descricoes.ler()
        catalogos = {c: {str(p["sku"]): str(p["nome"]) for p in dataset.ler_catalogo(c)} for c in {q.catalogo for q in minhas}}
        for nome, (loja, perguntas), pisos in (
            ("proprias", (catalogos, minhas), PISOS[0]),
            ("cegas-1", descricoes.cegas(1), PISOS[1]),
            ("cegas-2", descricoes.cegas(2), PISOS[2]),
        ):
            conta = self._contar(loja, perguntas)
            with self.subTest(conjunto=nome, conta=conta):
                self.assertGreaterEqual(conta[descricoes.DESCRICAO][0], pisos[0])
                self.assertGreaterEqual(conta[descricoes.REGIONAL][0], pisos[1])
                self.assertLessEqual(conta[descricoes.NAO_HA][1], pisos[2])


#: (descricoes certas no minimo, nomes regionais certos no minimo, artigos que nao ha mostrados no maximo).
PISOS = ((64, 24, 4), (66, 28, 16), (68, 25, 11))


if __name__ == "__main__":
    unittest.main()
