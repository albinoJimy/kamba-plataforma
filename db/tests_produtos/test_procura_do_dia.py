"""O que se procurou, contado pelo `search_catalog` de verdade (KAM-412).

O que so uma base prova: que **nada do que o cliente escreveu sobre si** fica gravado, porque o
filtro e o catalogo da loja dentro da propria consulta; que a vizinha nao o empresta; e que uma
contagem que nao se consegue fazer nao parte a pesquisa.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import ligacao
from tests import factories
from tests_produtos.test_indice import ComIndice, _agr, _Cliente, _envelope, consumidor


class TestProcuraDoDia(ComIndice):
    def setUp(self) -> None:
        super().setUp()
        from kamba_agr.tls import idx, procura_do_dia  # depois do `_agr`, que poe o caminho

        self.agr, self.idx, self.contagem = _agr(), idx, procura_do_dia
        cliente = self.ligar("app")
        cliente.autocommit = True
        self.bd = _Cliente(cliente)
        self.tenant = self.loja("arroz", "Arroz agulha Kianda 5 kg")
        self.contacto = factories.contacto(self.semente, self.tenant)
        self.addCleanup(self._limpar_a_procura)
        self.avisos: list[str] = []
        self.sem_avisos = True
        self.addCleanup(lambda: self.assertEqual(self.avisos, []) if self.sem_avisos else None)

    def _limpar_a_procura(self) -> None:
        self.semente.execute("DELETE FROM dat.procura_dia WHERE tenant_id = ANY(%s::uuid[])", (list(self._tenants),))
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = NULL WHERE id = ANY(%s::uuid[])", (list(self._tenants),))
        for tabela in ("conversations", "tenant_channels", "contacts"):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = ANY(%s::uuid[])", (list(self._tenants),))

    def loja(self, sku: str, nome: str) -> str:
        tenant = self.tenant_em("ativo")
        self.produto(tenant, sku, nome)
        return tenant

    def produto(self, tenant: str, sku: str, nome: str) -> None:
        self.criar_oferta(tenant, sku=sku, nome=nome)
        consumidor.consumir_evento(
            self.bd, _envelope(tenant, "catalog.product_changed", {"sku": sku, "estado": "publicado"}))

    def pesquisar(self, texto: str, *, contar: bool = True, paginacao: dict | None = None, timeout_ms: int = 2_000) -> list[str]:
        pedido = SimpleNamespace(
            ctx=SimpleNamespace(tenant_id=self.tenant, contact_id=self.contacto),
            args=self.agr.vendedor.ArgumentosDeSearchCatalog(query=texto),
            timeout_ms=timeout_ms, ligacao=self.ligar("app"), paginacao=paginacao)
        return [c["sku"] for c in self.idx.executar(pedido, contar_procura=self.avisos.append if contar else None).data["candidatos"]]

    def contado(self, tenant: str | None = None) -> dict[tuple[str, str], int]:
        self.semente.execute("SELECT tipo, chave, vezes FROM dat.procura_dia WHERE tenant_id = %s", (tenant or self.tenant,))
        return {(tipo, chave): vezes for tipo, chave, vezes in self.semente.fetchall()}

    def test_so_fica_o_que_ja_esta_no_catalogo(self) -> None:
        """Nome, bairro, telefone, correio e BI do cliente, e o que a loja nao tem: nada disso fica."""
        self.assertEqual(self.pesquisar(
            "sou a Domingas Ferreira do Kilamba, 923 456 789, domingas@exemplo.ao, 004567891LA042, quero arroz e azeite"), ["arroz"])
        self.assertEqual(self.contado(), {("termo", "arroz"): 1, ("produto", "arroz"): 1})

    def test_a_palavra_da_vizinha_nao_e_da_loja(self) -> None:
        vizinha = self.loja("domingas", "Domingas")
        self.pesquisar("sou a Domingas e quero arroz")
        self.assertNotIn(("termo", "domingas"), self.contado())
        self.assertEqual(self.contado(vizinha), {})

    def test_cada_pesquisa_soma_um_e_a_palavra_repetida_nao_soma_dois(self) -> None:
        self.pesquisar("arroz arroz")
        self.pesquisar("arroz")
        self.assertEqual(self.contado()["termo", "arroz"], 2)

    def test_um_produto_que_deixou_de_estar_a_venda_ja_nao_da_palavras(self) -> None:
        self.semente.execute("UPDATE idx.search_doc SET visivel = false WHERE tenant_id = %s", (self.tenant,))
        self.pesquisar("arroz")
        self.assertEqual(self.contado(), {})

    def test_o_dono_e_o_ensaio_da_loja_nao_contam(self) -> None:
        self.semente.execute("UPDATE platform.tenants SET owner_contact_id = %s WHERE id = %s", (self.contacto, self.tenant))
        self.assertEqual(self.pesquisar("arroz"), ["arroz"])
        self.assertEqual(self.contado(), {})
        self.contacto = factories.contacto(self.semente, self.tenant)
        canal = factories.canal(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s)",
            (self.tenant, self.contacto, canal))
        self.semente.execute("UPDATE platform.conversations SET is_test = true WHERE contact_id = %s", (self.contacto,))
        self.assertEqual(self.pesquisar("arroz"), ["arroz"])
        self.assertEqual(self.contado(), {})

    def test_desligada_ou_sem_tempo_de_sobra_nao_conta(self) -> None:
        self.assertEqual(self.pesquisar("arroz", contar=False), ["arroz"])
        self.assertEqual(self.pesquisar("arroz", timeout_ms=2 * self.contagem.TECTO_MS), ["arroz"])
        self.assertEqual(self.contado(), {})

    def test_uma_contagem_presa_nao_parte_a_pesquisa(self) -> None:
        """Outra transaccao tem a linha: a pesquisa responde a mesma, e a contagem perde-se."""
        self.pesquisar("arroz")
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        cursor = outra.cursor()
        cursor.execute("UPDATE dat.procura_dia SET vezes = vezes WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.pesquisar("arroz"), ["arroz"])
        outra.rollback()
        self.assertEqual(len(self.avisos), 1)
        self.sem_avisos = False
        self.assertEqual(self.contado()["termo", "arroz"], 1)
        self.pesquisar("arroz")
        self.assertEqual(self.contado()["termo", "arroz"], 2)


if __name__ == "__main__":
    unittest.main()
