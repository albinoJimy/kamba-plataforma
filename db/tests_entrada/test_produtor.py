"""O `produtor` dos eventos do consumidor de pagamentos e da entrada do canal (KAM-282).

O `evt_emitir` toma o `produtor` do `application_name` da ligacao (revisao
`0004`), e o publicador bloqueia um envelope com ele vazio: a encomenda fica paga
e o `order.paid` nunca sai do *outbox*. Uma suite que leia so o *outbox* da verde
sobre isso, e por isso aqui corre o caminho inteiro, com os **processos de
producao** contra PostgreSQL e fila reais:

    order.paid      payment.confirmed no outbox -> publicador.ts -> fila
                    -> com/src/payments/consumidor.ts -> order.paid no outbox
                    -> publicador.ts -> publicado
    contact.merged  tres mensagens assinadas -> gwy -> fila -> entrada.ts (CHR)
                    -> contact.merged no outbox -> publicador.ts -> publicado
    conversation.notice_held   agent.replied no outbox -> publicador.ts -> fila
                    -> consumidor.ts (`outbound`), calado pelo modo da conversa
                    -> conversation.notice_held -> publicador.ts -> publicado (KAM-561)

Nada aqui e um dado real: o telefone e da serie `999`, que a UIT nao atribui.
"""

from __future__ import annotations

import base64
import json
import secrets
import time
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.test_entrada import (
    APP_SECRET_ACTUAL,
    ARRANQUE,
    CONSUMO,
    TELEFONE,
    ComEntrada,
    _sonda,
    assinar,
    esperar_por,
    porta_livre,
)

CONSUMER = "com-pagamentos"
TOTAL = 450_000
#: A versao que o `node.chaves_de_identidade` poe no ambiente do `entrada.ts`.
KID = "k-entrada"
BSUID = "AO.ENSAIO282"
#: Quanto se espera por uma publicacao. Nao e alvo de latencia: e tolerancia.
PUBLICACAO = 2 * CONSUMO


class ComPublicador(ComEntrada):
    """A `ComEntrada` com o `publicador.ts` de producao, e a leitura do outbox."""

    @classmethod
    def setUpClass(cls) -> None:
        # Se o `setUpClass` levantar, o `tearDownClass` nao corre; isto corre.
        cls.processos = []
        cls.addClassCleanup(lambda: [p.parar() for p in cls.processos if p.vivo()])
        super().setUpClass()

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.publicador = cls._lancar(
            "services/worker-canal", "src/publicador.ts", "publicador", "PUBLICADOR_PORT",
            {"KAMBA_PUBLICADOR_DB_URL": node.url_da_base("batch")},
        )

    @classmethod
    def _lancar(cls, pasta: str, guiao: str, rotulo: str, variavel_da_porta: str, extra: dict[str, str]):
        porta = porta_livre()
        processo = node.lancar(
            pasta,
            guiao,
            {
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "KAMBA_ENV": "dev",
                variavel_da_porta: str(porta),
                **extra,
            },
            rotulo,
            porta=porta,
        )
        cls.processos.append(processo)
        if not esperar_por(lambda: _sonda(porta), ARRANQUE):
            raise AssertionError(f"o {rotulo} nao arrancou{processo.diagnostico()}")
        return processo

    def evento(self, tenant: str, tipo: str) -> tuple[str, bool, int, int] | None:
        """(`produtor`, publicado?, `tentativas`, copias no `events_log`)."""
        self.cursor.execute(
            "SELECT o.envelope ->> 'produtor', o.publicado_at IS NOT NULL, o.tentativas, "
            "       (SELECT count(*) FROM platform.events_log l WHERE l.event_id = o.event_id) "
            "  FROM platform.events_outbox o WHERE o.tenant_id = %s AND o.tipo = %s",
            (tenant, tipo),
        )
        linhas = self.cursor.fetchall()
        self.assertLessEqual(len(linhas), 1, f"mais do que um {tipo}")
        if not linhas:
            return None
        produtor, publicado, tentativas, copias = linhas[0]
        return produtor, bool(publicado), int(tentativas), int(copias)

    def exigir_publicado(self, tenant: str, tipo: str, produtor: str) -> None:
        """Emitido uma vez, publicado a primeira, com o `produtor`, e sem DLQ."""
        emitido = esperar_por(lambda: self.evento(tenant, tipo) is not None, PUBLICACAO)
        self.assertTrue(emitido, f"nenhum {tipo} no outbox{self._registos()}")
        esperar_por(lambda: self.evento(tenant, tipo)[1], PUBLICACAO)
        lido, publicado, tentativas, copias = self.evento(tenant, tipo)
        self.cursor.execute("SELECT count(*) FROM platform.events_dlq WHERE tenant_id = %s", (tenant,))
        na_dlq = int(self.cursor.fetchone()[0])
        self.assertEqual(
            {"produtor": lido, "publicado": publicado, "tentativas": tentativas,
             "events_log": copias, "dlq": na_dlq},
            {"produtor": produtor, "publicado": True, "tentativas": 0, "events_log": 1, "dlq": 0},
            f"{tipo}{self._registos()}",
        )

    def _registos(self) -> str:
        return "".join(processo.diagnostico(600) for processo in self.processos)


