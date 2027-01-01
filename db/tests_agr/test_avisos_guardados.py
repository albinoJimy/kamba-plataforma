"""Os avisos guardados contra a base (KAM-475): o SQL do `guardados.py`, a RLS e a atomicidade.

O que se decide com eles mede-se em `services/agr/tests/test_avisos_guardados.py`; aqui prova-se
que as instrucoes correm, que uma loja nao ve as da outra, e que a marca e o aviso vivem ou morrem
juntos.
"""

from __future__ import annotations

import json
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

from kamba_agr.eventos import guardados as g  # noqa: E402
from kamba_agr.eventos import turnos  # noqa: E402
from kamba_agr.eventos.consumo import LigacaoDoConsumo  # noqa: E402
from kamba_agr.eventos.envelope import ler_envelope  # noqa: E402
from kamba_agr.eventos.handlers import ConversaNaoEncontrada  # noqa: E402
from kamba_core.eventos.consumo import SQL_MARCAR_CONSUMIDO  # noqa: E402

CONSUMIDOR = "agr_vendedor"
#: 11:00 em Luanda.
DE_DIA = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


class TestGuardadosNaBase(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self._eventos: list[str] = []
        # Corre antes do `_limpar` da base: as linhas apontam para a conversa e o contacto.
        self.addCleanup(self._limpar_guardados)
        self.conversa = self.criar_conversa(modo="humano")
        self.app = self.ligar("app")

    def _limpar_guardados(self) -> None:
        for tenant in self._tenants:
            for tabela in ("held_notices", "agent_replies", "events_consumed", "events_outbox", "evt_agregado_seq"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
        self.semente.execute("DELETE FROM platform.events_log WHERE event_id = ANY(%s::uuid[])", (self._eventos,))

    def evento(self, conversa: Conversa, tipo: str = "order.paid", order_id: str | None = None):
        """Um evento no arquivo, com o envelope que o AGR le."""
        agora = datetime.now(timezone.utc).isoformat()
        event_id, order_id = str(uuid.uuid4()), order_id or str(uuid.uuid4())
        self._eventos.append(event_id)
        envelope = {
            "id": event_id, "tipo": tipo, "versao": 1, "tenant_id": conversa.tenant_id,
            "ocorrido_em": agora, "registado_em": agora, "produtor": "ensaio@0",
            "agregado": {"tipo": "order", "id": order_id, "seq": 1},
            "correlacao_id": None, "causa_id": None, "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
            "classe_pii": "P0", "finalidades": ["transacao"],
            "payload": {"order_id": order_id, "valor_minor": 100, "currency": "AOA", "paga_via": "provider_autenticado"},
        }
        self.semente.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, "
            " agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
            "VALUES (%s, %s, 1, %s, 'order', %s, 1, now(), now(), 'P0', %s::jsonb)",
            (event_id, tipo, conversa.tenant_id, order_id, json.dumps(envelope)),
        )
        return ler_envelope(envelope)

    def na_app(self, tenant_id: str, trabalho, *, confirmar: bool = True):
        cursor = self.app.cursor()
        try:
            factories.contexto(cursor, tenant_id)
            resultado = trabalho(cursor)
        except Exception:
            self.app.rollback()
            raise
        finally:
            cursor.close()
        self.app.commit() if confirmar else self.app.rollback()
        return resultado

    def guardar(
        self, envelope, conversa: Conversa | None = None, *, confirmar: bool = True, modo: str = "humano",
        agora: datetime = DE_DIA,
    ) -> None:
        c = conversa or self.conversa

        def trabalho(cursor) -> None:
            cursor.execute(
                SQL_MARCAR_CONSUMIDO,
                (CONSUMIDOR, envelope.id, c.tenant_id, "order", envelope.id, 1),
            )
            g.guardar(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, envelope=envelope, contact_id=c.contact_id,
                conversa=turnos.Conversa(c.conversation_id, modo, False), agora=agora,
            )

        self.na_app(c.tenant_id, trabalho, confirmar=confirmar)

    def ler(self, conversa: Conversa | None = None, tenant_id: str | None = None):
        c = conversa or self.conversa
        return self.na_app(
            tenant_id or c.tenant_id,
            lambda cursor: g.ler_guardados(
                cursor, tenant_id=c.tenant_id, consumidor=CONSUMIDOR, conversation_id=c.conversation_id
            ),
        )

    def linhas(self) -> list[tuple]:
        self.semente.execute(
            "SELECT event_id::text, estado, motivo, nota_at IS NOT NULL FROM platform.held_notices "
            " WHERE tenant_id = %s ORDER BY criado_at",
            (self.conversa.tenant_id,),
        )
        return [tuple(l) for l in self.semente.fetchall()]

    def contar(self, tabela: str, onde: str = "") -> int:
        self.semente.execute(
            f"SELECT count(*) FROM platform.{tabela} WHERE tenant_id = %s {onde}", (self.conversa.tenant_id,)
        )
        return int(self.semente.fetchone()[0])

    # ------------------------------------------------------------------

    def test_guarda_le_e_emite_o_evento_que_o_vem_buscar(self) -> None:
        envelope = self.evento(self.conversa)
        self.guardar(envelope)
        [aviso] = self.ler()
        self.assertEqual((aviso.event_id, aviso.tipo, aviso.com_nota, aviso.supressoes), (envelope.id, "order.paid", False, 0))
        self.assertEqual(aviso.order_id, envelope.payload["order_id"])
        self.assertEqual(aviso.envelope, envelope)
        self.semente.execute(
            "SELECT envelope->'payload' FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'conversation.notice_held'",
            (self.conversa.tenant_id,),
        )
        [(payload,)] = self.semente.fetchall()
        self.assertEqual(
            payload,
            {
                "thread_id": self.conversa.thread_id,
                "conversation_id": self.conversa.conversation_id,
                "contact_id": self.conversa.contact_id,
            },
        )

    def test_sem_a_marca_nao_ha_aviso_nem_evento(self) -> None:
        """Uma falha a meio desfaz os tres: o evento repete-se inteiro."""
        self.guardar(self.evento(self.conversa), confirmar=False)
        self.assertEqual(
            (self.contar("events_consumed"), self.contar("held_notices"), self.contar("events_outbox")), (0, 0, 0)
        )

    def test_uma_loja_nao_ve_nem_muda_os_da_outra(self) -> None:
        outra = self.criar_conversa(modo="humano")
        envelope = self.evento(self.conversa)
        self.guardar(envelope)
        self.assertEqual(self.ler(tenant_id=outra.tenant_id), ())
        self.na_app(
            outra.tenant_id,
            lambda _c: g.mudar(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, tenant_id=self.conversa.tenant_id,
                event_id=envelope.id, estado=g.CALADO, motivo=g.MOTIVO_JA_NAO_E,
            ),
        )
        self.assertEqual([l[1] for l in self.linhas()], ["guardado"])

    def test_o_que_sai_leva_os_outros_do_pedido_menos_a_pergunta_da_falta(self) -> None:
        pedido = str(uuid.uuid4())
        pago, falta, pronto = (
            self.evento(self.conversa, tipo, pedido)
            for tipo in ("order.paid", "order.exception", "order.preparation_changed")
        )
        de_outro = self.evento(self.conversa)
        for envelope in (pago, falta, pronto, de_outro):
            self.guardar(envelope)
        self.na_app(
            self.conversa.tenant_id,
            lambda _c: g.saiu(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, tenant_id=self.conversa.tenant_id,
                event_id=pronto.id, tipo=pronto.tipo, order_id=pedido,
            ),
        )
        estados = {l[0]: l[1:3] for l in self.linhas()}
        self.assertEqual(
            [estados[e.id] for e in (pago, falta, pronto, de_outro)],
            [
                ("calado", "substituido"), ("guardado", "modo_humano"), ("enviado", "conversa_voltou"),
                ("guardado", "modo_humano"),
            ],
        )

    def test_um_expirado_leva_a_hora_de_sair_e_conta_o_que_falta(self) -> None:
        envelope = self.evento(self.conversa, "order.expired")
        self.guardar(envelope, modo="bot", agora=datetime.now(timezone.utc).replace(microsecond=0))
        [aviso] = self.ler()
        self.assertEqual([l[1] for l in self.linhas()], ["guardado"])
        self.assertGreater(aviso.falta_s, 0)
        # Um pago guardado nao tem hora: sai logo que a conversa voltar.
        self.guardar(self.evento(self.conversa))
        self.assertEqual([a.falta_s is None for a in self.ler()], [False, True])

    def test_os_que_saem_juntos_e_os_que_esperam_pela_manha(self) -> None:
        leva, junto, espera = (self.evento(self.conversa, "order.expired") for _ in range(3))
        for envelope in (leva, junto, espera):
            self.guardar(envelope, modo="bot")
        #: Um passo antigo do pedido que vai junto: a mensagem do fim torna-o escusado.
        pronto = self.evento(self.conversa, "order.preparation_changed", junto.payload["order_id"])
        self.guardar(pronto)
        do_junto = next(a for a in self.ler() if a.event_id == junto.id)
        de_noite = datetime(2026, 12, 24, 21, 0, tzinfo=timezone.utc)

        def trabalho(_c) -> None:
            comum = {"consumidor": CONSUMIDOR, "tenant_id": self.conversa.tenant_id}
            bd = LigacaoDoConsumo(self.app)
            g.juntar(bd, aviso=do_junto, junto_a=leva.id, **comum)
            g.esperar_pela_manha(bd, event_ids=[espera.id], agora=de_noite, **comum)

        self.na_app(self.conversa.tenant_id, trabalho)
        self.semente.execute(
            "SELECT event_id::text, estado, motivo, junto_a::text, sai_apos FROM platform.held_notices "
            " WHERE tenant_id = %s", (self.conversa.tenant_id,),
        )
        linhas = {l[0]: tuple(l[1:]) for l in self.semente.fetchall()}
        self.assertEqual(linhas[junto.id][:3], ("enviado", "conversa_voltou", leva.id))
        self.assertEqual(linhas[pronto.id][:2], ("calado", "substituido"))
        self.assertEqual(
            linhas[espera.id],
            ("guardado", "horas_de_silencio", None, datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc)),
        )

    def test_sem_conversa_so_se_guarda_o_do_contacto_desta_loja(self) -> None:
        """KAM-478. O contacto de outra loja levanta, e a marca do consumo nao fica."""
        outra = self.criar_conversa()
        envelope = self.evento(self.conversa)

        def guarda(contacto: str) -> None:
            self.na_app(
                self.conversa.tenant_id,
                lambda _c: g.sem_conversa(
                    LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, envelope=envelope, contact_id=contacto
                ),
            )

        with self.assertRaises(ConversaNaoEncontrada):
            guarda(outra.contact_id)
        # Nem o que se fundiu noutro: esse tem conversa, e e a do que ficou.
        self.semente.execute(
            "INSERT INTO platform.contacts (tenant_id, merged_into, merged_at) VALUES (%s, %s, now()) RETURNING contact_id::text",
            (self.conversa.tenant_id, self.conversa.contact_id),
        )
        with self.assertRaises(ConversaNaoEncontrada):
            guarda(self.semente.fetchone()[0])
        self.assertEqual(self.linhas(), [])
        for _ in range(2):
            guarda(self.conversa.contact_id)
        self.assertEqual(self.linhas(), [(envelope.id, "por_avisar", "sem_conversa", False)])
        # Escreveu depois, e um aviso mais novo do mesmo pedido saiu: o antigo cala-se.
        self.na_app(
            self.conversa.tenant_id,
            lambda _c: g.saiu(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, tenant_id=self.conversa.tenant_id,
                event_id=str(uuid.uuid4()), tipo="order.paid", order_id=envelope.payload["order_id"],
            ),
        )
        self.assertEqual(self.linhas(), [(envelope.id, "calado", "substituido", False)])
        # E a base nao aceita um aviso a espera de uma conversa que nao ha.
        with self.assertRaises(Exception):
            self.na_app(
                self.conversa.tenant_id,
                lambda cursor: cursor.execute(
                    "UPDATE platform.held_notices SET estado = 'guardado' WHERE event_id = %s", (envelope.id,)
                ),
            )

    def test_um_pago_nao_apaga_o_pronto_por_avisar_e_uma_fusao_nao_perde_o_guardado(self) -> None:
        pedido = str(uuid.uuid4())
        pronto = self.evento(self.conversa, "order.preparation_changed", pedido)
        self.guardar(pronto)
        self.na_app(
            self.conversa.tenant_id,
            lambda _c: g.saiu(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, tenant_id=self.conversa.tenant_id,
                event_id=str(uuid.uuid4()), tipo="order.paid", order_id=pedido,
            ),
        )
        self.assertEqual([l[1] for l in self.linhas()], ["guardado"])
        # Numa fusao a conversa muda de contacto, e a linha guardada fica com o antigo.
        c = self.conversa
        self.assertEqual([a.event_id for a in self.ler(Conversa(c.tenant_id, str(uuid.uuid4()), c.canal_id, c.conversation_id))], [pronto.id])

    def test_a_nota_fica_e_um_aviso_que_volta_a_guardar_se_perde_a(self) -> None:
        envelope = self.evento(self.conversa)
        self.guardar(envelope)
        self.na_app(
            self.conversa.tenant_id,
            lambda _c: g.anotar(
                LigacaoDoConsumo(self.app), consumidor=CONSUMIDOR, tenant_id=self.conversa.tenant_id,
                event_ids=[envelope.id],
            ),
        )
        self.assertEqual([a.com_nota for a in self.ler()], [True])
        self.na_app(
            self.conversa.tenant_id,
            lambda cursor: g.ficou_por_avisar(
                cursor, consumidor=CONSUMIDOR, envelope=envelope, contact_id=self.conversa.contact_id,
                conversation_id=self.conversa.conversation_id,
            ),
        )
        self.assertEqual(self.linhas(), [(envelope.id, "por_avisar", "janela_fechada", False)])
        self.assertEqual(self.ler(), ())

    def test_a_mensagem_por_responder_acaba_com_a_resposta_ou_com_o_tempo(self) -> None:
        def por_responder() -> bool:
            return self.na_app(
                self.conversa.tenant_id,
                lambda cursor: g.mensagem_por_responder(
                    cursor, tenant_id=self.conversa.tenant_id, conversation_id=self.conversa.conversation_id
                ),
            )

        self.assertTrue(por_responder())
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - make_interval(secs => %s) WHERE id = %s",
            (g.TECTO_DA_RESPOSTA_S + 1, self.conversa.conversation_id),
        )
        self.assertFalse(por_responder())
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '5 seconds' WHERE id = %s",
            (self.conversa.conversation_id,),
        )
        self.assertTrue(por_responder())
        self.semente.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes) "
            "VALUES (%s, %s, %s, %s, 'whatsapp', 'Ola.', '[]'::jsonb)",
            (self.conversa.tenant_id, f"ensaio:{uuid.uuid4()}", self.conversa.contact_id, self.conversa.conversation_id),
        )
        self.assertFalse(por_responder())

    def test_o_que_a_loja_ja_tratou_nao_fica_por_responder(self) -> None:
        """KAM-634: a loja devolve a conversa, e a mensagem de antes era para o colega."""
        passagem = self.abrir_handoff(self.conversa)

        def por_responder(mensagem_ha: int, devolvida_ha: int, estado: str = "resumed") -> bool:
            self.semente.execute(
                "UPDATE platform.conversations SET last_inbound_at = now() - make_interval(secs => %s) WHERE id = %s",
                (mensagem_ha, self.conversa.conversation_id),
            )
            self.semente.execute(
                "UPDATE platform.handoffs SET status = %s, resumed_at = now() - make_interval(secs => %s) "
                " WHERE handoff_id = %s",
                (estado, devolvida_ha, passagem),
            )
            return self.na_app(
                self.conversa.tenant_id,
                lambda cursor: g.mensagem_por_responder(
                    cursor, tenant_id=self.conversa.tenant_id, conversation_id=self.conversa.conversation_id
                ),
            )

        self.assertFalse(por_responder(mensagem_ha=90, devolvida_ha=5))
        self.assertTrue(por_responder(mensagem_ha=5, devolvida_ha=90), "escreveu depois: o assistente responde-lhe")
        self.assertTrue(por_responder(mensagem_ha=90, devolvida_ha=5, estado="cancelled"), "nao foi a loja")

        # Outra conversa do mesmo contacto, devolvida agora, nao diz nada sobre esta.
        outra = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id, mode) VALUES (%s, %s, %s, %s, 'bot')",
            (outra, self.conversa.tenant_id, self.conversa.contact_id, factories.canal(self.semente, self.conversa.tenant_id)),
        )
        self.semente.execute(
            "UPDATE platform.handoffs SET conversation_id = %s WHERE handoff_id = %s", (outra, passagem)
        )
        self.assertTrue(por_responder(mensagem_ha=90, devolvida_ha=5), "a passagem e de outra conversa")
