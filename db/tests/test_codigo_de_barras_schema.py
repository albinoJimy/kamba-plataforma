"""O codigo de barras da oferta contra a base (KAM-385).

O que so uma base prova: que codigos aceita, a unicidade por loja, quem o escreve, e o `downgrade`
que recusa com codigos e, sem eles, desce e volta.
"""

from __future__ import annotations

import unittest

from tests import base, factories
from tests.base import VIOLACAO_DE_CHECK, VIOLACAO_DE_UNICIDADE, ComBase, alembic, alembic_ok
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_codigo_de_barras.py"))
OFERTA = (
    "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, currency, stock_modo, estado) "
    "VALUES (%s, %s, 'Camisa Azul', 'fixo', 500000, 'AOA', 'indicativo', 'rascunho')"
)
CODIGO = "UPDATE platform.offer_terms SET codigo_barras = %s WHERE tenant_id = %s AND sku = %s RETURNING sku"
UM = "4006381333931"


def _anterior() -> str:
    [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
    return linha.split('"')[1]


class TestCodigoDeBarras(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        for sku in ("camisa", "saia"):
            self.admin.execute(OFERTA, (self.tenant, sku))

    def por(self, codigo: str | None, sku: str = "camisa", tenant: object = None) -> None:
        self.admin.execute(CODIGO, (codigo, tenant or self.tenant, sku))
        self.assertEqual(self.admin.fetchone()[0], sku)

    def test_aceita_os_quatro_comprimentos_e_nenhum(self) -> None:
        for codigo in ("96385074", "036000291452", UM, "10614141000415", None):
            with self.subTest(codigo=codigo):
                self.por(codigo)

    def test_recusa_o_que_nao_e_um_codigo(self) -> None:
        for codigo in ("4006381333930", "400638133393", "", "0" * 13, "ABC12345", f" {UM}", f"{UM}\n", "4 006381 333931", "9" * 15):
            with self.subTest(codigo=codigo):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, CODIGO, (codigo, self.tenant, "camisa"))

    def test_e_unico_por_loja_tambem_com_o_zero_a_frente(self) -> None:
        outra = factories.tenant(self.admin)
        self.admin.execute(OFERTA, (outra, "camisa"))
        self.por("036000291452")
        self.por("036000291452", tenant=outra)
        for igual in ("036000291452", "0036000291452", "00036000291452"):
            with self.subTest(igual=igual):
                self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, CODIGO, (igual, self.tenant, "saia"))

    def test_um_arquivado_ou_apagado_larga_o_codigo(self) -> None:
        for larga in ("estado = 'arquivado'", "deleted_at = now()"):
            with self.subTest(larga=larga):
                self.admin.execute("SAVEPOINT antes")
                self.por(UM)
                self.admin.execute(
                    f"UPDATE platform.offer_terms SET {larga} WHERE tenant_id = %s AND sku = 'camisa'", (self.tenant,)
                )
                self.por(UM, "saia")
                self.admin.execute("ROLLBACK TO SAVEPOINT antes")

    def test_a_aplicacao_escreve_o_codigo_so_da_loja_dela(self) -> None:
        outra = factories.tenant(self.admin)
        for tenant, quantas in ((outra, 0), (self.tenant, 1)):
            with self.subTest(tenant=tenant):
                self.admin.execute("SET LOCAL ROLE kamba_app")
                factories.contexto(self.admin, tenant)
                self.admin.execute(CODIGO, (UM, self.tenant, "camisa"))
                self.assertEqual(len(self.admin.fetchall()), quantas)
                self.admin.execute("RESET ROLE")


class TestDowngradeDoCodigo(_ComLinhasGravadas):
    TABELAS = ("offer_terms",)

    def test_com_codigos_recusa_e_sem_eles_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        c.execute(OFERTA, (self.tenant, "camisa"))
        c.execute(CODIGO, (UM, self.tenant, "camisa"))
        conexao.commit()
        resultado = alembic("downgrade", _anterior())
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        c.execute(CODIGO, (None, self.tenant, "camisa"))
        conexao.commit()
        alembic_ok("downgrade", _anterior())
        try:
            c.execute("SELECT count(*) FROM information_schema.columns "
                      "WHERE table_name = 'offer_terms' AND column_name = 'codigo_barras'")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.rollback()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
