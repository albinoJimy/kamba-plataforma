"""Os filtros do pedido contra um PostgreSQL real (KAM-386).

Do evento do catalogo ao que o `search_catalog` devolve: a ficha entra no indice pelo consumidor, e
o pedido do cliente filtra por ela. O que se le de cada frase, sem base, esta em
`libs/py-core/tests/test_idx_filtros.py`.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from tests_produtos.test_indice import ComIndice, _agr, _Cliente, _envelope, consumidor, pesquisa

from kamba_core.idx import lexico  # noqa: E402 — o `test_indice` poe o caminho

KZ = 100


class ComFicha(ComIndice):
    """Uma loja com produtos que levam ficha, e a pesquisa com os filtros ligados."""

    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("app")
        cliente = self.ligar("app")
        cliente.autocommit = True
        self.bd = _Cliente(cliente)
        self.loja = self.tenant_em("ativo")

    def produto(
        self, sku: str, nome: str, kz: int, *linhas: str, categoria: str | None = None, descricao: str | None = None,
        tenant: str | None = None, com_ficha: bool = True,
    ) -> None:
        tenant = tenant or self.loja
        self.criar_oferta(tenant, sku=sku, nome=nome, preco_minor=kz * KZ)
        self.semente.execute(
            "UPDATE platform.offer_terms SET categoria = %s, descricao = %s, caracteristicas = %s, "
            " ficha_origem = 'dono' WHERE tenant_id = %s AND sku = %s",
            (categoria, descricao, list(linhas), tenant, sku),
        )
        self.reindexar(sku, tenant, com_ficha=com_ficha)

    def reindexar(self, sku: str, tenant: str | None = None, *, com_ficha: bool = True) -> None:
        consumidor.consumir_evento(
            self.bd,
            _envelope(tenant or self.loja, "catalog.product_changed", {"sku": sku, "estado": "publicado"}),
            com_ficha=com_ficha,
        )

    def procurar(self, texto: str, tenant: str | None = None, **opcoes) -> pesquisa.Procura:
        opcoes = {"com_filtros": True, "cache": lexico.Cache(), **opcoes}
        return pesquisa.procurar(self.conexao, tenant or self.loja, texto, **opcoes)

    def skus(self, texto: str, **opcoes) -> tuple[list[str], tuple[str, ...]]:
        procura = self.procurar(texto, **opcoes)
        return sorted(linha["sku"] for linha, _ in procura.linhas), procura.largados


class TestFiltros(ComFicha):
    def electrodomesticos(self) -> None:
        electronica = {"categoria": "electronica"}
        # A marca do frigorifico so esta na ficha.
        self.produto("frio-sam", "Frigorífico 300 L", 450_000, "Marca: Samsung", "Cor: Branco", **electronica)
        self.produto("frio-sam-caro", "Frigorífico 500 L", 900_000, "Marca: Samsung", "Cor: Preto", **electronica)
        self.produto("frio-lg", "Frigorífico LG 280 L", 400_000, "Marca: LG", "Cor: Preto", **electronica)
        self.produto("tel-sam", "Telemóvel Samsung A15", 150_000, "Marca: Samsung", "Cor: Azul", **electronica)

    def test_o_pedido_do_ticket(self) -> None:
        """A marca que nao esta no nome encontra-se, e nem o LG nem o telemovel da marca passam."""
        self.electrodomesticos()
        self.assertEqual(self.skus("Frigorífico Samsung até 500 mil"), (["frio-sam"], ()))
        # Sem os filtros, a mesma frase trazia os tres que cabem no preco.
        self.assertEqual(self.skus("Frigorífico Samsung até 500 mil", com_filtros=False)[0], ["frio-lg", "frio-sam", "tel-sam"])

    def test_o_que_esvazia_larga_se_pelo_que_menos_custa(self) -> None:
        self.electrodomesticos()
        casos = {
            "frigorifico samsung ate 100 mil": (["frio-sam", "frio-sam-caro"], ("preco",)),
            "frigorifico samsung azul": (["frio-sam", "frio-sam-caro"], ("caracteristicas",)),
            # O unico preto da marca custa mais: fica a marca e o preco, e cai a cor.
            "frigorifico samsung preto ate 500 mil": (["frio-sam"], ("caracteristicas",)),
            "telemovel lg": (["tel-sam"], ("marca",)),
            "telemovel lg ate 100 mil": (["tel-sam"], ("marca", "preco")),
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(self.skus(texto), esperado)

    def test_o_que_o_dono_acabou_de_escrever_encontra_se_logo(self) -> None:
        """Com o *cache* quente: a caracteristica nova filtra, e a que ele tirou deixa de filtrar."""
        cache = lexico.Cache()
        self.produto("carregador", "Carregador de parede", 4_500)
        self.produto("cabo", "Cabo USB", 2_500, "Material: Metal")
        self.assertEqual(self.skus("que produtos de plástico tem?", cache=cache), ([], ()))
        self.produto("carregador-2", "Carregador rápido", 6_000, "Material: Plástico")
        self.assertEqual(self.skus("que produtos de plástico tem?", cache=cache), (["carregador-2"], ()))
        self.produto("bicicleta", "Bicicleta", 90_000, "Cor: Preto")
        self.assertEqual(self.skus("quero uma bicicleta branca", cache=cache), (["bicicleta"], ()))
        self.semente.execute(
            "UPDATE platform.offer_terms SET caracteristicas = '{}' WHERE tenant_id = %s AND sku = 'carregador-2'", (self.loja,)
        )
        consumidor.consumir_evento(
            self.bd,
            _envelope(self.loja, "catalog.product_changed", {"sku": "carregador-2", "estado": "publicado"}),
            com_ficha=True,
        )
        self.assertEqual(self.skus("que produtos de plástico tem?", cache=cache), ([], ()))

    def test_um_preco_por_consulta_nao_cumpre_um_tecto(self) -> None:
        self.electrodomesticos()
        self.semente.execute(
            "UPDATE platform.offer_terms SET preco_tipo = 'sob_consulta', preco_minor = NULL "
            " WHERE tenant_id = %s AND sku = 'frio-sam'", (self.loja,)
        )
        self.assertEqual(self.skus("frigorifico samsung ate 500 mil"), (["frio-lg"], ("marca",)))

    def test_o_despublicado_nao_sai_nem_como_parecido(self) -> None:
        """Pausado sem evento: o indice ainda o tem, e a oferta viva manda."""
        self.electrodomesticos()
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'frio-sam'", (self.loja,)
        )
        self.assertEqual(self.skus("frigorifico samsung ate 500 mil"), (["frio-lg"], ("marca",)))

    def test_a_utilizacao_casa_pela_descricao_e_pelas_caracteristicas(self) -> None:
        self.produto("pc-1", "Portátil HP 15", 300_000, descricao="Computador para escritório e estudo.")
        self.produto("pc-2", "Portátil Dell", 350_000, "Uso: Escritório", descricao="Computador rápido.")
        self.produto("pc-3", "Portátil Asus", 500_000, "Uso: Jogos", descricao="Computador com placa gráfica.")
        self.assertEqual(self.skus("computador para escritório"), (["pc-1", "pc-2"], ()))

    def test_uma_ficha_recusada_deixa_de_responder_e_o_produto_continua_pelo_nome(self) -> None:
        """KAM-479: o evento da re-analise volta a escrever o documento, ja sem a ficha."""
        self.produto("pc", "Portátil HP 15", 300_000, "Uso: Escritório", descricao="Computador para estudo.")
        self.assertEqual(self.skus("computador para escritório"), (["pc"], ()))
        for recusada, esperado in (("now()", []), ("NULL", ["pc"])):
            self.semente.execute(
                f"UPDATE platform.offer_terms SET ficha_recusada_at = {recusada} WHERE tenant_id = %s", (self.loja,))
            consumidor.consumir_evento(
                self.bd, _envelope(self.loja, "catalog.product_changed", {"sku": "pc", "estado": "publicado"}),
                com_ficha=True)
            self.assertEqual(self.skus("computador para escritório")[0], esperado)
            self.assertEqual(self.skus("portátil"), (["pc"], ()))

    def test_a_categoria_pede_se_inteira_e_a_antiga_sem_categoria_nao_impede(self) -> None:
        self.produto("camisa", "Camisa branca", 5_000, categoria="moda")
        self.produto("saia", "Saia comprida", 6_000, categoria="moda")
        self.produto("arroz", "Arroz agulha", 2_000, categoria="mercearia")
        self.assertEqual(self.skus("que roupa tem?"), (["camisa", "saia"], ()))
        self.assertEqual(self.skus("que roupa tem até 5500 kz?"), (["camisa"], ()))

    def test_os_filtros_sao_so_os_da_loja(self) -> None:
        """O que outra loja escreveu nao filtra nem aparece."""
        self.electrodomesticos()
        outra = self.tenant_em("ativo")
        self.produto("frio-sam", "Frigorífico Samsung 300 L", 450_000, tenant=outra)
        cache = lexico.Cache()
        self.assertEqual(self.skus("frigorifico samsung branco", cache=cache), (["frio-sam"], ()))
        procura = self.procurar("frigorifico samsung branco", outra, cache=cache)
        self.assertEqual([linha["preco_minor"] for linha, _ in procura.linhas], [450_000 * KZ])
        self.assertEqual(procura.largados, (), "«branco» e «Samsung» nao sao filtros desta loja")
        # Suspensa, nem os valores se leem.
        self.semente.execute("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = %s", (self.loja,))
        self.assertEqual(self.skus("frigorifico samsung branco"), ([], ()))

    def test_os_parecidos_paginam_sem_repetir_nem_saltar(self) -> None:
        for i in range(12):
            self.produto(f"camisa-{i:02d}", f"Camisa {i}", 5_000 + i, "Cor: Azul" if i % 2 else "Cor: Branco")
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 0 WHERE tenant_id = %s AND sku IN ('camisa-01', 'camisa-03')",
            (self.loja,),
        )
        for texto, no_fim, esperados, largados in (
            ("camisa azul", False, 6, ()),
            ("camisa azul", True, 6, ()),
            ("camisa azul ate 100 kz", True, 6, ("preco",)),
        ):
            with self.subTest(texto=texto, no_fim=no_fim):
                vistos, cursor = [], None
                for _ in range(4):
                    pagina = self.procurar(
                        texto, pagina=True, limite=2, cursor_da_pagina=cursor, esgotados_no_fim=no_fim
                    )
                    self.assertEqual(pagina.largados, largados)
                    vistos += [linha["sku"] for linha, _ in pagina.linhas[:2]]
                    cursor = pagina.proximo_cursor
                    if not pagina.ha_mais:
                        break
                self.assertEqual(sorted(vistos), [f"camisa-{i:02d}" for i in range(1, 12, 2)])
                self.assertEqual(len(vistos), esperados)
                if no_fim:
                    self.assertIn(vistos[-1], ("camisa-01", "camisa-03"))

    def test_uma_que_casa_serve_mesmo_atras_de_muitas(self) -> None:
        """Pela posicao no RRF, a unica dentro do preco ficava abaixo do limiar do assistente."""
        for i in range(60):
            self.produto(f"camisa-{i:02d}", f"Camisa {i:02d}", 50_000)
        self.produto("camisa-boa", "Camisa social de manga comprida", 3_000)
        procura = self.procurar("camisa ate 4000 kz")
        self.assertEqual([linha["sku"] for linha, _ in procura.linhas], ["camisa-boa"])
        self.assertTrue(procura.casam)

    def test_o_executor_filtra_so_com_a_pergunta(self) -> None:
        """O criterio 2 pedia os filtros ao `retrieve`. A pergunta inteira basta: nada se perde.

        Que o `retrieve` e a compra a mandam inteira prova-o o `test_filtros_da_pesquisa.py` do AGR.
        """
        self.electrodomesticos()
        agr = _agr()
        pedido = agr.esp.Pedido(
            ctx=SimpleNamespace(tenant_id=self.loja),
            args=agr.vendedor.ArgumentosDeSearchCatalog(query="Frigorífico Samsung até 500 mil"),
            timeout_ms=2_000,
            ligacao=self.conexao,
        )
        dados = agr.idx.executar(pedido, com_filtros=True).data
        self.assertEqual([c["sku"] for c in dados["candidatos"]], ["frio-sam"])
        self.assertNotIn("filtros_largados", dados)

    def test_so_o_idx_ligado_responde_como_com_tudo_desligado(self) -> None:
        """A flag no `idx` e nao no `agr`, seja qual for a ordem: a descricao ainda nao responde."""
        self.produto("capacete", "Capacete", 9_000, "Uso: Bicicleta", descricao="Para bicicleta.", categoria="outra")
        self.produto("camisa", "Camisa social", 5_000, "Cor: Azul", descricao="Camisa de algodão.")
        self.produto("frio", "Frigorífico 300 L", 450_000, "Marca: Samsung")
        for esgotados_no_fim in (False, True):
            for texto, skus in (
                ("quero comprar uma bicicleta", []),
                ("quero comprar algodao", []),
                ("quero comprar uma camisa", ["camisa"]),
                ("quero comprar samsung", ["frio"]),
            ):
                with self.subTest(texto=texto, esgotados_no_fim=esgotados_no_fim):
                    achados, _ = self.skus(texto, com_filtros=False, esgotados_no_fim=esgotados_no_fim)
                    self.assertEqual(achados, skus)
        self.assertEqual(self.skus("bicicleta")[0], ["capacete"])

    def test_so_o_agr_ligado_ordena_como_sempre(self) -> None:
        """Sem a ficha no indice a marca nao e filtro, e nada se anuncia como em falta."""
        self.produto("frio-sam", "Frigorífico Samsung", 450_000, "Cor: Preto", com_ficha=False)
        self.produto("frio-lg", "Frigorífico LG", 400_000, com_ficha=False)
        procura = self.procurar("frigorifico samsung ate 500 mil")
        self.assertEqual([linha["sku"] for linha, _ in procura.linhas], ["frio-sam", "frio-lg"])
        self.assertEqual(procura.largados, ())

    def test_so_o_produto_da_o_mesmo_que_a_consulta_de_sempre(self) -> None:
        self.electrodomesticos()
        self.assertEqual(self.skus("frigorifico"), self.skus("frigorifico", com_filtros=False))

    def test_o_produto_e_o_do_nome_e_nao_o_da_descricao(self) -> None:
        self.electrodomesticos()
        self.produto("arroz", "Arroz agulha", 2_000, descricao="Pode comprar por caixa. Para casa.")
        self.produto("capa", "Capa de silicone", 3_000, descricao="Serve em iPhone.")
        self.assertEqual(self.skus("frigorifico lg para casa"), (["frio-lg"], ()))
        for texto, skus, so_parecidos in (
            ("quero comprar esse", [], False),
            ("quero comprar uma bicicleta", [], False),
            ("quero comprar um iphone", ["capa"], True),
            ("quero comprar uma geladeira lg", ["frio-lg"], True),
            ("quero comprar um telemovel", ["tel-sam"], False),
        ):
            with self.subTest(texto=texto):
                procura = self.procurar(texto)
                self.assertEqual([linha["sku"] for linha, _ in procura.linhas], skus)
                self.assertEqual(procura.so_parecidos, so_parecidos)
        self.assertEqual(self.skus("geladeira lg")[1], ("produto",))

    def test_o_que_o_cliente_recusa_nao_sai(self) -> None:
        self.electrodomesticos()
        self.produto("leite-sem", "Leite UHT", 900, "Lactose: Não")
        self.produto("leite-com", "Leite gordo", 800, "Lactose: Sim")
        casos = {
            "frigorifico que nao seja samsung": (["frio-lg"], ()),
            "frigorifico sem ser preto": (["frio-sam"], ()),
            "leite sem lactose": (["leite-sem"], ()),
            "leite com lactose": (["leite-com"], ()),
            "telemovel que nao seja samsung": (["tel-sam"], ("marca",)),
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(self.skus(texto), esperado)

    def test_fora_do_preco_o_mais_perto_vem_primeiro(self) -> None:
        for sku, kz in (("a", 900_000), ("b", 510_000), ("c", 700_000)):
            self.produto(sku, "Frigorífico Samsung", kz)
        for texto, ordem in (("frigorifico ate 500 mil", "bca"), ("frigorifico acima de 1 milhao", "acb")):
            with self.subTest(texto=texto):
                vistos, cursor = "", None
                for _ in range(3):
                    pagina = self.procurar(texto, pagina=True, limite=1, cursor_da_pagina=cursor)
                    vistos += pagina.linhas[0][0]["sku"]
                    cursor = pagina.proximo_cursor
                self.assertEqual((vistos, pagina.largados), (ordem, ("preco",)))

    def test_a_reindexacao_segue_a_flag_e_para(self) -> None:
        self.produto("camisa", "Camisa", 5_000, "Marca: Lua", "Cor: Azul", categoria="moda", com_ficha=False)

        def documento() -> tuple:
            self.semente.execute(
                "SELECT marca_canon, categoria_canon, descr_norm, caracteristicas_canon FROM idx.search_doc "
                " WHERE tenant_id = %s", (self.loja,)
            )
            return tuple(self.semente.fetchone())

        def reindexar(com_ficha: bool) -> list[int]:
            feitos = []
            for _ in range(2):
                self.bd.executar("BEGIN")
                self.bd.executar("SELECT set_config('app.tenant_id', %s, true)", (self.loja,))
                feitos.append(consumidor.reindexar(self.bd, self.loja, com_ficha=com_ficha))
                self.bd.executar("COMMIT")
            return feitos

        self.assertEqual(documento(), (None, None, "", None))
        self.assertEqual(reindexar(True), [1, 0])
        self.assertEqual(documento(), ("lua", "moda", "azul", ["cor:azul"]))
        self.assertEqual(reindexar(False), [1, 0])
        self.assertEqual(documento(), (None, None, "", None))


if __name__ == "__main__":
    unittest.main()
