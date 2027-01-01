"""KAM-630 — Um produto que ja esteja a 0 Kz nao se compra, por nenhum dos caminhos da compra.

Nos testes exploratorios um cliente confirmou «1 unidade × 0 Kz» e a encomenda ficou registada.
O painel ja recusa gravar o zero; aqui prova-se o que protege quem o tenha na base.
"""

from .encomendas import SKU, EncomendasDoCom


class TestPrecoAZero(EncomendasDoCom):
    def test_o_cliente_le_sob_consulta_e_nenhum_numero(self) -> None:
        self.oferta(preco_minor=0)
        codigo, vista = self.chamar("offer-view", {"sku": SKU})
        self.assertEqual(codigo, 200, vista)
        vista = vista.get("valor", vista)
        self.assertEqual((vista["precoTipo"], vista["precoMinor"]), ("sob_consulta", None))

    def test_o_comprar_nao_o_leva_ao_carrinho(self) -> None:
        corpo = self.confirmacao()
        self.oferta(preco_minor=0)
        rascunho = {c: corpo[c] for c in ("contact_id", "draft_id", "draft_version", "entrega_modo", "linhas")}
        codigo, resposta = self.chamar("propose-cart", rascunho)
        self.assertEqual((codigo != 200, resposta.get("erro")), (True, "VALIDATION_ERROR"), resposta)
        codigo, resposta = self.chamar("propose-cart", {**rascunho, "recusa_por_linha": True})
        self.assertEqual(codigo, 200, resposta)
        self.assertEqual(resposta["valor"]["linhas"], [])

    def test_o_carrinho_que_ja_o_tinha_nao_se_confirma(self) -> None:
        corpo = self.confirmacao()
        self.oferta(preco_minor=0)
        for total in (corpo["total_esperado_minor"], "0"):
            with self.subTest(total=total):
                self.assertEqual(self.recusa({**corpo, "total_esperado_minor": total}), "VALIDATION_ERROR")
        self.assertEqual((self.contar("orders_mirror"), self.recibos()), (0, []))
