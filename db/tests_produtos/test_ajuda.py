"""O que a loja tem quando a pesquisa nao serve, contra um PostgreSQL real (KAM-387).

As categorias, as alternativas a um esgotado e a pesquisa pela referencia, pelo executor do
`search_catalog` e com o papel da aplicacao.
"""

from __future__ import annotations

import unittest
from typing import Any

from tests_produtos.test_filtros import ComFicha
from tests_produtos.test_indice import _agr

from kamba_core.catalogo.categorias import CATEGORIAS, NOMES, OUTRA  # noqa: E402 — o `test_indice` poe o caminho
from kamba_core.idx import ajuda


class ComLoja(ComFicha):
    def setUp(self) -> None:
        super().setUp()
        self.agr = _agr()

    def stock(self, sku: str, quantidade: int | None, modo: str = "garantido", tenant: str | None = None) -> None:
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_modo = %s, stock_quantidade = %s, stock_reservada = 0 "
            " WHERE tenant_id = %s AND sku = %s",
            (modo, quantidade, tenant or self.loja, sku),
        )

    def moda(self) -> None:
        for sku, nome, kz in (
            ("cam-001", "Camisa azul", 12_500),
            ("cam-002", "Camisa branca", 13_000),
            ("cam-003", "Camisa preta", 40_000),
            ("saia-1", "Saia comprida", 12_000),
            ("cinto-1", "Cinto de couro", 12_400),
        ):
            self.produto(sku, nome, kz, categoria="moda")
            self.stock(sku, 5)
        self.stock("cam-001", 0)

    def pedir(self, texto: str, filtros: dict[str, str] | None = None, *, tenant: str | None = None, **opcoes: Any) -> Any:
        contexto = type("Contexto", (), {"tenant_id": tenant or self.loja, "conversation_id": None})()
        pedido = self.agr.esp.Pedido(
            ctx=contexto,
            args=self.agr.vendedor.ArgumentosDeSearchCatalog(query=texto, filtros=filtros or {}),
            timeout_ms=2_000,
            ligacao=self.conexao,
        )
        return self.agr.idx.executar(pedido, **{"com_filtros": True, "com_referencia": True, **opcoes}).data

    def alternativas(self, sku: str, **opcoes: Any) -> list[str]:
        return [c["sku"] for c in self.pedir("x", {"alternativas_a": sku}, **opcoes)["candidatos"]]

    def categorias(self, texto: str = "bicicleta", **opcoes: Any) -> list[str]:
        return list(self.pedir(texto, {"categorias": "loja"}, **opcoes)["categorias"])

    def codigo(self, sku: str, codigo: str, tenant: str | None = None) -> None:
        self.semente.execute(
            "UPDATE platform.offer_terms SET codigo_barras = %s WHERE tenant_id = %s AND sku = %s",
            (codigo, tenant or self.loja, sku),
        )

    def com_codigo(self, texto: str, **opcoes: Any) -> list[str]:
        return [c["sku"] for c in self.pedir(texto, com_codigo=True, **opcoes)["candidatos"]]


