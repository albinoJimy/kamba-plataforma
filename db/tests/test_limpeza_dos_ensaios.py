"""A limpeza dos ensaios de `staging` contra a base real (KAM-455): os avisos por tratar, e o ciclo com o consumidor.

O guiao inteiro corre com um `kubectl` falso em `tools/k3s_staging/tests/test_jornada.py`. Aqui corre o SQL dele.
"""

from __future__ import annotations

import sys
import threading
import unittest
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import ComBase

RAIZ = Path(__file__).resolve().parents[2]
if str(RAIZ / "tools") not in sys.path:
    sys.path.insert(0, str(RAIZ / "tools"))

from k3s_staging import jornada  # noqa: E402

FUNCOES: dict = {}
exec("import base64, hashlib, hmac, json, re\n" + jornada.FUNCOES, FUNCOES)  # noqa: S102 - o texto e do modulo


class TestLimpezaDosEnsaios(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = ligacao.ligar("admin")
        self.admin.autocommit = True
        self.addCleanup(self.admin.close)
        self.c = self.admin.cursor()
        self.tenant = str(uuid.uuid4())
        self.addCleanup(self._apagar)
        factories.tenant(self.c, id=self.tenant)
        canal = factories.canal(self.c, self.tenant)
        self.contacto = factories.contacto(self.c, self.tenant)
        self.conversa = self._um(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) RETURNING id",
            self.tenant, self.contacto, canal)
        self._um("INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto) "
                 "VALUES (%s, 'r1', %s, %s, 'whatsapp', 'Resposta de ensaio.') RETURNING reply_id",
                 self.tenant, self.contacto, self.conversa)
        self._um("INSERT INTO platform.outbound_messages (tenant_id, channel_id, contact_id, conversation_id, "
                 "idempotency_key, kind) VALUES (%s, %s, %s, %s, 'r1', 'service') RETURNING id",
                 self.tenant, canal, self.contacto, self.conversa)

    def _apagar(self) -> None:
        """Sempre: o `downgrade` da 0004 e da 0005 recusa-se com linhas, e o `test_migracao` corre depois deste ficheiro."""
        for tabela in ("events_consumed", "events_dlq", "events_outbox", "evt_agregado_seq", "outbound_messages",
                       "agent_replies", "conversations", "contacts", "tenant_channels"):
            self.c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
        self.c.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))

    def _um(self, sql: str, *parametros: object) -> str:
        self.c.execute(sql, parametros)
        return str(self.c.fetchone()[0])

    def _aviso(self, conversa: str) -> str:
        return self._um("SELECT platform.evt_emitir('agent.replied', 1::smallint, %s::uuid, 'conversation', %s, "
                        "'{}'::jsonb, 'P0', '{atendimento}'::text[])", self.tenant, conversa)

    def _por_tratar(self) -> list[tuple[str, str, str]]:
        self.c.execute(jornada.SQL_POR_TRATAR % {
            "tenant": self.tenant, "desde": "2020-01-01", "lista": "'%s'" % self.contacto})
        return [tuple(map(str, l)) for l in self.c.fetchall()]

    def _consumir(self, consumer: str, evento: str) -> None:
        self.c.execute("INSERT INTO platform.events_consumed (consumer, event_id, tenant_id, agregado_tipo, agregado_id, "
                       "agregado_seq) VALUES (%s, %s, %s, 'conversation', %s, 1)",
                       (consumer, evento, self.tenant, self.conversa))

    def test_um_aviso_espera_por_todos_os_consumidores_dele(self) -> None:
        self._aviso(str(uuid.uuid4()))  # de outra conversa: nao e nosso
        evento = self._aviso(self.conversa)
        dois = [("outbound", "agent.replied", evento), ("painel", "agent.replied", evento)]
        self.assertEqual(sorted(self._por_tratar()), dois)
        self._consumir("outbound", evento)
        self.assertEqual(self._por_tratar(), dois[1:])
        self._consumir("painel", evento)
        self.assertEqual(self._por_tratar(), [])

    def test_o_que_ja_falhou_nao_espera_e_o_que_se_manda_reprocessar_espera(self) -> None:
        evento = self._aviso(self.conversa)
        self._consumir("outbound", evento)
        self.c.execute("INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, envelope, erro, "
                       "tentativas) VALUES ('painel', %s, 'agent.replied', 1, %s, '{}'::jsonb, 'ensaio', 8)",
                       (evento, self.tenant))
        self.assertEqual(self._por_tratar(), [])
        self.c.execute("UPDATE platform.events_dlq SET estado = 'reprocessada', resolvido_at = now(), "
                       "resolvido_por = 'ensaio' WHERE event_id = %s", (evento,))
        self.assertEqual(self._por_tratar(), [("painel", "agent.replied", evento)])

    def _limpeza_a_meio_de_um_envio(self, tabelas: tuple[str, ...]) -> tuple[bool, list[str]]:
        """O consumo tranca a resposta, a limpeza comeca, e o envio escreve noutra ligacao: `(o envio andou, erros)`."""
        consumo, envio, limpeza = (ligacao.ligar("admin") for _ in range(3))
        for l in (consumo, envio, limpeza):
            self.addCleanup(l.close)
        limpeza.autocommit = True
        cursor_da_limpeza = limpeza.cursor()
        cursor_da_limpeza.execute("SELECT pg_backend_pid()")
        pid = cursor_da_limpeza.fetchone()[0]
        consumo.cursor().execute("SELECT 1 FROM platform.agent_replies WHERE contact_id = %s FOR UPDATE", (self.contacto,))
        erros: list[str] = []

        def limpar() -> None:
            try:
                for ordem in FUNCOES["ordens_da_limpeza"](tabelas, "'%s'" % self.contacto, "").splitlines():
                    cursor_da_limpeza.execute(ordem)
            except Exception as erro:  # noqa: BLE001 - o que interessa e a mensagem
                erros.append(str(erro))

        fio = threading.Thread(target=limpar)
        fio.start()
        for _ in range(400):
            if self._um("SELECT cardinality(pg_blocking_pids(%s))", pid) != "0":
                break
            threading.Event().wait(0.01)
        else:
            self.fail("a limpeza nao chegou a esperar pelo consumo")
        cursor = envio.cursor()
        cursor.execute("SET lock_timeout = '1s'")
        try:
            cursor.execute("UPDATE platform.outbound_messages SET state = 'failed' WHERE contact_id = %s", (self.contacto,))
            envio.commit()
            andou = True
        except Exception:  # noqa: BLE001 - o envio ficou preso
            envio.rollback()
            andou = False
        if andou:
            consumo.commit()
        fio.join(30)
        consumo.rollback()
        return andou, erros

    def _restam(self) -> str:
        return self._um("SELECT count(*) FROM platform.contacts WHERE contact_id = %s", self.contacto)

    def test_a_limpeza_leva_todas_as_tabelas_que_apontam_para_o_contacto(self) -> None:
        """KAM-393: uma tabela nova fora da lista prendia o contacto em todas as medicoes que a enchem."""
        self.c.execute(
            "SELECT DISTINCT t.relname::text FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "WHERE c.contype = 'f' AND c.confrelid = 'platform.contacts'::regclass "
            "AND t.relnamespace = 'platform'::regnamespace")
        apontam = {l[0] for l in self.c.fetchall()}
        self.assertIn("saved_carts", apontam)
        # O contacto do dono da loja, a confirmacao manual de um pagamento e a conta que o dono mudou (KAM-402):
        # nenhum ensaio os cria para o cliente sintetico.
        self.assertEqual(apontam - set(jornada.LIMPEZA), {"tenants", "manual_confirmations", "payment_account_changes"})

    def test_a_limpeza_nao_prende_um_envio_a_meio(self) -> None:
        self.assertEqual(self._limpeza_a_meio_de_um_envio(jornada.LIMPEZA), (True, []))
        self.assertEqual(self._restam(), "0")

    def test_pela_ordem_antiga_prendiam_se_e_o_prazo_solta_a_limpeza(self) -> None:
        # O ciclo de 2026-12-24. O consumo nunca larga: quem se solta e a limpeza, pelo prazo, e nada fica apagado.
        antiga = ("handoffs", "outbound_messages", *(t for t in jornada.LIMPEZA if t not in ("handoffs", "outbound_messages")))
        andou, erros = self._limpeza_a_meio_de_um_envio(antiga)
        self.assertFalse(andou)
        self.assertEqual(len(erros), 1)
        self.assertIn("lock timeout", erros[0])
        self.assertEqual(self._restam(), "1")


if __name__ == "__main__":
    unittest.main()
