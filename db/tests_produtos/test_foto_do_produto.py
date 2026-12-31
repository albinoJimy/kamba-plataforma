"""A fotografia do produto, da escrita do COM ao que o assistente le, contra um PostgreSQL real (KAM-362)."""

from __future__ import annotations

import json
import uuid

import ligacao

from tests_produtos import consultas
from tests_produtos.test_ajuda import ComLoja


def _chave(tenant: str) -> str:
    return f"t/{tenant}/produto/2026/12/{uuid.uuid4()}"


class TestFotoDoProduto(ComLoja):
    def gravar(self, tenant: str, sku: str, foto: str) -> None:
        c = self.cursor_app(tenant)
        q = consultas.SQL_GRAVAR_FOTO
        c.execute(q.sql, q.args(tenant, sku, foto))
        c.connection.commit()

    def fotos(self, tenant: str) -> dict[str, str | None]:
        self.semente.execute("SELECT sku, foto_ref FROM platform.offer_terms WHERE tenant_id = %s", (tenant,))
        return {str(sku): foto for sku, foto in self.semente.fetchall()}

    def test_grava_se_so_na_loja_dela_e_num_produto_a_venda(self) -> None:
        outra = self.tenant_em("ativo")
        for tenant in (self.loja, outra):
            self.criar_oferta(tenant, sku="cam-1", nome="Camisa azul")
        self.criar_oferta(self.loja, sku="fora", nome="Camisa preta")
        self.criar_oferta(self.loja, sku="parado", nome="Camisa verde")
        self.semente.execute(
            "UPDATE platform.offer_terms SET deleted_at = now() WHERE tenant_id = %s AND sku = 'fora'", (self.loja,)
        )
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'parado'", (self.loja,)
        )
        foto = _chave(self.loja)
        for sku in ("cam-1", "fora", "parado"):
            self.gravar(self.loja, sku, foto)
        self.assertEqual((self.fotos(self.loja), self.fotos(outra)), ({"cam-1": foto, "fora": None, "parado": None}, {"cam-1": None}))

    def test_todas_as_pesquisas_trazem_a_de_cada_artigo_e_nada_onde_nao_ha(self) -> None:
        self.moda()
        esperadas = {sku: _chave(self.loja) for sku in ("cam-001", "cam-002", "cam-003", "saia-1")}
        for sku, foto in esperadas.items():
            self.gravar(self.loja, sku, foto)
        cinto = {"cinto-1": None}
        for nome, texto, filtros, opcoes in (
            ("simples", "camisa azul branca preta saia cinto couro", {}, {"com_filtros": False}),
            ("com os esgotados no fim", "camisa azul", {}, {"com_filtros": False, "esgotados_no_fim": True}),
            ("com filtros", "camisa até 20 mil", {}, {"esgotados_no_fim": True}),
            ("pela referencia", "cam-002", {}, {}),
            ("pelo codigo", "CAM002", {}, {"com_codigo": True}),
            ("alternativas", "x", {"alternativas_a": "cam-001"}, {}),
            ("sugestoes", "x", {"sugestoes_para": json.dumps(["cam-002"])}, {}),
        ):
            with self.subTest(pesquisa=nome):
                candidatos = self.pedir(texto, filtros, **opcoes)["candidatos"]
                self.assertTrue(candidatos)
                self.assertEqual({c["sku"]: c["media_ref"] for c in candidatos},
                                 {c["sku"]: {**esperadas, **cinto}[c["sku"]] for c in candidatos})

    def test_a_pesquisa_por_descricao_tambem_a_traz(self) -> None:
        self.produto("frio", "Frigorífico Hisense 90 L", 180_000)
        foto = _chave(self.loja)
        self.gravar(self.loja, "frio", foto)
        [achado] = self.pedir("tem geleira?", por_descricao=True)["candidatos"]
        self.assertEqual((achado["sku"], achado["media_ref"]), ("frio", foto))

    def test_o_assistente_le_a_de_um_artigo_a_venda_e_so_da_loja_dele(self) -> None:
        from kamba_agr.foto_do_produto import FotosDoProduto

        outra = self.tenant_em("ativo")
        self.criar_oferta(self.loja, sku="cam-1", nome="Camisa azul")
        self.criar_oferta(outra, sku="cam-1", nome="Camisa azul")
        foto = _chave(self.loja)
        self.gravar(self.loja, "cam-1", foto)
        fotos = FotosDoProduto(lambda: ligacao.ligar("app"))
        self.assertEqual(fotos.ler(tenant_id=self.loja, sku="cam-1"), foto)
        self.assertIsNone(fotos.ler(tenant_id=outra, sku="cam-1"))
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'cam-1'", (self.loja,)
        )
        self.assertIsNone(fotos.ler(tenant_id=self.loja, sku="cam-1"))

    def test_o_assistente_le_os_nomes_dos_artigos_a_venda_e_so_da_loja_dele(self) -> None:
        """KAM-604: os que nao se escondem a quem classifica."""
        from kamba_agr.nomes_dos_artigos import NENHUM, NomesDosArtigos

        outra = self.tenant_em("ativo")
        self.criar_oferta(self.loja, sku="rel-1", nome="Relógio Epson")
        self.criar_oferta(outra, sku="rel-1", nome="Relógio Puma")
        self.criar_oferta(self.loja, sku="parado", nome="Coluna Sony")
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'parado'", (self.loja,)
        )
        avisos: list[bool] = []
        nomes = NomesDosArtigos(lambda: ligacao.ligar("app"), aviso=lambda: avisos.append(True))
        texto = "tem Epson, Puma ou Sony?"
        self.assertEqual(nomes.ditos(self.loja, texto).soltas, ("epson",))
        self.assertEqual(nomes.ditos(outra, texto).soltas, ("puma",))
        self.assertEqual(nomes.ditos(str(uuid.uuid4()), texto), NENHUM)
        self.assertEqual(avisos, [])
