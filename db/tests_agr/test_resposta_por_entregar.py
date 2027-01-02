"""KAM-680: uma resposta que o `outbound` ja tratou, sem a entregar, nao prende as instrucoes de pagamento.

O que se faz com o sinal mede-se em `services/agr/tests/test_espera_pela_resposta.py`.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from tests import factories
from tests_agr.base import ComAgr, Conversa

_RAIZ = Path(__file__).resolve().parents[2]
for _caminho in (_RAIZ / "libs" / "py-core" / "src", _RAIZ / "services" / "agr" / "src"):
    if str(_caminho) not in sys.path:
        sys.path.insert(0, str(_caminho))

from kamba_agr import saida  # noqa: E402
from kamba_agr.eventos.consultas import SQL_CONVERSA_DO_CONTACTO, TECTO_DA_ESPERA_S  # noqa: E402
from kamba_core.eventos.consumo import SQL_MARCAR_CONSUMIDO  # noqa: E402


class TestRespostaPorEntregar(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self.eventos: list[str] = []
        self.addCleanup(self._limpar_eventos)
        self.conversa = self.criar_conversa()
        self.app = self.ligar("app")

    def _limpar_eventos(self) -> None:
        for tenant in self._tenants:
            for tabela in ("agent_replies", "events_consumed", "events_outbox", "evt_agregado_seq"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
        self.semente.execute("DELETE FROM platform.events_log WHERE event_id = ANY(%s::uuid[])", (self.eventos,))

    def na_app(self, trabalho, tenant_id: str):
        cursor = self.app.cursor()
        try:
            factories.contexto(cursor, tenant_id)
            resultado = trabalho(cursor)
            self.app.commit()
            return resultado
        finally:
            self.app.rollback()
            cursor.close()

    def responder(self, conversa: Conversa | None = None) -> tuple[str, str]:
        """Grava uma resposta pela porta do AGR e publica-a no arquivo, como o publicador."""
        c = conversa or self.conversa
        estado = {
            "tenant_id": c.tenant_id, "contact_id": c.contact_id, "conversation_id": c.conversation_id,
            "thread_id": f"{c.tenant_id}:{c.contact_id}",
        }
        reply_id = self.na_app(
            lambda cursor: saida.gravar_resposta(
                cursor, estado, "O pedido ficou registado.", chave=f"ensaio:{uuid.uuid4()}",
                turno_iniciado_em=datetime.now(timezone.utc),
            ),
            c.tenant_id,
        )
        self.semente.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
            " agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
            "SELECT event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, agregado_seq, "
            "       (envelope->>'ocorrido_em')::timestamptz, (envelope->>'registado_em')::timestamptz, 'P0', envelope "
            "  FROM platform.events_outbox WHERE envelope->'payload'->>'reply_id' = %s RETURNING event_id::text",
            (reply_id,),
        )
        [(event_id,)] = self.semente.fetchall()
        self.eventos.append(event_id)
        return reply_id, event_id

    def tratar(self, event_id: str, *, consumidor: str = "outbound", conversa: Conversa | None = None) -> None:
        c = conversa or self.conversa
        self.na_app(
            lambda cursor: cursor.execute(
                SQL_MARCAR_CONSUMIDO, (consumidor, event_id, c.tenant_id, "conversation", c.conversation_id, 1)
            ),
            c.tenant_id,
        )

    def por_entregar(self) -> bool:
        c = self.conversa

        def ler(cursor) -> bool:
            cursor.execute(SQL_CONVERSA_DO_CONTACTO, (c.tenant_id, c.contact_id, c.conversation_id))
            return cursor.fetchone()[3]

        return self.na_app(ler, c.tenant_id)

    def test_uma_resposta_por_tratar_prende_e_uma_ja_tratada_nao(self) -> None:
        self.assertFalse(self.por_entregar())
        _, evento = self.responder()
        self.assertTrue(self.por_entregar())
        self.tratar(evento)
        self.assertFalse(self.por_entregar(), "recusada pela Meta ou calada: nao ha mais nada a esperar")

    def test_so_conta_o_recibo_do_envio_e_o_dessa_resposta(self) -> None:
        _, primeira = self.responder()
        _, segunda = self.responder()
        # A de depois, e nao a primeira: o evento da primeira e anterior a segunda, e a hora ja o excluia.
        self.tratar(segunda)
        self.assertTrue(self.por_entregar(), "a primeira ainda esta a caminho")
        # O consumidor do painel da o recibo de todas, e nao envia nada pelo WhatsApp.
        self.tratar(primeira, consumidor="painel")
        self.assertTrue(self.por_entregar())
        self.tratar(primeira)
        self.assertFalse(self.por_entregar())

    def test_a_entregue_e_a_antiga_continuam_a_nao_prender(self) -> None:
        entregue, _ = self.responder()
        self.semente.execute("UPDATE platform.agent_replies SET entregue_at = now() WHERE reply_id = %s", (entregue,))
        self.assertFalse(self.por_entregar())
        antiga, _ = self.responder()
        self.semente.execute(
            "UPDATE platform.agent_replies SET criado_at = now() - make_interval(secs => %s) WHERE reply_id = %s",
            (TECTO_DA_ESPERA_S + 1, antiga),
        )
        self.assertFalse(self.por_entregar())


if __name__ == "__main__":
    import unittest

    unittest.main()
