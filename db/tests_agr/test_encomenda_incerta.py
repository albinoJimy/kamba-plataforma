"""A encomenda que ficou sem resposta contra a base (KAM-440): o SQL do AGR, com a RLS e o papel dele.

O que se decide com ele mede-se em `services/agr/tests/test_encomenda_incerta.py`.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ligacao
from tests_agr.base import ComAgr

_RAIZ = Path(__file__).resolve().parents[2]
for _caminho in (_RAIZ / "libs" / "py-core" / "src", _RAIZ / "services" / "agr" / "src"):
    if str(_caminho) not in sys.path:
        sys.path.insert(0, str(_caminho))

from kamba_agr.encomenda_incerta import EncomendasIncertas, tentativa_id  # noqa: E402
from kamba_agr.eventos import incertas as i  # noqa: E402
from kamba_agr.eventos.envelope import ler_envelope  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402

#: Um id de mensagem do WhatsApp verdadeiro leva o telefone em base64, com numero ficticio.
WAMID = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggQUJDREVG"
DRAFT, CART = "a1b2c3d4-0000-4000-8000-000000000001", "C7H3Q9ABCDEFGHJKMNPQRSTVWX"
NUMERO = "K7H3Q1"


class TestIncertaNaBase(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self._limpar_eventos)
        self.conversa = self.criar_conversa()
        self.porta = EncomendasIncertas(None, lambda: ligacao.ligar("app"))

    def _limpar_eventos(self) -> None:
        for tenant in self._tenants:
            for tabela in ("agent_replies", "events_outbox", "evt_agregado_seq", "events_log"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))

    def anotar(self, turno: str = WAMID, versao: int = 2) -> None:
        c = self.conversa
        self.porta.anotar(
            tenant_id=c.tenant_id, contact_id=c.contact_id, conversation_id=c.conversation_id, turn_id=turno,
            draft_id=DRAFT, draft_version=versao, cart_id=CART,
        )

    def emitidos(self) -> list[dict]:
        self.semente.execute(
            "SELECT envelope FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'conversation.order_uncertain' ORDER BY agregado_seq",
            (self.conversa.tenant_id,),
        )
        return [e for (e,) in self.semente.fetchall()]

    def arquivar(self, envelope: dict) -> None:
        """O que a relay faz: do `outbox` para o `events_log`."""
        a = envelope["agregado"]
        self.semente.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
            " agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
            "VALUES (%s, %s, 1, %s, %s, %s, %s, %s, now(), 'P0', %s::jsonb)",
            (envelope["id"], envelope["tipo"], envelope["tenant_id"], a["tipo"], a["id"], a["seq"],
             envelope["ocorrido_em"], json.dumps(envelope)),
        )

    def na_app(self, trabalho, tenant_id: str | None = None):
        with tenant_guard.tx(self.ligar("app"), tenant_id or self.conversa.tenant_id) as cursor:
            return trabalho(cursor)

    def test_o_evento_leva_a_tentativa_e_nunca_o_id_da_mensagem(self) -> None:
        self.anotar()
        [envelope] = self.emitidos()
        c = self.conversa
        self.assertEqual(
            envelope["payload"],
            {
                "thread_id": c.thread_id, "conversation_id": c.conversation_id, "contact_id": c.contact_id,
                "tentativa_id": tentativa_id(WAMID), "draft_id": DRAFT, "draft_version": 2, "cart_id": CART,
            },
        )
        self.assertNotIn(WAMID, json.dumps(envelope))
        self.assertEqual(ler_envelope(envelope).agregado.id, c.conversation_id)

    def test_o_agr_recebe_o_evento(self) -> None:
        self.semente.execute(
            "SELECT consumer, activo FROM platform.evt_subscricoes WHERE tipo = 'conversation.order_uncertain'"
        )
        self.assertEqual([tuple(l) for l in self.semente.fetchall()], [("agr_vendedor", True)])

    def test_a_mais_nova_do_mesmo_rascunho_cala_a_anterior(self) -> None:
        self.anotar()
        self.anotar("wamid.outro-toque")
        self.anotar("wamid.outro-rascunho", versao=3)
        primeira, segunda, terceira = self.emitidos()
        # No `outbox`, e depois so no arquivo: a relay pode ir atrasada, e o `outbox` limpa-se.
        for onde in ("outbox", "arquivo"):
            with self.subTest(onde):
                self.assertEqual(
                    [self.na_app(lambda c, e=e: i.ha_mais_nova(c, ler_envelope(e))) for e in (primeira, segunda, terceira)],
                    [True, False, False],
                )
            if onde == "outbox":
                for envelope in (primeira, segunda, terceira):
                    self.arquivar(envelope)
                self.semente.execute(
                    "DELETE FROM platform.events_outbox WHERE tenant_id = %s", (self.conversa.tenant_id,)
                )
        outra = self.criar_conversa()
        self.assertFalse(self.na_app(lambda c: i.ha_mais_nova(c, ler_envelope(primeira)), outra.tenant_id))

    def test_o_numero_so_conta_dito_depois_da_falha_e_nesta_conversa(self) -> None:
        falha = datetime.now(timezone.utc)

        def dito(desde: datetime, numero: str = NUMERO, tenant: str | None = None) -> bool:
            return self.na_app(
                lambda c: i.numero_dito(
                    c, tenant_id=self.conversa.tenant_id, conversation_id=self.conversa.conversation_id,
                    desde=desde.isoformat(), numero=numero,
                ),
                tenant,
            )

        self.assertFalse(dito(falha))
        self.semente.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto) "
            "VALUES (%s, %s, %s, %s, 'whatsapp', %s)",
            (self.conversa.tenant_id, uuid.uuid4().hex, self.conversa.contact_id, self.conversa.conversation_id,
             f"Pedido n.º {NUMERO}."),
        )
        self.assertTrue(dito(falha - timedelta(minutes=1)))
        self.assertFalse(dito(falha + timedelta(minutes=1)))
        self.assertFalse(dito(falha - timedelta(minutes=1), "ZZZZZZ"))
        self.assertFalse(dito(falha - timedelta(minutes=1), tenant=self.criar_conversa().tenant_id))
