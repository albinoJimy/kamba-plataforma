"""Os filtros tirados do pedido do cliente (KAM-386): so funcoes puras.

O que so a base prova (aplicar, largar o que esvazia, o isolamento) esta em
`db/tests_produtos/test_indice.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_RAIZ = Path(__file__).resolve().parents[3]
if str(_RAIZ / "libs" / "py-core" / "src") not in sys.path:
    sys.path.insert(0, str(_RAIZ / "libs" / "py-core" / "src"))

from kamba_core.idx.filtros import (  # noqa: E402
    Conhecidos,
    Filtros,
    extrair,
    normalizar_ficha,
    tsquery,
)
from kamba_core.idx.normalizacao import Lexico, Vocabulario, normalizar  # noqa: E402

LOJA = Conhecidos.de_valores(
    [
        ("marca", "samsung"), ("marca", "lg"), ("marca", "royal canin"),
        ("categoria", "electronica"), ("categoria", "moda"),
        ("caracteristica", "cor:branco"), ("caracteristica", "cor:azul escuro"), ("caracteristica", "cor:azul"),
        ("caracteristica", "tamanho:42"), ("caracteristica", "wifi:sim"), ("caracteristica", "bluetooth:nao"),
        ("caracteristica", "uso:para"), ("caracteristica", "saudacao:bom dia"),
    ]
)
PALAVRAS = Vocabulario.de_frequencias(
    {p: 1 for p in (
        "frigorifico samsung lg royal canin racao camisa branco azul escuro tamanho 42 wifi electronica moda sabao"
    ).split()}
)


def do_pedido(texto: str, loja: Conhecidos = LOJA) -> tuple[Filtros, tuple[str, ...]]:
    return extrair(normalizar(texto, None, "texto", lexico=Lexico(None), vocabulario=PALAVRAS), loja, PALAVRAS)


class TestExtrair(unittest.TestCase):
    def test_o_exemplo_do_ticket(self) -> None:
        filtros, produto = do_pedido("Frigorífico Samsung até 500 mil")
        self.assertEqual(filtros, Filtros(marcas=("samsung",), max_preco_minor=50_000_000))
        self.assertEqual(produto, ("frigorifico",))

    def test_o_que_cada_pedido_filtra(self) -> None:
        casos = {
            # Duas marcas bastam uma; a de duas palavras le-se inteira.
            "frigorifico samsung ou lg": Filtros(marcas=("samsung", "lg")),
            "racao royal canin": Filtros(marcas=("royal canin",)),
            # O plural e o feminino acham o valor, e a frase mais comprida ganha.
            "camisas brancas": Filtros(caracteristicas=(("branco",),)),
            "camisa azul escura": Filtros(caracteristicas=(("azul escuro",),)),
            # Da mesma caracteristica basta uma, de duas exigem-se as duas.
            "camisa azul ou branca": Filtros(caracteristicas=(("azul", "branco"),)),
            "camisa azul tamanho 42": Filtros(caracteristicas=(("tamanho 42",), ("azul",))),
            # «Sim» procura-se pelo nome; «nao» nunca.
            "com wifi": Filtros(caracteristicas=(("wifi",),)),
            "com bluetooth": Filtros(),
            # Uma palavra de conversa ou vazia nunca filtra, escreva a loja o que escrever.
            "bom dia, camisa para mim": Filtros(),
            "que roupa tem?": Filtros(categoria="moda"),
            # Com o produto dito, a categoria e so uma palavra: «sabao para roupa» e sabao.
            "sabao para roupa": Filtros(),
            # A loja nao tem produtos desta.
            "tem comida?": Filtros(),
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(do_pedido(texto)[0], esperado)

    def test_o_que_a_loja_nao_tem_nao_e_filtro(self) -> None:
        self.assertEqual(do_pedido("frigorifico samsung azul", Conhecidos())[0], Filtros())

    def test_o_produto_so_leva_palavras_que_a_loja_conhece(self) -> None:
        self.assertEqual(do_pedido("quero comprar uma camisa azul")[1], ("camisa",))


class TestFicha(unittest.TestCase):
    def test_a_marca_sai_das_caracteristicas(self) -> None:
        ficha = normalizar_ficha("", ["Marca: Samsung", "Marca: LG", "Cor: Azul"], Lexico(None))
        self.assertEqual((ficha.marca, ficha.caracteristicas, ficha.descr_norm), ("samsung", ("cor:azul",), "azul"))

    def test_o_que_se_procura_de_cada_valor(self) -> None:
        linhas = ["Tamanho: M", "Peso: 2,5", "Wi-Fi: Sim", "Bluetooth: Não", "Memória: 8 GB"]
        self.assertEqual(
            normalizar_ficha(None, linhas, Lexico(None)).descr_norm, "tamanho m peso 2.5 wi fi 8 gb"
        )


class TestTsquery(unittest.TestCase):
    def test_a_sintaxe_do_postgres_nunca_vem_do_texto(self) -> None:
        self.assertEqual(tsquery(["a' | !b:*", "&"], "A"), "('a':A <-> 'b':A)")
        self.assertIsNone(tsquery(["&", ""]))


if __name__ == "__main__":
    unittest.main()
