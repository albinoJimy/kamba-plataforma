"""A prova do botao que o dono carrega no painel, contra o PostgreSQL (KAM-526).

Um `confirm:{action_id}` confirma uma accao sensivel, e o turno do painel so o corre se uma resposta
**entregue no painel**, desta conversa do dono vivo, tiver mostrado esse botao. O que so a base diz: o
`WHERE`, o `EXISTS` sobre a `contacts`, o `@>` sobre os `botoes` e a RLS `FORCE`.
"""

from __future__ import annotations

import dataclasses
import json
import uuid

from tests_agr.base import ComAgr

# O `tests_agr.base` poe o `services/agr/src` no caminho, e por isso vem antes.
from kamba_agr import mensagens  # noqa: E402
from kamba_agr.contexto import InvocacaoDoAgente  # noqa: E402


class TestAProvaDoBotao(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self.conversa = self.criar_conversa()
        self.tornar_dono(self.conversa)
        self.botao = f"confirm:{uuid.uuid4()}"
        self.app = self.ligar("app")
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        for tenant in self._tenants:
            self.semente.execute("DELETE FROM platform.agent_replies WHERE tenant_id = %s", (tenant,))

    def tornar_dono(self, conversa) -> None:
        self.semente.execute(
            "UPDATE platform.contacts SET papel = 'dono' WHERE tenant_id = %s AND contact_id = %s",
            (conversa.tenant_id, conversa.contact_id),
        )

    def responder(self, conversa=None, *, canal: str = "painel", entregue: bool = True) -> str:
        c = conversa or self.conversa
        self.semente.execute(
            "INSERT INTO platform.agent_replies (tenant_id, contact_id, conversation_id, "
            " chave, canal, texto, botoes, entregue_at) "
            "VALUES (%s, %s, %s, %s, %s, 'Publicar?', %s::jsonb, CASE WHEN %s THEN now() END) "
            "RETURNING reply_id::text",
            (
                c.tenant_id, c.contact_id, c.conversation_id, f"painel.{uuid.uuid4()}:1", canal,
                json.dumps([{"id": "editar:1", "titulo": "Mudar"}, {"id": self.botao, "titulo": "Publicar"}]),
                entregue,
            ),
        )
        return self.semente.fetchone()[0]

    def le(self, reply_id: str, conversa=None, **sobrepor) -> bool:
        c = conversa or self.conversa
        invocacao = InvocacaoDoAgente(
            tenant_id=c.tenant_id,
            contact_id=c.contact_id,
            conversation_id=c.conversation_id,
            channel_id=c.canal_id,
            wamid=f"painel.{reply_id}.{uuid.uuid4().hex}",
            type="interactive",
            modo="bot",
            thread_id=c.thread_id,
            vertical="vendedor",
            persona="dono",
            botao=self.botao,
        )
        return mensagens.ler_botao_do_painel_sincrono(self.app, dataclasses.replace(invocacao, **sobrepor))

    def test_o_botao_que_o_painel_mostrou_ao_dono(self) -> None:
        self.assertTrue(self.le(self.responder()))

    def test_a_linha_de_uma_lista_conta_como_botao(self) -> None:
        """KAM-432: as razoes de recusar um pedido saem em lista, e no painel mostram-se como botoes."""
        c = self.conversa
        self.semente.execute(
            "INSERT INTO platform.agent_replies (tenant_id, contact_id, conversation_id, chave, canal, texto, "
            " lista, lista_titulo, entregue_at) "
            "VALUES (%s, %s, %s, %s, 'painel', 'Porque?', %s::jsonb, 'Ver opções', now()) RETURNING reply_id::text",
            (c.tenant_id, c.contact_id, c.conversation_id, f"painel.{uuid.uuid4()}:1",
             json.dumps([{"id": "aprov:outro:x", "titulo": "Outra razão"}])))
        reply = self.semente.fetchone()[0]
        self.assertTrue(self.le(reply, botao="aprov:outro:x"))
        self.assertFalse(self.le(reply, botao="aprov:sim:x"))

    def test_um_botao_que_a_resposta_nao_tem(self) -> None:
        reply = self.responder()
        for botao in (f"confirm:{uuid.uuid4()}", "Publicar", "editar", None):
            with self.subTest(botao):
                self.assertFalse(self.le(reply, botao=botao))

    def test_uma_resposta_do_whatsapp_ou_por_entregar_nao_serve(self) -> None:
        self.assertFalse(self.le(self.responder(canal="whatsapp")))
        self.assertFalse(self.le(self.responder(entregue=False)))

    def test_com_outro_contacto_outra_conversa_ou_outra_resposta(self) -> None:
        reply = self.responder()
        outra = self.criar_conversa()
        for campo in ("contact_id", "conversation_id"):
            with self.subTest(campo):
                self.assertFalse(self.le(reply, **{campo: getattr(outra, campo)}))
        self.assertFalse(self.le(str(uuid.uuid4())))

    def test_um_cliente_nao_passa_por_dono(self) -> None:
        cliente = self.criar_conversa()
        reply = self.responder(cliente)
        self.assertFalse(self.le(reply, cliente))
        self.tornar_dono(cliente)
        self.assertTrue(self.le(reply, cliente))

    def test_um_dono_apagado_deixa_de_carregar(self) -> None:
        reply = self.responder()
        self.semente.execute(
            "UPDATE platform.contacts SET erased_at = now() WHERE tenant_id = %s AND contact_id = %s",
            (self.conversa.tenant_id, self.conversa.contact_id),
        )
        self.assertFalse(self.le(reply))

    def test_outra_loja_nao_carrega_o_botao_desta(self) -> None:
        reply = self.responder()
        b = self.criar_conversa()
        self.tornar_dono(b)
        self.assertFalse(self.le(reply, b))
