"""As colunas do Medusa saem, e o `downgrade` repoe-as com os privilegios que tinham (KAM-417, revisao `0170`)."""

from __future__ import annotations

from tests.base import ComBase, alembic_ok, em_head, exigir_base_descartavel

#: A coluna, e se o `kamba_app` a podia alterar.
ANTES = [
    ("offer_terms", "medusa_variant_id", False),
    ("orders_mirror", "medusa_order_id", True),
    ("tenants", "medusa_merchant_id", True),
    ("tenants", "medusa_sales_channel_id", True),
]


class TestColunasDoMedusa(ComBase):
    def tearDown(self) -> None:
        super().tearDown()
        if not em_head():
            alembic_ok("upgrade", "head")

    def _colunas(self) -> list[tuple]:
        return [
            tuple(linha)
            for linha in self.consultar(
                "SELECT table_name::text, column_name::text, "
                "       has_column_privilege('kamba_app', 'platform.' || table_name, column_name, 'UPDATE') "
                "  FROM information_schema.columns "
                " WHERE table_schema = 'platform' AND starts_with(column_name, 'medusa') ORDER BY 1, 2"
            )
        ]

    def test_desce_e_sobe(self) -> None:
        exigir_base_descartavel()
        self.assertEqual(self._colunas(), [])
        alembic_ok("downgrade", "0163")
        self.assertEqual(self._colunas(), ANTES)
        alembic_ok("upgrade", "head")
        self.assertEqual(self._colunas(), [])
