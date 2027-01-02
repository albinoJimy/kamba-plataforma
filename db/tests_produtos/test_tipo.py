"""O tipo que a loja escreve no produto, contra um PostgreSQL real (KAM-668).

Uma loja de informatica com os nomes so de marca e modelo: da ficha ao que o `search_catalog` devolve. O
que se le de cada frase, sem base, esta em `libs/py-core/tests/test_idx_filtros.py`.
"""

from __future__ import annotations

import unittest
from typing import Any

from tests_produtos.test_ajuda import ComLoja

from kamba_core.idx import descricao  # noqa: E402 — o `test_indice` poe o caminho

#: (sku, nome, tipo). Os tres ultimos ficam sem tipo, como os da loja antes do KAM-668.
LOJA = (
    ("pavilion", "HP Pavilion 15", "Portáteis"),
    ("thinkpad", "Lenovo ThinkPad E14", "Portáteis"),
    ("macbook", "Apple MacBook Air M2", "Portáteis"),
    ("optiplex", "Dell OptiPlex 7020", "Computadores desktop"),
    ("laserjet", "HP LaserJet Pro M404", "Impressoras e scanners"),
    ("ecotank", "Epson EcoTank L3250", "Impressoras e scanners"),
    ("rato-hp", "Rato HP 150", "Teclados e ratos"),
    ("k120", "Teclado Logitech K120", "Teclados e ratos"),
    ("m185", "Logitech M185", "Teclados e ratos"),
    ("mala", "Mala para portátil", "Acessórios"),
    ("cabo", "Cabo USB-C", None),
    ("carregador", "Carregador de parede", None),
    ("acer", "Portátil Acer Aspire", None),
)