class ComConsumidorDePagamentos(ComPublicador):
    """O consumidor de `payment.*` do COM, no modo `pagamentos`, com a subscricao dele."""

    #: O que uma suite liga a mais neste processo.
    AMBIENTE_DO_CONSUMIDOR: dict[str, str] = {}

    @classmethod
    def _arrancar_processos(cls) -> None:
        # **Antes** do processo: ele recusa arrancar sem a subscricao dele.
        cls.addClassCleanup(cls._apagar_subscricao)
        cursor = cls._admin.cursor()
        # Os quatro tipos que o consumidor exige: os dois que pagam, a referencia
        # emitida (KAM-279, 1A do KAM-277) e a cobranca expirada (KAM-289).
        for tipo in (
            "payment.confirmed", "payment.manual_confirmed", "payment.reference_issued", "payment.expired",
        ):
            cursor.execute(
                "INSERT INTO platform.evt_subscricoes "
                "(consumer, tipo, versao_max, finalidade, activo, exige_ordem) "
                "VALUES (%s, %s, 1, 'transacao', true, true) ON CONFLICT DO NOTHING",
                (CONSUMER, tipo),
            )
        super()._arrancar_processos()
        cls.consumidor = cls._lancar(
            "services/com", "src/payments/consumidor.ts", "compag", "COM_PAGAMENTOS_PORT",
            {
                "KAMBA_COM_PAGAMENTOS_CONSUMER": CONSUMER,
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
                **cls.AMBIENTE_DO_CONSUMIDOR,
            },
        )

    @classmethod
    def _apagar_subscricao(cls) -> None:
        # Numa ligacao propria: a da classe ja fechou no `tearDownClass`.
        admin = ligacao.ligar("admin")
        try:
            admin.cursor().execute(
                "DELETE FROM platform.evt_subscricoes WHERE consumer = %s", (CONSUMER,)
            )
            admin.commit()
        finally:
            admin.close()


