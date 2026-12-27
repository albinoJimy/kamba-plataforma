"""O que se sugere a quem junta um artigo ao carrinho, contra um PostgreSQL real (KAM-413).

Pelo executor do `search_catalog` e com o papel da aplicacao: as compras conjuntas, a categoria, o
isolamento entre lojas e a escolha da loja.
"""

from __future__ import annotations

import json
import uuid

from tests import factories
from tests_produtos.test_ajuda import ComLoja

from kamba_core.idx.sugestoes import MINIMO_DE_PESSOAS


class ComCompras(ComLoja):
    def setUp(self) -> None:
        super().setUp()
        self._gatilhos("DISABLE")
        self.addCleanup(self._gatilhos, "ENABLE ALWAYS")
        self.addCleanup(self._limpar_as_compras)
        self.moda()
        for sku, nome in (("arroz", "Arroz agulha"), ("feijao", "Feijão")):
            self.produto(sku, nome, 1_000, categoria="mercearia")
            self.stock(sku, 5)

    def _gatilhos(self, como: str) -> None:
        """As compras semeiam-se ja no estado. Os gatilhos sao `ENABLE ALWAYS`, e isso so se diz pelo nome."""
        self.semente.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgrelid = 'platform.orders_mirror'::regclass"
        )
        for (nome,) in self.semente.fetchall():
            self.semente.execute(f"ALTER TABLE platform.orders_mirror {como} TRIGGER {nome}")

    def _limpar_as_compras(self) -> None:
        for tenant in self._tenants:
            self.semente.execute("UPDATE platform.tenants SET owner_contact_id = NULL WHERE id = %s", (tenant,))
            for tabela in ("orders_mirror", "conversations", "tenant_settings", "tenant_channels", "contacts"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))

    def pessoa(self, tenant: str | None = None) -> str:
        return str(factories.contacto(self.semente, tenant or self.loja))

    def compra(
        self, *skus: str, quem: str | None = None, tenant: str | None = None, estado: str = "paga", dias: int = 1
    ) -> str:
        """Uma encomenda com estes artigos; so a `criada` nao esta paga."""
        tenant = tenant or self.loja
        quem = quem or self.pessoa(tenant)
        paga = estado != "criada"
        self.semente.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, estado, "
            "  criado_at, paga_at, paga_via) "
            "VALUES (%s, %s, %s, 1, %s::jsonb, %s, now() - make_interval(days => %s), "
            "  CASE WHEN %s THEN now() - make_interval(days => %s) END, CASE WHEN %s THEN 'manual_auditado' END)",
            (tenant, quem, uuid.uuid4().hex, json.dumps([{"sku": s, "qty": 1} for s in skus]), estado, dias, paga, dias, paga),
        )
        return quem

    def compras(self, *skus: str, vezes: int = MINIMO_DE_PESSOAS, **opcoes: object) -> None:
        for _ in range(vezes):
            self.compra(*skus, **opcoes)  # type: ignore[arg-type]

    def sugere(self, *carrinho: str, tenant: str | None = None) -> list[str]:
        """Os `sku` sugeridos a um carrinho, com o que se acabou de juntar a frente."""
        dados = self.pedir("x", {"sugestoes_para": json.dumps(carrinho)}, tenant=tenant)
        return [c["sku"] for c in dados["candidatos"]]