class TestTipo(ComLoja):
    def informatica(self, com_tipo: bool = True) -> None:
        for sku, nome, tipo in LOJA:
            linhas = [f"Tipo de produto: {tipo}"] if tipo and com_tipo else []
            self.produto(sku, nome, 30_000, *linhas, categoria="electronica")
            self.stock(sku, 5)

    def completa(self, texto: str) -> Any:
        procura = self.procurar(texto, esgotados_no_fim=True, pagina=True, limite=15)
        return descricao.completar(self.conexao, self.loja, texto, procura, tecto_ms=2_000, limite=15)

    def achados(self, texto: str) -> list[str]:
        return sorted(linha["sku"] for linha, _ in self.completa(texto).linhas)

    def test_o_tipo_acha_o_que_so_tem_marca_e_modelo(self) -> None:
        self.informatica()
        portateis = ["acer", "macbook", "pavilion", "thinkpad"]
        for texto, skus in (
            ("portátil", portateis),
            ("que portáteis têm?", portateis),
            ("quero comprar um portátil", portateis),
            ("tem computador portátil?", portateis),
            ("impressora", ["ecotank", "laserjet"]),
            ("impressora hp", ["laserjet"]),
            ("portátil hp", ["pavilion"]),
            ("computador", ["optiplex"]),
            # De um tipo que junta dois, o que o nome diz que e outra coisa nao serve.
            ("rato", ["m185", "rato-hp"]),
            ("Teclados e ratos", ["k120", "m185", "rato-hp"]),
            ("rato para portátil", ["m185", "rato-hp"]),
        ):
            with self.subTest(texto):
                procura = self.completa(texto)
                self.assertEqual(self.achados(texto), skus)
                self.assertFalse(procura.so_parecidos)
                self.assertEqual(procura.largados, ())

    def test_quem_so_disse_o_tipo_ainda_nao_escolheu(self) -> None:
        """A compra pergunta qual, em vez de levar o primeiro."""
        self.informatica()
        for texto, por_escolher in (("quero comprar um rato", True), ("quero comprar um rato hp", False), ("impressora", True),
                                    ("HP Pavilion 15", False), ("quero comprar a mala para portátil", False)):
            with self.subTest(texto):
                self.assertEqual(self.pedir(texto, com_filtros=True).get("por_escolher", False), por_escolher)

    def test_sem_o_tipo_nao_se_achavam(self) -> None:
        """O que a loja de ensaio fazia: nem impressoras, nem os portateis que so tem marca e modelo."""
        self.informatica(com_tipo=False)
        self.assertEqual(self.achados("impressora"), [])
        self.assertNotIn("pavilion", self.achados("portátil"))

    def test_quem_nomeia_outra_coisa_recebe_essa(self) -> None:
        self.informatica()
        for texto, sku in (("mala para portátil", "mala"), ("quero comprar a mala para portátil", "mala"), ("cabo usb-c", "cabo")):
            with self.subTest(texto):
                procura = self.completa(texto)
                # Chama-se assim: nao e um parecido, nem «nao encontrei nada com tudo o que pediu».
                self.assertEqual((procura.linhas[0][0]["sku"], procura.largados, procura.so_parecidos), (sku, (), False))
        # Falta-lhe a cor, ou e outra coisa: continua a ser um parecido.
        for texto in ("mala para portátil azul", "algo para portátil"):
            with self.subTest(texto):
                self.assertTrue(self.completa(texto).so_parecidos)
        self.assertEqual(self.completa("HP Pavilion 15").linhas[0][0]["sku"], "pavilion")
        for texto, sku in (("quero comprar o cabo", "cabo"), ("quero 2 carregadores", "carregador")):
            with self.subTest(texto):
                self.assertEqual(self.achados(texto), [sku])

    def test_o_que_o_tipo_nao_tem_mostra_se_como_parecido(self) -> None:
        self.informatica()
        procura = self.procurar("impressora lenovo")
        self.assertEqual(sorted(l["sku"] for l, _ in procura.linhas), ["ecotank", "laserjet"])
        self.assertEqual((procura.largados, procura.so_parecidos), (("caracteristicas",), True))

    def test_o_que_a_loja_vende_sao_os_tipos_dela(self) -> None:
        self.informatica()
        self.produto("3d", "Ender V3", 90_000, "Tipo de produto: Impressoras 3D", categoria="electronica")
        self.stock("3d", 2)
        todas = self.pedir("produtos", {"categorias": "todas"})["categorias"]
        # O cabo, o carregador, o Acer e a de algarismos no tipo contam pela categoria.
        self.assertEqual(todas, ("electronica", "tipo:Portáteis", "tipo:Teclados e ratos", "tipo:Impressoras e scanners",
                                 "tipo:Acessórios", "tipo:Computadores desktop"))
        self.stock("mala", 0)
        self.assertNotIn("tipo:Acessórios", self.pedir("produtos", {"categorias": "todas"})["categorias"])
        # Uma ficha que as regras de conteudos recusaram nao da um tipo a ninguem.
        self.semente.execute(
            "UPDATE platform.offer_terms SET ficha_recusada_at = now() WHERE tenant_id = %s AND sku = 'optiplex'", (self.loja,))
        self.reindexar("optiplex")
        self.assertNotIn("tipo:Computadores desktop", self.pedir("produtos", {"categorias": "todas"})["categorias"])
        self.assertEqual(self.pedir("x", {"categorias": "todas"}, tenant=self.tenant_em("ativo"))["categorias"], ())

    def test_o_mesmo_tipo_escrito_de_duas_maneiras_e_um(self) -> None:
        self.produto("a", "HP Um", 1_000, "Tipo de produto: Portáteis", categoria="electronica")
        self.produto("b", "HP Dois", 1_000, "TIPO DE PRODUTO: PORTATEIS", categoria="electronica")
        self.assertEqual(len(self.pedir("x", {"categorias": "todas"})["categorias"]), 1)
        self.assertEqual(self.achados("portátil"), ["a", "b"])

    def test_o_outro_nome_do_tipo_tambem_acha(self) -> None:
        """«Laptop» nao esta escrito em lado nenhum da loja."""
        self.informatica()
        self.assertLessEqual({"pavilion", "thinkpad"}, set(self.achados("laptop")))

    def montar(self, *artigos: tuple[str, str, str | None], categoria: str = "mercearia") -> None:
        for sku, nome, tipo in artigos:
            self.produto(sku, nome, 30_000, *([f"Tipo de produto: {tipo}"] if tipo else []), categoria=categoria)
            self.stock(sku, 5)

    def test_mercearia(self) -> None:
        self.montar(
            ("palma", "Óleo de palma 1 L", "Mercearia"),
            ("fula", "Fula 1 L", "Óleos"),
            ("omo", "Omo 1 kg", "Produtos de limpeza"),
            ("arroz", "Arroz Tio João 1 kg", "Arroz"),
            ("feijao", "Feijão catarino 1 kg", "Feijão"),
            ("leite", "Leite condensado Moça", "Doces"),
            ("nido", "Nido 400 g", "Leite"),
            ("coca", "Coca-Cola 33 cl", "Bebidas"),
            ("compal", "Compal de manga", "Bebidas sem álcool"),
        )
        for texto, skus in (
            # O tipo escrito nao esconde quem se chama o que o cliente pediu.
            ("óleo de palma", ["palma"]),
            ("óleo", ["fula", "palma"]),
            ("leite condensado", ["leite"]),
            ("arroz e feijão", ["arroz", "feijao"]),
            ("quero arroz, feijão", ["arroz", "feijao"]),
            # O que se toca na lista abre esse tipo, e so esse.
            ("Bebidas", ["coca"]),
            ("Bebidas sem álcool", ["compal"]),
            ("Produtos de limpeza", ["omo"]),
        ):
            with self.subTest(texto):
                procura = self.completa(texto)
                self.assertEqual(self.achados(texto), skus)
                self.assertFalse(procura.so_parecidos)
        self.assertNotIn("omo", self.achados("quero 2 produtos"))

    def test_moda(self) -> None:
        self.montar(
            ("bolsa", "Chanel Mini", "Bolsas"),
            ("cinto", "Levi's 90", "Cintos"),
            ("polo", "Camisa polo Lacoste", "Polos"),
            ("camisa", "Zara Slim", "Camisas"),
            ("longo", "Vestido longo azul", "Roupa de festa"),
            ("curto", "Mango Curto", "Vestidos"),
            ("blusa", "Blusa de seda", "Roupa de senhora"),
            ("tenis", "Nike Air", None),
            categoria="moda",
        )
        for texto, skus in (
            ("camisa polo", ["polo"]),
            ("vestido longo", ["longo"]),
            ("bolsa", ["bolsa"]),
        ):
            with self.subTest(texto):
                self.assertEqual(self.achados(texto), skus)
        # A categoria inteira nao e um tipo dela.
        self.assertIn("tenis", self.achados("que roupa tem?"))

    def test_restauracao(self) -> None:
        self.montar(
            ("calabresa", "Pizza calabresa", "Promoções da casa"),
            ("quatro", "Quatro queijos", "Pizzas"),
            ("choc", "Bolo de chocolate", "Sobremesas"),
            ("veludo", "Veludo vermelho", "Bolos"),
            ("bolas", "Duas de baunilha", "Bolas de gelado"),
            categoria="restauracao",
        )
        for texto, skus in (
            ("pizza calabresa", ["calabresa"]),
            ("bolo de chocolate", ["choc"]),
            ("bolo", ["choc", "veludo"]),
            ("pizza", ["calabresa", "quatro"]),
        ):
            with self.subTest(texto):
                self.assertEqual(self.achados(texto), skus)

    def test_o_que_se_diz_antes_do_artigo(self) -> None:
        self.informatica()
        portateis = ["acer", "macbook", "pavilion", "thinkpad"]
        for texto in ("mano tem portátil?", "vocês têm portátil?", "tens portátil", "boas, kota, portátil", "me mostra portátil",
                      "melhor portátil", "portátil novo"):
            with self.subTest(texto):
                self.assertEqual(self.achados(texto), portateis)
        self.assertEqual(self.achados("Rato HP 150"), ["rato-hp"])
        self.assertEqual(self.achados("melhor rato para portátil"), ["m185", "rato-hp"])


if __name__ == "__main__":
    unittest.main()
