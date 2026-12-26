"""O que o lote de medicoes le do limite diario da loja de ensaio, contra o PostgreSQL (KAM-496)."""

from __future__ import annotations

import sys
from pathlib import Path

from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import TECTO_DIARIO, ComConfirmacaoManual

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import jornada, limite  # noqa: E402

MEIA_NOITE = "(date_trunc('day', now() AT TIME ZONE 'Africa/Luanda') AT TIME ZONE 'Africa/Luanda')"


class TestLimiteDoLote(ComConfirmacaoManual):
    def falta(self) -> int | None:
        # O tenant da loja de ensaio e uma constante; aqui fica o do ensaio, que se apaga no fim.
        self.semente.execute(limite.SQL.replace(jornada.TENANT, self.tenant))
        return self.semente.fetchone()[0]

    def confirmada(self, quando: str, decisao: str = "confirma") -> None:
        cobranca = self.criar_cobranca(self.tenant, self.conta, provider="manual", metodo="manual",
                                       order_id=self.criar_encomenda(self.tenant))
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
            f"valor_declarado_minor, valor_bate, decisao, criado_at) VALUES (%s, %s, 'confirmacao', %s, %s, %s, true, %s, {quando})",
            (self.tenant, cobranca, self.dono, f"ensaio-{cobranca}", VALOR, decisao))

    def test_conta_so_o_que_se_confirmou_hoje_em_luanda(self) -> None:
        self.assertEqual(self.falta(), TECTO_DIARIO)
        self.confirmada(f"{MEIA_NOITE} - interval '1 second'")
        self.confirmada("now()", decisao="retem")
        self.assertEqual(self.falta(), TECTO_DIARIO, "contou ontem, ou uma retida")
        self.confirmada(MEIA_NOITE)
        self.confirmada("now()")
        self.assertEqual(self.falta(), TECTO_DIARIO - 2 * VALOR)

    def test_sem_limite_nao_ha_numero(self) -> None:
        self.dar_limites(self.tenant, manual_daily_max_minor=None)
        self.assertIsNone(self.falta())
