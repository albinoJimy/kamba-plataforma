"""Os filtros tirados do pedido do cliente (KAM-386): so funcoes puras.

O que so a base prova (aplicar, largar o que esvazia, o isolamento) esta em
`db/tests_produtos/test_filtros.py`.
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
    Produto,
    enumeradas,
    extrair,
    negadas,
    normalizar_ficha,
    tsquery,
)
from kamba_core.idx.normalizacao import Lexico, Vocabulario, normalizar  # noqa: E402

LOJA = Conhecidos.de_valores(
    [
        ("marca", "samsung"), ("marca", "lg"), ("marca", "royal canin"),
        ("categoria", "electronica"), ("categoria", "moda"), ("categoria", "material_construcao"),
        ("caracteristica", "cor:branco"), ("caracteristica", "cor:azul escuro"), ("caracteristica", "cor:azul"),
        ("caracteristica", "tamanho:42"), ("caracteristica", "wifi:sim"), ("caracteristica", "bluetooth:nao"),
        ("caracteristica", "uso:para"), ("caracteristica", "saudacao:bom dia"),
        ("caracteristica", "tamanho:44"), ("caracteristica", "tamanho:m"), ("caracteristica", "lactose:nao"),
        ("caracteristica", "entrega:sim"), ("marca", "para"), ("caracteristica", "pulseira:preto"),
        ("caracteristica", "cor:preto"),
        ("nome", "frigorifico"), ("nome", "camisa"), ("nome", "leite"), ("nome", "racao"), ("nome", "iphone"),
        ("nome", "15"), ("nome", "caixa"), ("nome", "sabao"),
    ],
    frozenset({"para", "de"}),
)
PALAVRAS = Vocabulario.de_frequencias(
    {p: 1 for p in (
        "frigorifico samsung lg royal canin racao camisa branco azul escuro tamanho 42 44 m wifi electronica moda sabao "
        "preto leite iphone 15 caixa casa entrega lactose computador escritorio"
    ).split()}
)


def do_pedido(texto: str, loja: Conhecidos = LOJA) -> tuple[Filtros, Produto]:
    pergunta = normalizar(texto, None, "texto", lexico=Lexico(None), vocabulario=PALAVRAS)
    return extrair(pergunta, loja, PALAVRAS, negadas(texto))


class TestTipo(unittest.TestCase):
    """KAM-668: o tipo que a loja escreveu, e a palavra do pedido que o nomeia."""

    PALAVRAS = "computadores desktop portateis mala portatil impressoras hp discos externos internos rato kit".split()
    TIPOS = ("computadores desktop", "portateis", "impressoras", "discos externos", "discos internos", "teclados e ratos")

    def pedir(self, texto: str) -> Produto:
        loja = Conhecidos.de_valores(
            [*(("nome", p) for p in self.PALAVRAS), *(("caracteristica", f"tipo de produto:{t}") for t in self.TIPOS),
             ("marca", "samsung")], frozenset({"e"}))
        vocabulario = Vocabulario.de_frequencias({p: 1 for p in (*self.PALAVRAS, "samsung")})
        pergunta = normalizar(texto, None, "texto", lexico=Lexico(None), vocabulario=vocabulario)
        return extrair(pergunta, loja, vocabulario, negadas(texto), enumeradas(texto))[1]

    def test_so_a_primeira_palavra_nomeia_o_tipo(self) -> None:
        for texto, tipos, e_mais in (
            ("tem portátil?", ("portateis",), ()),
            ("quero comprar um portátil", ("portateis",), ()),
            ("que portáteis têm?", ("portateis",), ()),
            ("computador", ("computadores desktop",), ()),
            ("computador portátil", ("portateis",), ()),
            ("impressora hp", ("impressoras",), ("hp",)),
            ("impressora samsung", ("impressoras",), ()),
            ("samsung portátil", ("portateis",), ()),
            ("disco", ("discos externos", "discos internos"), ()),
            ("disco externo", ("discos externos",), ()),
            ("rato para portátil", ("teclados e ratos",), ()),
            ("mano, vocês têm portátil?", ("portateis",), ()),
            ("portátil e impressora", ("impressoras", "portateis"), ()),
            ("impressoras e portáteis para mala", ("impressoras", "portateis"), ()),
            ("mala para portátil", (), ()),
            ("carregador portátil", (), ()),
            ("um tablet", (), ()),
            ("que não seja portátil", (), ()),
        ):
            with self.subTest(texto):
                produto = self.pedir(texto)
                self.assertEqual(produto.tipos, tuple(f"tipo de produto:{t}" for t in tipos))
                self.assertEqual(produto.e_mais, e_mais)

    def test_sem_tipos_na_loja_nada_muda(self) -> None:
        produto = do_pedido("frigorífico para casa")[1]
        self.assertEqual((produto.palavras, produto.tipos, produto.e_mais), (("frigorifico",), (), ()))

    def test_o_tipo_fica_inteiro_e_fora_da_descricao(self) -> None:
        ficha = normalizar_ficha("Boa.", ["tipo de produto: Teclados e ratos", "Tipo: Basmati"], Lexico(None))
        self.assertEqual(ficha.tipo, "Teclados e ratos")
        self.assertEqual(ficha.caracteristicas, ("tipo de produto:teclados e ratos", "tipo:basmati"))
        self.assertEqual(ficha.descr_norm, "boa basmati")


class TestExtrair(unittest.TestCase):
    def test_o_exemplo_do_ticket(self) -> None:
        filtros, produto = do_pedido("Frigorífico Samsung até 500 mil")
        self.assertEqual(filtros, Filtros(marcas=("samsung",), max_preco_minor=50_000_000))
        self.assertEqual((produto.palavras, produto.no_nome), (("frigorifico",), True))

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
            "camisa azul tamanho 42": Filtros(caracteristicas=(("azul",), ("tamanho 42",))),
            # O tamanho dito so com o numero, tenha-o a loja ou nao; a quantidade vem antes do produto.
            "camisa azul 42": Filtros(caracteristicas=(("azul",), ("tamanho 42",))),
            "camisa 47": Filtros(caracteristicas=(("tamanho 47",),)),
            "camisa m": Filtros(caracteristicas=(("tamanho m",),)),
            "camisa 300": Filtros(),
            "42 camisas": Filtros(),
            "iphone 15": Filtros(),
            # «Preto» esta em dois nomes: so um «ou» o junta a outra cor.
            "camisa preta ou azul": Filtros(caracteristicas=(("preto", "azul"),)),
            "camisa azuis": Filtros(caracteristicas=(("azul",),)),
            # As recusas.
            "frigorifico que nao seja samsung nem lg": Filtros(sem_marcas=("samsung", "lg")),
            "nao, samsung": Filtros(marcas=("samsung",)),
            "leite sem lactose": Filtros(com_nao=("lactose:nao",)),
            "camisa sem ser azul": Filtros(sem_caracteristicas=("azul",)),
            # Como a loja serve nao e o que o artigo e.
            "camisa com entrega": Filtros(),
            # «Sim» procura-se pelo nome; «nao» nunca.
            "com wifi": Filtros(caracteristicas=(("wifi",),)),
            "com bluetooth": Filtros(),
            # Uma palavra de conversa ou vazia nunca filtra, escreva a loja o que escrever.
            "bom dia, camisa para mim": Filtros(),
            "que roupa tem?": Filtros(categoria="moda"),
            "tem material de construção?": Filtros(categoria="material_construcao"),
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
        self.assertEqual(do_pedido("quero comprar uma camisa azul")[1].palavras, ("camisa",))

    def test_o_nome_manda_sobre_a_descricao(self) -> None:
        casos = {
            "frigorifico para casa": (("frigorifico",), True, False),
            "computador para escritorio": (("computador", "escritorio"), False, False),
            # «Caixa» e conversa, salvo numa loja que as vende.
            "quero comprar uma caixa": (("caixa",), True, False),
            "quero comprar esse": ((), False, False),
            "geladeira samsung": ((), False, True),
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                produto = do_pedido(texto)[1]
                self.assertEqual((produto.palavras, produto.no_nome, produto.desconhecido), esperado)

    def test_a_conversa_nao_se_procura(self) -> None:
        self.assertEqual(do_pedido("quero comprar uma geladeira")[1].termos, ("geladeira",))


class TestFicha(unittest.TestCase):
    def test_a_marca_sai_das_caracteristicas(self) -> None:
        ficha = normalizar_ficha("", ["Marca: Samsung", "Marca: LG", "Cor: Azul"], Lexico(None))
        self.assertEqual((ficha.marca, ficha.caracteristicas, ficha.descr_norm), ("samsung", ("cor:azul",), "azul"))

    def test_o_que_se_procura_de_cada_valor(self) -> None:
        linhas = ["Tamanho: M", "Peso: 2,5", "Wi-Fi: Sim", "Bluetooth: Não", "Memória: 8 GB"]
        self.assertEqual(
            normalizar_ficha(None, linhas, Lexico(None)).descr_norm, "tamanho m peso 2.5 wi fi 8 gb"
        )


    def test_cada_valor_de_uma_lista_conta(self) -> None:
        linhas = ["Tamanho: S, M, L", "Cor: Verde e vermelho", "Ecrã: 6,5", "Rede: 4G/5G"]
        self.assertEqual(
            normalizar_ficha(None, linhas, Lexico(None)).caracteristicas,
            ("tamanho:s", "tamanho:m", "tamanho:l", "cor:verde", "cor:vermelho", "ecra:6.5", "rede:4g", "rede:5g"),
        )


class TestTsquery(unittest.TestCase):
    def test_a_sintaxe_do_postgres_nunca_vem_do_texto(self) -> None:
        self.assertEqual(tsquery(["a' | !b:*", "&"], "A"), "('a':A <-> 'b':A)")
        self.assertIsNone(tsquery(["&", ""]))


if __name__ == "__main__":
    unittest.main()
