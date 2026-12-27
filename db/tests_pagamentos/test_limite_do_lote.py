"""O que o lote de medicoes le do limite diario e da limitacao da loja de ensaio, contra o PostgreSQL (KAM-496, KAM-528)."""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import TECTO_DIARIO, ComConfirmacaoManual

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import jornada, limite, stock  # noqa: E402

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

    def test_antes_de_confirmar_espera_o_que_falta_a_encomenda(self) -> None:
        """O `dar_tempo` do guiao: a encomenda nova espera, e a que ja tem idade nao."""
        texto = stock.MEDICAO
        espaco = {"TENANT": self.tenant}
        exec(texto[texto.index("def dar_tempo("):texto.index("def oferta(")], espaco)  # noqa: S102 - o guiao e nosso
        encomenda = self.criar_encomenda(self.tenant)
        for segundos, minimo, maximo in ((3, 2, 4), (0, 0, 1)):
            espaco["SEGUNDOS_ATE_CONFIRMAR"] = segundos
            inicio = time.monotonic()
            self.semente.execute(espaco["dar_tempo"]("o.id = '%s'" % encomenda))
            self.assertTrue(minimo <= time.monotonic() - inicio <= maximo, segundos)

    def limitada(self) -> bool:
        self.semente.execute(limite.SQL_DA_LIMITACAO.replace(jornada.TENANT, self.tenant))
        return self.semente.fetchone()[0]

    def sancionar(self, chave: str, origem: str, motivo: str, autor: str, caso: str | None = None, recurso_de: str | None = None,
                  passo: str = "limitacao") -> str:
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, case_id, "
            "recurso_de, recurso_estado) VALUES (%s, %s, %s, %s, 'ensaio', %s, %s, %s, %s, %s) RETURNING id::text",
            (self.tenant, chave, passo, origem, motivo, autor, caso, recurso_de, "provido" if recurso_de else None))
        return self.semente.fetchone()[0]

    def test_limitada_ate_um_recurso_ser_provido(self) -> None:
        self.assertFalse(self.limitada())
        self.sancionar("auto:aviso:1", "automatica", "conduta_em_analise", "sistema:1.0.0", passo="aviso")
        self.assertFalse(self.limitada(), "um aviso nao recusa produtos")
        limitacao = self.sancionar("auto:limitacao:1", "automatica", "actividade_limitada", "sistema:1.0.0")
        self.assertTrue(self.limitada())
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, recomendacao, "
            "sla_alerta_at, sla_due_at) VALUES ('trust', %s, %s, 'ensaio', 'nao_foi_possivel_validar', 'rejeitar', "
            "now() + interval '19 hours', now() + interval '24 hours') RETURNING id::text",
            (self.tenant, f"sancao_suspensao:{uuid.uuid4().hex[:12]}"))
        caso = self.semente.fetchone()[0]
        self.sancionar(f"recurso:{limitacao}", "humana", "recurso_aceite", str(uuid.uuid4()), caso, limitacao)
        self.assertFalse(self.limitada())
