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


class TestAjuda(ComFicha):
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
