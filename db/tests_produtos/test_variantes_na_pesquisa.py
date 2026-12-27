"""Os produtos com variantes no indice e na pesquisa, contra um PostgreSQL real (KAM-389)."""

from __future__ import annotations

import json
import threading

from tests_produtos.test_ajuda import ComLoja
from tests_produtos.test_indice import _envelope

from kamba_core.idx import consumidor  # noqa: E402 — o `test_indice` poe o caminho

EIXOS = [{"nome": "Cor", "valores": ["Azul", "Preto"]}, {"nome": "Tamanho", "valores": ["M", "42"]}]


class TestVariantesNaPesquisa(ComLoja):
    def setUp(self) -> None:
        super().setUp()
        self.produto("polo", "Polo", 5_000, "Material: algodão", categoria="moda")
        self.semente.execute(
            "UPDATE platform.offer_terms SET eixos = %s::jsonb WHERE tenant_id = %s AND sku = 'polo'",
            (json.dumps(EIXOS), self.loja),
        )

    def evento(self, sku: str, bd: object = None) -> None:
        consumidor.consumir_evento(
            bd or self.bd,
            _envelope(self.loja, "catalog.product_changed", {"sku": sku, "estado": "publicado"}),
            com_ficha=True,
        )

    def filha(self, *valores: str, stock: int = 5, estado: str = "publicado") -> str:
        sku = f"polo-{'-'.join(valores)}".lower()
        self.criar_oferta(self.loja, sku=sku, nome=f"Polo ({', '.join(valores)})", preco_minor=500_000)
        self.semente.execute(
            "UPDATE platform.offer_terms SET variante_de = 'polo', variante_valores = %s::text[], categoria = 'moda', "
            "  stock_quantidade = %s, estado = %s WHERE tenant_id = %s AND sku = %s",
            (list(valores), stock, estado, self.loja, sku),
        )
        self.evento(sku)
        return sku

    def documentos(self) -> dict[str, tuple[bool, list[str]]]:
        self.semente.execute(
            "SELECT product_ref, visivel, caracteristicas_canon FROM idx.search_doc WHERE tenant_id = %s", (self.loja,)
        )
        return {ref: (visivel, sorted(linhas)) for ref, visivel, linhas in self.semente.fetchall()}

    def test_so_o_produto_tem_documento_com_os_valores_das_que_estao_a_venda(self) -> None:
        self.filha("Azul", "M")
        self.filha("Preto", "42", estado="rascunho")
        self.assertEqual(self.documentos(), {"polo": (True, ["cor:azul", "material:algodao", "tamanho:m"])})

    def test_o_produto_acha_se_uma_vez_pela_cor_e_pelo_tamanho(self) -> None:
        for valores in (("Azul", "M"), ("Azul", "42"), ("Preto", "M")):
            self.filha(*valores)
        self.produto("polo-liso", "Polo", 5_000, "Cor: verde", categoria="moda")
        for texto in ("polo azul", "polo tamanho 42"):
            with self.subTest(texto=texto):
                self.assertEqual(self.skus(texto), (["polo"], ()))
        self.assertEqual(self.skus("polo"), (["polo", "polo-liso"], ()))

    def test_sem_nenhuma_combinacao_a_venda_o_produto_nao_se_ve(self) -> None:
        filha = self.filha("Azul", "M")
        self.assertTrue(self.documentos()["polo"][0])
        self.semente.execute("UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = %s", (self.loja, filha))
        self.evento(filha)
        self.assertEqual(self.documentos(), {"polo": (False, ["material:algodao"])})

    def test_a_reindexacao_leva_os_valores(self) -> None:
        self.filha("Azul", "M")
        antes = self.documentos()
        self.semente.execute("UPDATE idx.search_doc SET caracteristicas_canon = NULL WHERE tenant_id = %s", (self.loja,))
        self.bd.executar("SELECT set_config('app.tenant_id', %s, false)", (str(self.loja),))
        self.assertEqual(consumidor.reindexar(self.bd, self.loja, com_ficha=True), 1)
        self.assertEqual(self.documentos(), antes)

    def test_a_referencia_e_o_codigo_de_uma_combinacao_acham_na(self) -> None:
        filha = self.filha("Azul", "M")
        self.codigo(filha, "4006381333931")
        self.assertEqual(self.com_codigo("4006381333931"), [filha])
        self.assertEqual(self.com_codigo("quero a referência polo-azul-m"), [filha])

    def test_as_alternativas_a_uma_combinacao_sao_outros_produtos(self) -> None:
        self.moda()
        filha = self.filha("Azul", "M", stock=0)
        self.filha("Preto", "M")
        achadas = self.alternativas(filha)
        self.assertEqual(len(achadas), 3)
        self.assertFalse([sku for sku in achadas if sku.startswith("polo")])

    def test_o_documento_fica_preso_antes_de_se_ler_o_produto(self) -> None:
        """Quem leu primeiro nao pode escrever por ultimo."""
        filha = self.filha("Azul", "M")
        outra = self.ligar("admin")
        outra.autocommit = False
        c = outra.cursor()
        c.execute("SELECT 1 FROM idx.search_doc WHERE tenant_id = %s AND product_ref = 'polo' FOR UPDATE", (self.loja,))
        fio = threading.Thread(target=self.evento, args=(filha,))
        fio.start()
        fio.join(0.7)
        self.assertTrue(fio.is_alive())
        c.execute(
            "UPDATE platform.offer_terms SET variante_valores = '{Preto,M}' WHERE tenant_id = %s AND sku = %s", (self.loja, filha)
        )
        outra.commit()
        fio.join(20)
        self.assertFalse(fio.is_alive())
        self.assertIn("cor:preto", self.documentos()["polo"][1])
