"""A revisao da ficha do produto contra a base (KAM-388).

O que so uma base prova: o que o texto da ficha nao pode levar, quem o escreve, e o
`downgrade` que recusa com fichas do dono e, sem elas, desce e volta.
"""

from __future__ import annotations

import unittest

from tests import base, factories
from tests.base import VIOLACAO_DE_CHECK, ComBase, alembic, alembic_ok
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_ficha_do_produto.py"))
[POR_CORRIGIR] = sorted((base.DB / "migrations" / "versions").glob("*_ficha_por_corrigir.py"))
OFERTA = (
    "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, currency, stock_modo, estado) "
    "VALUES (%s, 'camisa', 'Camisa Azul', 'fixo', 500000, 'AOA', 'indicativo', 'rascunho')"
)
FICHA = (
    "UPDATE platform.offer_terms SET descricao = %s, caracteristicas = %s::text[], garantia = %s, "
    "ficha_origem = %s WHERE tenant_id = %s AND sku = 'camisa' RETURNING sku"
)


def _anterior(revisao=REVISAO) -> str:
    [linha] = [x for x in revisao.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
    return linha.split('"')[1]


class TestFichaDoProduto(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.admin.execute(OFERTA, (self.tenant,))

    def _valores(self, descricao=None, caracteristicas=(), garantia=None, origem="dono") -> tuple:
        return (descricao, list(caracteristicas), garantia, origem, self.tenant)

    def test_uma_ficha_aceita_o_que_uma_loja_escreve(self) -> None:
        for ficha in (
            {"descricao": "Camisa 100% algodão, corte direito. Lava a 30°."},
            {"descricao": "a" * 300},
            {"descricao": "Tecido europeu de 1ª qualidade, n.º 7"},
            {"descricao": "Não custa a lavar, e leva 5 kg"},
            {"caracteristicas": ["Marca: Kero", "Cor: Azul", "Dimensões: 1200 x 600 x 750 mm", "Tamanho: S, M, L"]},
            {"garantia": "12 meses, com factura"},
            {"caracteristicas": ["Bateria: 5000 mAh"], "garantia": "6 meses"},
            {},
            {"origem": None},
        ):
            with self.subTest(ficha=ficha):
                self.admin.execute(FICHA, self._valores(**ficha))
                self.assertEqual(self.admin.fetchone()[0], "camisa")

    def test_o_que_nao_sai_ao_cliente_nao_entra(self) -> None:
        for ficha in (
            {"descricao": "Ligue 923 456 789"},
            {"descricao": "Ligue 923-456-789"},
            {"descricao": "Custa 5000 Kz"},
            {"garantia": "Paga 100 kwanzas"},
            {"descricao": "Custa 5 euros"},
            {"descricao": "São 10 dólares"},
            {"descricao": "Preço: 5000"},
            {"descricao": "Tecido de 1ª.qualidade"},
            {"descricao": "Veja em loja.ao"},
            {"descricao": "https://loja"},
            {"descricao": "Primeira linha\nsegunda"},
            {"descricao": "*Promoção*"},
            {"descricao": "dois  espaços"},
            {"descricao": "a" * 301},
            {"garantia": "a" * 81},
            {"garantia": ""},
            {"caracteristicas": ["Sem dois pontos"]},
            {"caracteristicas": ["Contacto: 923456789"]},
            {"caracteristicas": ["Preço: 100 Kz"]},
            {"caracteristicas": ["Cor: Azul", None]},
            {"caracteristicas": ["Cor: Azul\nMarca"]},
            {"caracteristicas": ["Cor: " + "a" * 61]},
            {"caracteristicas": [f"Nome {n}: valor" for n in range(11)]},
            {"descricao": "a" * 300, "caracteristicas": [f"{'n' * 20}{n}: {'v' * 60}" for n in range(5)]},
            {"descricao": "Boa", "origem": None},
            {"descricao": "Boa", "origem": "cliente"},
        ):
            with self.subTest(ficha=ficha):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, FICHA, self._valores(**ficha))

    def test_a_aplicacao_escreve_a_ficha_so_da_loja_dela(self) -> None:
        outra = factories.tenant(self.admin)
        for tenant, quantas in ((outra, 0), (self.tenant, 1)):
            with self.subTest(tenant=tenant):
                self.admin.execute("SET LOCAL ROLE kamba_app")
                factories.contexto(self.admin, tenant)
                self.admin.execute(FICHA, self._valores(garantia="12 meses"))
                self.assertEqual(len(self.admin.fetchall()), quantas)
                self.admin.execute("RESET ROLE")


class TestFichaPorCorrigir(ComBase):
    """KAM-479: a marca com que a re-analise cala uma ficha."""

    def test_a_aplicacao_marca_so_a_da_loja_dela(self) -> None:
        admin = self.ligar("admin").cursor()
        a, b = factories.tenant(admin), factories.tenant(admin)
        for tenant in (a, b):
            admin.execute(OFERTA, (tenant,))
        marcar = "UPDATE platform.offer_terms SET ficha_recusada_at = now() RETURNING tenant_id::text"
        admin.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(admin, a)
        admin.execute(marcar)
        self.assertEqual([tuple(l) for l in admin.fetchall()], [(a,)])


class TestDowngradeDaFichaPorCorrigir(_ComLinhasGravadas):
    TABELAS = ("offer_terms",)

    def test_com_uma_ficha_calada_recusa_e_sem_ela_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        c.execute(OFERTA, (self.tenant,))
        c.execute("UPDATE platform.offer_terms SET ficha_recusada_at = now() WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        resultado = alembic("downgrade", _anterior(POR_CORRIGIR))
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {POR_CORRIGIR.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        c.execute("UPDATE platform.offer_terms SET ficha_recusada_at = NULL WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        alembic_ok("downgrade", _anterior(POR_CORRIGIR))
        try:
            c.execute("SELECT count(*) FROM information_schema.columns "
                      "WHERE table_name = 'offer_terms' AND column_name = 'ficha_recusada_at'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


class TestDowngradeDaFicha(_ComLinhasGravadas):
    TABELAS = ("offer_terms",)

    def test_com_fichas_do_dono_recusa_e_sem_elas_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        c.execute(OFERTA, (self.tenant,))
        c.execute(FICHA, (None, [], "12 meses", "dono", self.tenant))
        conexao.commit()
        resultado = alembic("downgrade", _anterior())
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        # A que veio da importacao do catalogo continua na ingestao, e nao impede a descida.
        c.execute(FICHA, (None, [], "12 meses", "ingestao", self.tenant))
        conexao.commit()
        alembic_ok("downgrade", _anterior())
        try:
            c.execute("SELECT count(*) FROM information_schema.columns "
                      "WHERE table_name = 'offer_terms' AND column_name = 'ficha_origem'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
