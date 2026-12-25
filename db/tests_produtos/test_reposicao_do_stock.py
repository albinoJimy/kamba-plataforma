"""O SQL com que o lote de medicoes repoe o stock da loja de ensaio, contra o PostgreSQL (KAM-486)."""

from __future__ import annotations

import sys
from pathlib import Path

from tests_produtos.base import ComOfertas

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import jornada, reposicao  # noqa: E402


class TestReposicao(ComOfertas):
    def setUp(self) -> None:
        super().setUp()
        self.tenant, self.outra = self.criar_tenant(), self.criar_tenant()

    def oferta(self, sku: str, quantidade: int | None, reservada: int = 0, *, tenant: str | None = None, **mais) -> None:
        self.criar_oferta(tenant or self.tenant, sku=sku, **mais)
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = %s, stock_reservada = %s WHERE tenant_id = %s AND sku = %s",
            (quantidade, reservada, tenant or self.tenant, sku),
        )

    def stock(self, tenant: str) -> dict[str, tuple]:
        self.semente.execute(
            "SELECT sku, stock_quantidade, stock_reservada FROM platform.offer_terms WHERE tenant_id = %s", (tenant,))
        return {sku: (quantidade, reservada) for sku, quantidade, reservada in self.semente.fetchall()}

    def repor(self) -> tuple:
        # O tenant da loja de ensaio e uma constante; aqui fica o do ensaio, que se apaga no fim.
        self.semente.execute(reposicao.SQL.replace(jornada.TENANT, self.tenant))
        return tuple(self.semente.fetchone())

    def test_so_sobe_ate_vinte_livres_e_nao_toca_no_resto(self) -> None:
        self.oferta("stg-esgotado", 11, 11)
        self.oferta("stg-abaixo", 5)
        self.oferta("stg-com-reservas", 24, 5)
        self.oferta("stg-certo", 23, 3)
        self.oferta("stg-acima", 100, 2)
        self.oferta("stg-por-declarar", None, stock_modo="indicativo")
        self.oferta("stg-rascunho", 1, estado="rascunho")
        self.oferta("med-390-rascunho", 1)
        self.oferta("stg-abaixo", 5, tenant=self.outra)
        self.assertEqual(self.repor(), (6, "stg-abaixo,stg-com-reservas,stg-esgotado,stg-por-declarar"))
        self.assertEqual(self.stock(self.tenant), {
            "stg-esgotado": (31, 11), "stg-abaixo": (20, 0), "stg-com-reservas": (25, 5), "stg-certo": (23, 3),
            "stg-acima": (100, 2), "stg-por-declarar": (20, 0), "stg-rascunho": (1, 0), "med-390-rascunho": (1, 0)})
        self.assertEqual(self.stock(self.outra), {"stg-abaixo": (5, 0)})
        self.assertEqual(self.repor(), (6, ""), "a segunda vez nao tem o que subir")

    def test_nao_emite_eventos_de_onde_saia_um_aviso_ao_dono(self) -> None:
        self.oferta("stg-esgotado", 11, 11)
        contar = "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s"
        self.semente.execute(contar, (self.tenant,))
        antes = self.semente.fetchone()[0]
        self.assertEqual(self.repor(), (1, "stg-esgotado"))
        self.semente.execute(contar, (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], antes)

    def test_uma_loja_sem_artigos_diz_zero(self) -> None:
        self.assertEqual(self.repor(), (0, ""))