class TestOrderPaid(ComConsumidorDePagamentos):
    """O `order.paid` do consumidor, com o `produtor` preenchido."""

    def _encomenda(self) -> tuple[str, str]:
        """Um tenant com registo de comercio e uma encomenda em `aguarda_pagamento`."""
        tenant = factories.tenant(self.cursor)
        contacto = factories.contacto(self.cursor, tenant)
        linhas = [{"sku": "ensaio", "nome": "Ensaio", "qty": 1, "preco_minor": TOTAL,
                   "preco_tipo": "fixo", "origem_preco": "offer_terms"}]
        self.cursor.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
            "VALUES (%s, %s, %s, %s, %s::jsonb) RETURNING id::text",
            (tenant, contacto, f"ik-{uuid.uuid4().hex[:16]}", TOTAL, json.dumps(linhas)),
        )
        encomenda = str(self.cursor.fetchone()[0])
        # A aresta e o registo na **mesma** transaccao, que o *trigger* diferido
        # da `0030` exige no COMMIT. A ligacao da classe esta em `autocommit`.
        ensaio = ligacao.ligar("admin")
        try:
            c = ensaio.cursor()
            c.execute(
                "UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1, "
                "       atualizado_at = now(), expira_at = now() + interval '48 hours' "
                " WHERE tenant_id = %s AND id = %s",
                (tenant, encomenda),
            )
            c.execute(
                "INSERT INTO platform.order_state_log "
                "       (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
                "VALUES (%s, %s, 'criada', 'aguarda_pagamento', 'charge.issued', 'ops', 'ops-1', 2)",
                (tenant, encomenda),
            )
            ensaio.commit()
        finally:
            ensaio.close()
        return tenant, encomenda

    def test_o_order_paid_sai_publicado_com_o_produtor(self) -> None:
        tenant, encomenda = self._encomenda()
        factories.pagamento_confirmado(self.cursor, tenant, encomenda)
        self.cursor.execute(
            "SELECT platform.evt_emitir('payment.confirmed', 1::smallint, %s::uuid, 'order', %s, "
            "%s::jsonb, p_produtor => 'ensaio')",
            (
                tenant,
                encomenda,
                json.dumps({
                    "order_id": encomenda, "provider": "manual", "referencia": "ensaio",
                    "valor_minor": TOTAL, "currency": "AOA",
                    "autenticacao": {"authn_method": "hmac", "authn_ok": True},
                }),
            ),
        )
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        self.cursor.execute("SELECT estado FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        self.assertEqual(self.cursor.fetchone()[0], "paga")


class TestContactMerged(ComPublicador):
    """A entrada do canal, pelo webhook assinado."""

    PROCESSOS = ("gwy", "worker")

    def _mensagem(self, pnid: str, waba: str, *, telefone: str | None, bsuid: str | None) -> None:
        mensagem = {
            "id": f"wamid.ensaio.{uuid.uuid4().hex}",
            "timestamp": str(int(time.time())),
            "type": "text",
            "text": {"body": "mensagem de ensaio"},
            **({} if telefone is None else {"from": telefone}),
            **({} if bsuid is None else {"from_user_id": bsuid}),
        }
        corpo = json.dumps({
            "object": "whatsapp_business_account",
            "entry": [{"id": waba, "changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "metadata": {"display_phone_number": TELEFONE, "phone_number_id": pnid},
                "messages": [mensagem],
            }}]}],
        }).encode()
        codigo, texto = self.post(corpo, assinar(corpo, APP_SECRET_ACTUAL))
        self.assertEqual(codigo, 200, texto)
        # Uma de cada vez: a fusao depende de os dois contactos ja existirem.
        self.assertTrue(
            esperar_por(lambda: self._tratado(mensagem["id"]), PUBLICACAO),
            f"a mensagem nao foi tratada{self._registos()}",
        )

    def _tratado(self, wamid: str) -> bool:
        self.cursor.execute(
            "SELECT processado_at IS NOT NULL FROM platform.inbound_events WHERE event_key = %s",
            (wamid,),
        )
        linha = self.cursor.fetchone()
        return linha is not None and bool(linha[0])

    def test_o_contact_merged_sai_publicado_com_o_produtor(self) -> None:
        factories.versao_de_chave(self.cursor, KID, "actual")
        tenant = factories.tenant(self.cursor)
        factories.aceitar_contratos_vigentes(self.cursor, tenant)
        self.cursor.execute("UPDATE platform.tenants SET estado = 'ativo' WHERE id = %s", (tenant,))
        sufixo = uuid.uuid4().int % 10**9
        pnid, waba = f"12{sufixo:09d}", f"10{sufixo:09d}"
        factories.canal(self.cursor, tenant, phone_number_id=pnid, waba_id=waba, estado="ativo")

        # So o telefone, so o BSUID, e os dois: a terceira funde os dois contactos.
        self._mensagem(pnid, waba, telefone=TELEFONE, bsuid=None)
        self._mensagem(pnid, waba, telefone=None, bsuid=BSUID)
        self._mensagem(pnid, waba, telefone=TELEFONE, bsuid=BSUID)
        self.exigir_publicado(tenant, "contact.merged", "worker-canal:entrada")


#: Cifra o token do canal como o registo da loja o faz: sem ele, o envio pára antes do guarda do modo.
CIFRAR = """
const o = await import('@kamba/core-ts/onboarding');
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const cofre = new EnvSecretProvider({ ambiente: 'dev' });
const kek = o.kekParaCifrar((await cofre.versions(o.REF_DA_KEK))[0], (await cofre.getRing(o.REF_DA_KEK))[0]);
process.stdout.write(o.cifrarToken(kek.chave, kek.kid, process.env.KAMBA_ENSAIO_TENANT, 'ficticio'));
"""


