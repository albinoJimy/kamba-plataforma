"""O dono retira um produto da venda e volta a po-lo, pelo COM contra a base real (KAM-643)."""

from __future__ import annotations

from tests import factories
from tests_entrada.encomendas import SKU, EncomendasDoCom


class TestRetirarDaVenda(EncomendasDoCom):
    def aprovar_o_nome(self, nome: str) -> None:
        # Sem classificador neste processo, o nome aprova-o antes uma pessoa: sem isso nao se publica.
        codigo, _ = self.chamar("screen", {"sujeito_tipo": "produto", "sujeito_ref": SKU, "textos": [nome],
                                           "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000})
        self.assertEqual(codigo, 200)
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', regras, "
            " versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision WHERE tenant_id = %s", (self.tenant,))

    def mudar(self, a_venda: bool, actor: str = "dono", sku: str = SKU) -> tuple[int, object]:
        codigo, resposta = self.chamar("set-product-on-sale", {"sku": sku, "a_venda": a_venda}, actor=actor)
        return codigo, resposta["valor"] if codigo == 200 else resposta.get("erro")

    def linha(self) -> tuple:
        self.cursor.execute(
            "SELECT estado, preco_minor, stock_quantidade, stock_reservada FROM platform.offer_terms "
            "WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))
        return tuple(self.cursor.fetchone())

    def a_vista(self) -> bool:
        self.cursor.execute("SELECT count(*) FROM platform.v_oferta_viva WHERE tenant_id = %s AND publicado", (self.tenant,))
        return self.cursor.fetchone()[0] == 1

    def auditadas(self) -> int:
        self.cursor.execute("SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity_id = %s "
                            "AND actor_type = 'owner'", (self.tenant, SKU))
        return self.cursor.fetchone()[0]

    def falta(self) -> str | None:
        codigo, resposta = self.chamar("list-offers", {}, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]["itens"][0].get("faltaParaVender")

    def test_sai_da_vista_do_cliente_e_volta_como_estava(self) -> None:
        self.aprovar_o_nome("Arroz 5 kg")
        self.oferta(categoria="mercearia")
        antes = self.linha()
        self.assertEqual((self.a_vista(), self.falta()), (True, None))
        for _ in range(2):
            self.assertEqual(self.mudar(False), (200, {"estado": "pausado"}))
        self.assertEqual((self.linha(), self.a_vista(), self.falta()), (("pausado", *antes[1:]), False, "retirado"))
        self.assertEqual(self.auditadas(), 1, "repetir nao audita outra vez")
        for _ in range(2):
            self.assertEqual(self.mudar(True), (200, {"estado": "publicado"}))
        self.assertEqual((self.linha(), self.a_vista(), self.falta()), (antes, True, None))
        self.assertEqual(self.auditadas(), 2)

    def test_nao_entra_num_carrinho_novo_e_a_encomenda_feita_segue(self) -> None:
        self.criar(self.confirmacao())
        reservado = self.linha()[1:]
        self.assertEqual(self.mudar(False)[0], 200)
        self.assertEqual((self.linha()[1:], self.contar("order_intents")), (reservado, 1))
        codigo, proposta = self.chamar("propose-cart", {
            "contact_id": self.contacto, "draft_id": "d-retirado", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": 1}]})
        self.assertNotEqual(codigo, 200, proposta)

    def test_sem_categoria_ou_sem_o_nome_aprovado_nao_volta_e_o_dono_sabe_o(self) -> None:
        self.mudar(False)
        self.assertEqual(self.mudar(True), (200, {"estado": "pausado", "falta": "categoria"}))
        self.oferta(categoria="mercearia")
        self.assertEqual(self.mudar(True), (200, {"estado": "pausado", "falta": "aprovacao"}))
        self.assertEqual((self.linha()[0], self.a_vista()), ("pausado", False))

    def test_so_o_dono_so_na_loja_dele_e_so_o_que_esteve_a_venda(self) -> None:
        for a_venda in (False, True):
            self.assertEqual(self.mudar(a_venda, "agente"), (400, "VALIDATION_ERROR"))
            self.assertEqual(self.mudar(a_venda, sku="nao-ha"), (404, "NOT_FOUND"))
        minha, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertEqual(self.mudar(False), (404, "NOT_FOUND"))
        self.tenant = minha
        self.assertEqual(self.linha()[0], "publicado")
        for estado, codigo in (("rascunho", 400), ("arquivado", 404)):
            self.oferta(estado=estado)
            self.assertEqual([self.mudar(v)[0] for v in (False, True)], [codigo] * 2)
            self.assertEqual(self.linha()[0], estado)