class TestSugestoes(ComCompras):
    def test_sem_compras_sugere_da_mesma_categoria_o_preco_mais_perto(self) -> None:
        # A azul esta esgotada, e o arroz e o feijao sao de outra categoria.
        self.assertEqual(self.sugere("cam-002"), ["cinto-1", "saia-1", "cam-003"])

    def test_o_que_se_compra_com_ele_vem_primeiro_mesmo_de_outra_categoria(self) -> None:
        self.compras("cam-002", "arroz")
        self.compras("cam-002", "feijao", vezes=MINIMO_DE_PESSOAS + 1)
        self.assertEqual(self.sugere("cam-002"), ["feijao", "arroz", "cinto-1"])

    def test_dentro_da_categoria_o_que_mais_se_vende(self) -> None:
        self.compras("cam-003", vezes=MINIMO_DE_PESSOAS - 1)
        self.assertEqual(self.sugere("cam-002"), ["cinto-1", "saia-1", "cam-003"], "duas pessoas nao mudam a ordem")
        self.compra("cam-003")
        self.assertEqual(self.sugere("cam-002"), ["cam-003", "cinto-1", "saia-1"])

    def test_a_compra_de_poucas_pessoas_nao_se_mostra(self) -> None:
        self.compras("cam-002", "arroz", vezes=MINIMO_DE_PESSOAS - 1)
        # A mesma pessoa outra vez nao e mais uma.
        self.compra("cam-002", "arroz", quem=self.compra("cam-002"))
        repetida = self.pessoa()
        for _ in range(MINIMO_DE_PESSOAS):
            self.compra("cam-002", "feijao", quem=repetida)
        self.assertNotIn("feijao", self.sugere("cam-002"))
        self.assertEqual(self.sugere("cam-002")[0], "arroz")

    def test_so_contam_compras_pagas_recentes_e_que_ficaram(self) -> None:
        self.compras("cam-002", "arroz", estado="criada")
        for estado in ("reembolsada", "reembolso_pendente", "em_disputa", "cancelada"):
            self.compras("cam-002", "arroz", estado=estado)
        self.compras("cam-002", "arroz", dias=200)
        self.assertNotIn("arroz", self.sugere("cam-002"))

    def test_as_compras_do_dono_e_as_de_ensaio_nao_contam(self) -> None:
        self.compras("cam-002", "arroz", vezes=MINIMO_DE_PESSOAS - 2)
        dono, ensaio = self.compra("cam-002", "arroz"), self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (dono, self.loja))
        self.assertNotIn("arroz", self.sugere("cam-002"))
        self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))
        canal = factories.canal(self.semente, self.loja)
        self.semente.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s)",
            (self.loja, ensaio, canal),
        )
        # O gatilho do nascimento decide o `is_test`; o de ensaio marca-se depois.
        self.assertIn("arroz", self.sugere("cam-002"))
        self.semente.execute("UPDATE platform.conversations SET is_test = true WHERE contact_id = %s", (ensaio,))
        self.assertNotIn("arroz", self.sugere("cam-002"))

    def test_nunca_o_que_ja_esta_no_carrinho_nem_o_que_nao_se_pode_comprar(self) -> None:
        self.compras("cam-002", "arroz")
        self.compras("cam-002", "feijao")
        self.assertEqual(self.sugere("cam-002", "arroz", "cinto-1"), ["feijao", "saia-1", "cam-003"])
        self.stock("feijao", 0)
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'arroz'", (self.loja,)
        )
        self.semente.execute(
            "UPDATE platform.offer_terms SET preco_tipo = 'sob_consulta', preco_minor = NULL WHERE tenant_id = %s AND sku = 'saia-1'",
            (self.loja,),
        )
        self.assertEqual(self.sugere("cam-002"), ["cinto-1", "cam-003"])

    def test_a_outra_categoria_nao_junta_nada_e_as_compras_sim(self) -> None:
        for sku in ("vela", "vela-2"):
            self.produto(sku, f"Vela {sku}", 2_000, categoria="outra")
            self.stock(sku, 5)
        self.assertEqual(self.sugere("vela"), [])
        self.compras("vela", "vela-2")
        self.assertEqual(self.sugere("vela"), ["vela-2"])
        self.assertEqual(self.sugere("nao-existe"), [])

    def test_uma_combinacao_conta_pelo_produto_dela(self) -> None:
        self.produto("polo", "Polo", 5_000, categoria="moda")
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = NULL, eixos = %s::jsonb WHERE tenant_id = %s AND sku = 'polo'",
            (json.dumps([{"nome": "Cor", "valores": ["Azul", "Preto"]}]), self.loja),
        )
        for cor in ("azul", "preto"):
            self.criar_oferta(self.loja, sku=f"polo-{cor}", nome=f"Polo ({cor})", preco_minor=500_000)
            self.semente.execute(
                "UPDATE platform.offer_terms SET variante_de = 'polo', variante_valores = ARRAY[%s], categoria = 'moda', "
                "  stock_quantidade = 5 WHERE tenant_id = %s AND sku = %s",
                (cor.capitalize(), self.loja, f"polo-{cor}"),
            )
        self.compras("polo-azul", "arroz", vezes=1)
        self.compras("polo-preto", "arroz", vezes=MINIMO_DE_PESSOAS - 1)
        # Do lado do carrinho e do lado do que se sugere: o produto, e nunca a combinacao solta.
        self.assertEqual(self.sugere("polo-azul")[0], "arroz")
        self.assertNotIn("polo", self.sugere("polo-azul"))
        self.assertEqual(self.sugere("arroz")[0], "polo")

    def test_um_contacto_fundido_e_a_mesma_pessoa(self) -> None:
        self.compras("cam-002", "arroz", vezes=MINIMO_DE_PESSOAS - 1)
        fica = self.compra("cam-002")
        sai = self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))
        outra = self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))
        # Os dois passam a ser quem ficou, e quem ficou so conta uma vez.
        for quem in (sai, outra):
            factories.fundir_contacto(self.semente, self.loja, quem, fica)
        self.assertIn("arroz", self.sugere("cam-002"))
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (fica, self.loja))
        self.assertNotIn("arroz", self.sugere("cam-002"))

    def test_uma_cadeia_de_fusoes_e_a_mesma_pessoa(self) -> None:
        self.compras("cam-002", "arroz", vezes=MINIMO_DE_PESSOAS - 2)
        a, b, c = (self.compra("cam-002", "arroz") for _ in range(3))
        # A mais antiga primeiro: `a` aponta para `b`, e so depois `b` para `c`.
        for sai, fica in ((a, b), (b, c)):
            factories.fundir_contacto(self.semente, self.loja, sai, fica)
        self.assertNotIn("arroz", self.sugere("cam-002"))
        self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))

    def test_o_dono_de_antes_e_a_ficha_fundida_do_dono_nao_sao_clientes(self) -> None:
        self.compras("cam-002", "arroz", vezes=MINIMO_DE_PESSOAS - 1)
        antigo = self.compra("cam-002", "arroz")
        self.assertIn("arroz", self.sugere("cam-002"))
        self.semente.execute("UPDATE platform.contacts SET papel_mudou_at = now() WHERE contact_id = %s", (antigo,))
        self.assertNotIn("arroz", self.sugere("cam-002"))
        compra, dono = self.compra("cam-002", "arroz"), self.pessoa()
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (compra, self.loja))
        factories.fundir_contacto(self.semente, self.loja, compra, dono)
        self.assertNotIn("arroz", self.sugere("cam-002"))

    # --- a loja

    def test_as_compras_e_os_produtos_de_outra_loja_nunca_entram(self) -> None:
        outra = self.tenant_em("ativo")
        for sku, nome in (("cam-002", "Camisa branca"), ("arroz", "Arroz"), ("alheio", "Boné")):
            self.produto(sku, nome, 13_000, categoria="moda", tenant=outra)
            self.stock(sku, 5, tenant=outra)
        self.compras("cam-002", "arroz", tenant=outra)
        self.compras("cam-002", "alheio", tenant=outra)
        self.assertEqual(self.sugere("cam-002"), ["cinto-1", "saia-1", "cam-003"])
        self.assertEqual(set(self.sugere("cam-002", tenant=outra)), {"arroz", "alheio"})

    def test_a_loja_desliga_as_sugestoes(self) -> None:
        for versao, valor, ha in ((1, "false", False), (2, "true", True), (3, "false", False), (4, None, True)):
            with self.subTest(valor=valor):
                self.semente.execute(
                    "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
                    "VALUES (%s, 'carrinho.sugerir', %s, %s::jsonb, 'owner', 'ensaio')",
                    (self.loja, versao, valor),
                )
                self.assertEqual(bool(self.sugere("cam-002")), ha)

    def test_uma_loja_suspensa_nao_sugere_nada(self) -> None:
        self.semente.execute("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = %s", (self.loja,))
        self.assertEqual(self.sugere("cam-002"), [])

    def test_um_pedido_mal_feito_recusa_se(self) -> None:
        for filtros in ({"sugestoes_para": "cam-002"}, {"sugestoes_para": "[1]"}, {"sugestoes_para": "[]", "categorias": "loja"}):
            with self.subTest(filtros=filtros), self.assertRaises(self.agr.esp.ErroDeBackend):
                self.pedir("x", filtros)
        self.assertEqual(self.pedir("x", {"sugestoes_para": "[]"})["candidatos"], ())