class TestAvisoGuardado(ComPublicador):
    """O consumidor `outbound`, com um aviso que o modo da conversa calou (KAM-475, KAM-561)."""

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        # O cofre le o ambiente do processo: a loja e o token dela vem antes dele.
        cls.tenant = factories.tenant(cls._admin.cursor())
        kek = {"KAMBA_SECRET_KEK_TOKEN_CLIENTE": f"kek-561:{base64.b64encode(secrets.token_bytes(32)).decode('ascii')}"}
        cifra = node.lancar(
            "services/worker-canal", "--input-type=module", {**kek, "KAMBA_ENSAIO_TENANT": cls.tenant}, "cifra",
            argumentos=("-e", CIFRAR),
        )
        cls.processos.append(cifra)
        if not esperar_por(lambda: not cifra.vivo(), ARRANQUE) or cifra.popen.returncode != 0:
            raise AssertionError(f"a cifra falhou{cifra.diagnostico()}")
        token = cifra.texto().strip()
        cls.consumidor = cls._lancar(
            "services/worker-canal", "src/consumidor.ts", "outbound", "CONSUMIDOR_PORT",
            {
                "KAMBA_CONSUMER": "outbound",
                "KAMBA_CONSUMIDOR_DB_URL": node.url_da_base("app"),
                "KAMBA_CONSUMIDOR_OPS_DB_URL": node.url_da_base("batch"),
                "KAMBA_CONSUMIDOR_IDENTITY_DB_URL": node.url_da_base("identity"),
                **node.chaves_de_identidade(),
                **kek,
                f"KAMBA_SECRET_META_CLIENT_TOKEN__{cls.tenant.replace('-', '_')}": token,
            },
        )

    def test_o_aviso_calado_no_envio_sai_publicado_com_o_produtor(self) -> None:
        tenant = self.tenant
        contacto = factories.contacto(self.cursor, tenant)
        canal = factories.canal(self.cursor, tenant, estado="ativo", token_ref=f"meta_client_token/{tenant}")
        # Um colega entrou na conversa depois de o AGR escrever o aviso.
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, 'humano', now(), now() + interval '24 hours') RETURNING id::text",
            (tenant, contacto, canal),
        )
        conversa = str(self.cursor.fetchone()[0])
        encomenda, evento = str(uuid.uuid4()), str(uuid.uuid4())
        self.cursor.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, agregado_seq, "
            "ocorrido_em, registado_em, classe_pii, envelope) "
            "VALUES (%s, 'order.paid', 1, %s, 'order', %s, 1, now(), now(), 'P0', %s::jsonb)",
            (evento, tenant, encomenda, json.dumps({"id": evento, "tipo": "order.paid", "payload": {"order_id": encomenda}})),
        )
        # O que o AGR escreve: a resposta e o evento dela.
        self.cursor.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, turno_iniciado_em) "
            "VALUES (%s, %s, %s, %s, 'whatsapp', 'aviso de ensaio', now()) RETURNING reply_id::text",
            (tenant, f"agr_vendedor:{evento}:notificar_cliente", contacto, conversa),
        )
        payload = {
            "reply_id": str(self.cursor.fetchone()[0]), "thread_id": f"{tenant}:{contacto}",
            "conversation_id": conversa, "contact_id": contacto, "canal": "whatsapp",
        }
        self.cursor.execute(
            "SELECT platform.evt_emitir('agent.replied', 1::smallint, %s::uuid, 'conversation', %s, "
            "%s::jsonb, p_finalidades => ARRAY['atendimento'], p_produtor => 'ensaio')",
            (tenant, conversa, json.dumps(payload)),
        )
        self.exigir_publicado(tenant, "conversation.notice_held", "worker-canal:outbound")
        self.cursor.execute(
            "SELECT estado, motivo FROM platform.held_notices WHERE tenant_id = %s AND event_id = %s", (tenant, evento)
        )
        self.assertEqual(tuple(self.cursor.fetchone()), ("guardado", "calado_no_envio"))