class TestAjuda(ComLoja):
    # --- pelo preco (KAM-641)

    def test_os_mais_baratos_e_os_que_cabem_no_que_se_quer_gastar(self) -> None:
        self.moda()
        self.stock("saia-1", 0)
        self.produto("alheio", "Fita", 100, tenant=self.tenant_em("ativo"))
        skus = lambda tecto: [c["sku"] for c in self.pedir("o mais barato", {"pelo_preco": tecto})["candidatos"]]  # noqa: E731
        self.assertEqual(skus(""), ["cinto-1", "cam-002", "cam-003"], "a esgotada e a da outra loja ficam de fora")
        self.assertEqual(skus("1300000"), ["cinto-1", "cam-002"])
        nada = self.pedir("ate 100", {"pelo_preco": "10000"})
        self.assertEqual(nada["filtros_largados"], ("preco",))
        self.assertEqual(nada["candidatos"][0]["sku"], "cinto-1")

    def test_o_tecto_que_nao_e_um_valor_recusa_se(self) -> None:
        with self.assertRaises(self.agr.esp.ErroDeBackend):
            self.pedir("x", {"pelo_preco": "dois mil"})

    # --- alternativas

    def test_da_mesma_categoria_as_de_nome_e_preco_mais_perto(self) -> None:
        self.moda()
        self.produto("arroz", "Arroz azul", 12_500, categoria="mercearia")
        self.assertEqual(self.alternativas("cam-001"), ["cam-002", "cam-003", "cinto-1"])

    def test_nem_esgotadas_nem_despublicadas_e_as_por_confirmar_no_fim(self) -> None:
        self.moda()
        self.stock("cam-002", 0)
        self.stock("cam-003", None, "confirmar_dono")
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'saia-1'", (self.loja,)
        )
        self.assertEqual(self.alternativas("cam-001"), ["cinto-1", "cam-003"])

    def test_sem_categoria_ou_na_outra_nao_ha_alternativas(self) -> None:
        self.moda()
        self.produto("vela", "Vela perfumada", 2_000, categoria="outra")
        self.produto("vela-2", "Vela branca", 2_000, categoria="outra")
        self.produto("solto", "Porta-chaves", 1_000)
        for sku in ("vela", "solto", "nao-existe"):
            with self.subTest(sku=sku):
                dados = self.pedir("x", {"alternativas_a": sku})
                self.assertEqual((dados["candidatos"], list(dados["categorias"])), ((), ["moda"]))

    # --- categorias

    def test_a_do_pedido_primeiro_e_depois_as_que_tem_mais_artigos(self) -> None:
        self.moda()
        for sku, nome, categoria in (
            ("arroz", "Arroz agulha", "mercearia"),
            ("massa", "Massa esparguete", "mercearia"),
            ("creme", "Creme de mãos", "beleza"),
            ("tel", "Telemóvel", "electronica"),
            ("vela", "Vela", "outra"),
        ):
            self.produto(sku, nome, 1_000, categoria=categoria)
            self.stock(sku, 3)
        self.assertEqual(self.categorias(), ["moda", "mercearia", "beleza"])
        self.assertEqual(self.categorias("tem algum televisor?"), ["electronica", "moda", "mercearia"])
        # Uma categoria so de esgotados mandava o cliente para uma lista sem nada para vender.
        self.stock("tel", 0)
        self.assertEqual(self.categorias("tem algum televisor?"), ["moda", "mercearia", "beleza"])

    def test_quem_pergunta_o_que_se_vende_ve_todas(self) -> None:
        """KAM-670: as sete, e nao as tres da ajuda, sem a `outra` nem a que so tem esgotados."""
        nomes = sorted(set(CATEGORIAS) - {OUTRA})
        for n, categoria in enumerate((*nomes, OUTRA)):
            self.produto(f"a-{n}", "Artigo Um", 1_000, categoria=categoria)
            self.stock(f"a-{n}", 3)
        self.produto("a-mais", "Artigo Dois", 1_000, categoria=nomes[-1])
        self.stock("a-mais", 3)
        self.stock("a-0", 0)
        todas = list(self.pedir("produtos", {"categorias": "todas"})["categorias"])
        self.assertEqual(todas, [nomes[-1], *nomes[1:-1]], "a que tem mais artigos vem primeiro")
        self.assertEqual(len(self.categorias()), 3)

    def test_uma_loja_sem_categorias_nao_oferece_nenhuma(self) -> None:
        self.produto("solto", "Porta-chaves", 1_000)
        self.assertEqual(self.categorias(), [])

    def test_o_nome_da_categoria_mostra_os_artigos_dela(self) -> None:
        """E o que o toque pesquisa: tem de achar todos os da categoria, e nenhum de outra."""
        for categoria in sorted(set(CATEGORIAS) - {OUTRA}):
            self.produto(f"a-{categoria}", "Artigo Um", 1_000, categoria=categoria)
        for categoria in sorted(set(CATEGORIAS) - {OUTRA}):
            with self.subTest(categoria=categoria):
                self.assertEqual(self.skus(NOMES[categoria][0]), ([f"a-{categoria}"], ()))

    # --- referencia

    def test_a_referencia_mostra_so_esse_artigo(self) -> None:
        self.moda()
        for texto in ("CAM-002", "quanto custa a cam-002?", "ref. cam-002"):
            with self.subTest(texto=texto):
                self.assertEqual([c["sku"] for c in self.pedir(texto)["candidatos"]], ["cam-002"])
        self.assertNotEqual([c["sku"] for c in self.pedir("CAM-002", com_referencia=False)["candidatos"]], ["cam-002"])

    def test_uma_referencia_que_a_loja_nao_tem_ou_ja_nao_mostra_segue_para_a_pesquisa(self) -> None:
        self.moda()
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'cam-002'", (self.loja,)
        )
        for texto in ("camisa preta cam-999", "camisa preta cam-002"):
            with self.subTest(texto=texto):
                skus = [c["sku"] for c in self.pedir(texto)["candidatos"]]
                self.assertIn("cam-003", skus)
                self.assertNotIn("cam-002", skus)

    def test_confirmar_uma_referencia_nao_pesquisa(self) -> None:
        self.moda()
        for texto, esperado in (("ref. CAM-002", ["cam-002"]), ("camisa preta", []), ("AB12-CD34", [])):
            with self.subTest(texto=texto):
                achados = self.pedir(texto, {"referencia": "texto"})["candidatos"]
                self.assertEqual([c["sku"] for c in achados], esperado)

    def test_duas_referencias_mostram_se_pela_ordem_e_nao_se_escolhe_uma(self) -> None:
        self.moda()
        dados = self.pedir("quero a cam-003 e a cam-002")
        self.assertEqual([c["sku"] for c in dados["candidatos"]], ["cam-003", "cam-002"])
        self.assertTrue(dados["so_parecidos"])

    # --- codigo de barras (KAM-385)

    CODIGO = "4006381333931"

    def test_o_codigo_exacto_mostra_so_esse_artigo_e_nao_o_devolve(self) -> None:
        self.moda()
        self.codigo("cam-003", self.CODIGO)
        for texto in (self.CODIGO, "tem o 4 006381 333931?", f"quero 2 do {self.CODIGO}", f"camisa azul {self.CODIGO}"):
            with self.subTest(texto=texto):
                self.assertEqual(self.com_codigo(texto), ["cam-003"])
        self.assertNotIn(self.CODIGO, repr(self.pedir(self.CODIGO, com_codigo=True)))
        # Com a flag desligada, nem se olha para o codigo.
        self.assertNotIn("cam-003", [c["sku"] for c in self.pedir(self.CODIGO, {"referencia": "texto"})["candidatos"]])

    def test_o_codigo_de_doze_e_o_de_treze_com_o_zero_sao_o_mesmo(self) -> None:
        self.moda()
        self.codigo("cam-003", "036000291452")
        self.assertEqual(self.com_codigo("0036000291452"), ["cam-003"])

    def test_um_codigo_que_nao_existe_segue_para_a_pesquisa(self) -> None:
        self.moda()
        self.codigo("cam-001", "96385074")
        self.assertIn("cam-003", self.com_codigo(f"camisa preta {self.CODIGO}"))
        self.assertEqual(self.com_codigo(self.CODIGO), [])

    def test_a_referencia_sem_olhar_a_maiusculas_nem_hifenes(self) -> None:
        self.moda()
        for texto in ("CAM-002", "cam-002", "CAM002", "cam002", "c-am-002"):
            with self.subTest(texto=texto):
                self.assertEqual(self.com_codigo(texto), ["cam-002"])

    def test_a_igual_ganha_a_que_so_difere_nos_hifenes(self) -> None:
        self.moda()
        self.produto("cam002", "Boné", 3_000, categoria="moda")
        self.assertEqual(self.com_codigo("cam-002"), ["cam-002"])
        self.assertEqual(self.com_codigo("CAM002"), ["cam002"])
        self.assertEqual(self.com_codigo("c-am-002"), ["cam-002", "cam002"])

    def test_uma_loja_que_usa_o_codigo_como_referencia(self) -> None:
        self.moda()
        self.produto("036000291452", "Caderno", 900, categoria="outra")
        for texto in ("036000291452", "0 36000 29145 2", "ref. 036000291452"):
            with self.subTest(texto=texto):
                self.assertEqual(self.com_codigo(texto), ["036000291452"])

    def test_dois_codigos_mostram_se_pela_ordem(self) -> None:
        self.moda()
        self.codigo("cam-003", self.CODIGO)
        self.codigo("cam-001", "96385074")
        dados = self.pedir(f"{self.CODIGO} e 96385074", com_codigo=True)
        self.assertEqual([c["sku"] for c in dados["candidatos"]], ["cam-003", "cam-001"])
        self.assertTrue(dados["so_parecidos"])

    def test_o_codigo_vem_antes_das_referencias(self) -> None:
        self.moda()
        self.codigo("cam-003", self.CODIGO)
        self.assertEqual(self.com_codigo(f"cam-001 cam-002 cam-004 {self.CODIGO}")[0], "cam-003")

    def test_um_artigo_pausado_nao_se_encontra_pelo_codigo(self) -> None:
        self.moda()
        self.codigo("cam-003", self.CODIGO)
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'cam-003'", (self.loja,)
        )
        self.assertEqual(self.com_codigo(self.CODIGO), [])

    def test_o_codigo_de_outra_loja_nao_se_encontra(self) -> None:
        self.moda()
        outra = self.tenant_em("ativo")
        self.produto("cam-900", "Camisa verde", 12_500, categoria="moda", tenant=outra)
        self.codigo("cam-900", self.CODIGO, tenant=outra)
        for texto in (self.CODIGO, "cam-900", "cam900"):
            with self.subTest(texto=texto):
                pedido = self.pedir(texto, {"referencia": "texto"}, com_codigo=True)
                self.assertEqual(pedido["candidatos"], ())
        self.assertEqual(self.com_codigo(self.CODIGO, tenant=outra), ["cam-900"])

    # --- a loja e o papel

    def test_uma_loja_suspensa_nao_oferece_nada(self) -> None:
        self.moda()
        self.semente.execute("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = %s", (self.loja,))
        self.assertEqual(self.alternativas("cam-001"), [])
        self.assertEqual(self.categorias(), [])
        self.assertEqual(self.pedir("cam-002", {"referencia": "texto"})["candidatos"], ())

    def test_o_que_outra_loja_tem_nao_se_oferece(self) -> None:
        self.moda()
        outra = self.tenant_em("ativo")
        self.produto("cam-001", "Camisa azul", 12_500, categoria="moda", tenant=outra)
        self.produto("creme", "Creme de mãos", 900, categoria="beleza", tenant=outra)
        self.stock("creme", 4, tenant=outra)
        self.stock("cam-001", 0, tenant=outra)
        self.assertEqual(self.alternativas("cam-001", tenant=outra), [])
        self.assertEqual(self.categorias(tenant=outra), ["beleza"])
        self.assertEqual(self.categorias(), ["moda"])
        self.assertEqual(ajuda.por_referencia(self.conexao, outra, "cam-002", tecto_ms=2_000), ())

    def test_um_pedido_de_ajuda_com_outro_filtro_recusa_se(self) -> None:
        with self.assertRaises(self.agr.esp.ErroDeBackend):
            self.pedir("x", {"categorias": "loja", "max_preco_minor": "100"})


if __name__ == "__main__":
    unittest.main()
