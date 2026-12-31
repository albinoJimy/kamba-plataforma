"""Em que ponto esta a venda, escrito pelo AGR e lido pela funcao unica (KAM-416).

As cadeias sao as do `kamba_agr.tls.estado_da_venda`, corridas como `kamba_app`, com a RLS e as
encomendas de verdade. Que passo cada turno deixa mede-se em
`services/agr/tests/test_estado_da_venda.py`.

O nome do ficheiro conta: as encomendas que ele deixa recusam o `downgrade` do `test_idempotencia`, que
tem de correr antes, como ja acontece com as do `test_pagamento_manual`.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from types import SimpleNamespace

import ligacao as ligacao_mod
from tests import base, factories
from tests.base import ComBase, alembic_ok
from tests_agr.test_pagamento_manual import _ComPedidoAEspera

from kamba_agr.tls import estado_da_venda as guarda
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls.estado_da_venda import PassoDaVenda
from kamba_agr.verticais.vendedor import estado_da_venda as ev

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_estado_da_venda.py"))

#: O que a leitura responde por cada estado de uma encomenda, dos doze do dominio, sem preparacao nem entrega. O que
#: as duas acrescentam (KAM-445) esta em `test_vinte_estados.py`.
DA_ENCOMENDA = {
    "criada": "confirmacao_da_encomenda",
    "aguarda_pagamento": "pagamento_pendente",
    "pendente_confirmacao": "pagamento_em_verificacao",
    "paga": "pagamento_confirmado",
    "em_entrega": "expedicao_ou_levantamento",
    "entrega_falhada": "expedicao_ou_levantamento",
    "em_disputa": "pagamento_confirmado",
    "entregue": "venda_concluida",
    "expirada": "cancelamento",
    "cancelada": "cancelamento",
    "reembolso_pendente": "cancelamento",
    "reembolsada": "cancelamento",
}


class TestEstadoDaVenda(_ComPedidoAEspera):
    """Quem comprou tem uma conversa, e a `encomenda` dele espera o pagamento."""

    def setUp(self) -> None:
        super().setUp()
        self.conversa = self._conversa(self.tenant, self.comprador)
        self.semente.execute(
            "SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (self.encomenda,)
        )
        self.numero = self.semente.fetchone()[0]

    def _conversa(self, tenant: str, contacto: str) -> str:
        canal, conversa = factories.canal(self.semente, tenant), str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id) VALUES (%s, %s, %s, %s)",
            (conversa, tenant, contacto, canal),
        )
        # Pela ordem inversa: a passagem, a conversa e o canal.
        for sql in (
            "DELETE FROM platform.tenant_channels WHERE id = %s",
            "DELETE FROM platform.conversations WHERE channel_id = %s",
            "DELETE FROM platform.handoffs WHERE conversation_id IN "
            "(SELECT id FROM platform.conversations WHERE channel_id = %s)",
        ):
            self.addCleanup(self.semente.execute, sql, (canal,))
        return conversa

    def guardar(self, estado: str, **resto) -> str | None:
        guarda.guardar(self.app, self.tenant, self.conversa, PassoDaVenda(estado, **resto))
        return self.ler()

    def ler(self) -> str | None:
        return guarda.ler(self.app, self.tenant, self.conversa)

    def em_estado(self, estado: str) -> None:
        """A encomenda no estado, sem o caminho ate la: os gatilhos dela medem-se noutra suite."""
        admin = ligacao_mod.ligar("admin")
        try:
            c = admin.cursor()
            c.execute(
                "SELECT tgname, tgenabled = 'A' FROM pg_trigger "
                "WHERE tgrelid = 'platform.orders_mirror'::regclass AND NOT tgisinternal"
            )
            gatilhos = c.fetchall()
            c.execute("ALTER TABLE platform.orders_mirror DISABLE TRIGGER USER")
            c.execute(
                "UPDATE platform.orders_mirror SET estado = %s, paga_at = now(), paga_via = 'manual_auditado', "
                "entregue_at = now(), entrega_confirmada_por = 'dono' WHERE id = %s",
                (estado, self.encomenda),
            )
            for nome, sempre in gatilhos:
                c.execute(f"ALTER TABLE platform.orders_mirror ENABLE {'ALWAYS ' if sempre else ''}TRIGGER {nome}")
            admin.commit()
        finally:
            admin.close()

    def test_o_passo_le_se_fora_do_turno_e_fica(self) -> None:
        self.assertIsNone(self.ler())
        self.assertEqual(self.guardar(ev.CARRINHO), "carrinho")
        # Outra ligacao, sem turno nenhum: o que o painel e a retoma fazem.
        outra = ligacao_mod.ligar("app")
        self.addCleanup(outra.close)
        self.assertEqual(guarda.ler(outra, self.tenant, self.conversa), "carrinho")

    def test_todos_os_passos_do_agr_se_guardam(self) -> None:
        passos = {*ev.PASSO_DO_AVISO.values(), *(e for e in ev._ANTES_DE_ESCOLHER if e), *ev._COM_CARRINHO}
        for passo in passos - {ev.VENDA_CONCLUIDA}:
            with self.subTest(passo):
                self.assertEqual(self.guardar(passo), passo)

    def test_a_encomenda_diz_o_resto_da_venda(self) -> None:
        self.assertEqual(
            self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda), "pagamento_pendente"
        )
        self.semente.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'orders_mirror_estado_ck'"
        )
        [dominio] = self.semente.fetchone()
        for estado, esperado in DA_ENCOMENDA.items():
            with self.subTest(estado):
                self.assertIn(f"'{estado}'", dominio)
                self.em_estado(estado)
                self.assertEqual(self.ler(), esperado)
        # Um estado novo da encomenda obriga a dizer o que ele e na venda.
        self.assertEqual(dominio.count("::text"), len(DA_ENCOMENDA) + dominio.count("(estado)::text"))

    def test_o_cliente_disse_que_pagou(self) -> None:
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.declaracao", None, self.agora)
        self.assertEqual(self.guardar(ev.PAGAMENTO_EM_VERIFICACAO, declarada=True), "pagamento_em_verificacao")
        self.em_estado("paga")
        self.assertEqual(self.ler(), "pagamento_confirmado")

    def test_uma_declaracao_a_que_a_loja_ja_respondeu_nao_escreve(self) -> None:
        self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda)
        self.assertEqual(self.guardar(ev.PAGAMENTO_EM_VERIFICACAO, declarada=True), "pagamento_pendente")

    def test_o_botao_de_pagar_de_um_pedido_expirado_nao_escreve(self) -> None:
        self.guardar(ev.PESQUISA_DE_PRODUTOS)
        self.em_estado("expirada")
        self.assertEqual(self.guardar(ev.PAGAMENTO_PENDENTE, encomenda=self.numero), "pesquisa_de_produtos")

    def test_o_numero_do_pedido_serve_e_o_de_outro_contacto_nao_escreve(self) -> None:
        self.guardar(ev.CARRINHO)
        self.semente.execute(
            "SELECT numero_publico FROM platform.orders_mirror WHERE id = %s",
            (self.criar_encomenda(self.tenant, total_minor=100),),
        )
        [alheio] = self.semente.fetchone()
        # Sem ser pelo passo do pagamento, que tambem recusa pelo estado da encomenda.
        self.assertEqual(self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=alheio), "carrinho")
        self.assertEqual(self.guardar(ev.PAGAMENTO_PENDENTE, encomenda=self.numero), "pagamento_pendente")

    def test_um_pedido_do_contacto_que_se_fundiu_neste_guarda_se(self) -> None:
        """KAM-482: a conversa passou para o contacto que ficou, e a encomenda diz o antigo."""
        self.addCleanup(factories.desfazer_fusoes, self.semente, self.tenant)
        self.addCleanup(
            self.semente.execute,
            "UPDATE platform.conversations SET contact_id = %s WHERE id = %s", (self.comprador, self.conversa),
        )
        self.semente.execute(
            "UPDATE platform.conversations SET contact_id = %s WHERE id = %s", (self.cliente, self.conversa)
        )
        self.assertIsNone(self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda))
        factories.fundir_contacto(self.semente, self.tenant, self.comprador, self.cliente)
        self.assertEqual(
            self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda), "pagamento_pendente"
        )
        pm.declarar(self.app, self.tenant, self.cliente, "wamid.declaracao", None, self.agora)
        self.assertEqual(self.guardar(ev.PAGAMENTO_EM_VERIFICACAO, declarada=True), "pagamento_em_verificacao")

    def test_uma_saudacao_nao_apaga_a_encomenda_e_uma_pesquisa_comeca_outra_venda(self) -> None:
        self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda)
        ola = {"so_a_partir_de": ev._ANTES_DE_ESCOLHER}
        self.assertEqual(self.guardar(ev.ATENDIMENTO_INICIAL, **ola), "pagamento_pendente")
        self.em_estado("entregue")
        self.assertEqual(self.guardar(ev.ATENDIMENTO_INICIAL, **ola), "atendimento_inicial")
        self.assertEqual(self.guardar(ev.APRESENTACAO_DE_RESULTADOS), "apresentacao_de_resultados")

    def test_quem_encomendou_e_nao_encontra_nada_continua_na_encomenda(self) -> None:
        self.guardar(ev.CONFIRMACAO_DA_ENCOMENDA, encomenda=self.encomenda)
        so = {"so_a_partir_de": ev._SEM_ENCOMENDA}
        self.assertEqual(self.guardar(ev.PESQUISA_DE_PRODUTOS, **so), "pagamento_pendente")

    def test_a_primeira_mensagem_guarda_a_partir_do_nada(self) -> None:
        so = {"so_a_partir_de": ev._SEM_NADA_COMECADO}
        self.assertEqual(self.guardar(ev.IDENTIFICACAO_DA_INTENCAO, **so), "identificacao_da_intencao")
        self.guardar(ev.CARRINHO)
        self.assertEqual(self.guardar(ev.IDENTIFICACAO_DA_INTENCAO, **so), "carrinho")

    def test_com_um_humano_le_se_humano_e_a_devolucao_repoe_o_passo(self) -> None:
        self.guardar(ev.REVISAO_DA_ENCOMENDA)
        for modo, esperado in (
            ("dono", "atendimento_humano"),
            ("humano", "atendimento_humano"),
            ("pausada", "revisao_da_encomenda"),
            ("bot", "revisao_da_encomenda"),
        ):
            with self.subTest(modo):
                self.semente.execute(
                    "UPDATE platform.conversations SET mode = %s WHERE id = %s", (modo, self.conversa)
                )
                self.assertEqual(self.ler(), esperado)
        self.semente.execute(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo) "
            "VALUES (%s, %s, %s, 'waiting', 'ensaio')",
            (uuid.uuid4().hex, self.tenant, self.conversa),
        )
        self.assertEqual(self.ler(), "atendimento_humano")

    def test_outra_loja_nao_le_nem_escreve(self) -> None:
        self.guardar(ev.CARRINHO)
        outra = factories.tenant(self.semente)
        self.addCleanup(self.semente.execute, "DELETE FROM platform.tenants WHERE id = %s", (outra,))
        guarda.guardar(self.app, outra, self.conversa, PassoDaVenda(ev.CANCELAMENTO))
        self.assertIsNone(guarda.ler(self.app, outra, self.conversa))
        self.assertEqual(self.ler(), "carrinho")

    def test_uma_linha_presa_nao_prende_o_turno_nem_se_escreve_depois(self) -> None:
        self.guardar(ev.CARRINHO)
        presa = ligacao_mod.ligar("admin")
        self.addCleanup(presa.close)
        cursor = presa.cursor()
        cursor.execute("SELECT pg_backend_pid()")
        pid = cursor.fetchone()[0]
        cursor.execute(
            "UPDATE platform.conversations SET last_human_activity_at = now() WHERE id = %s", (self.conversa,)
        )
        avisos: list[str] = []
        porta = guarda.GuardaDoEstadoDaVenda(
            lambda: ligacao_mod.ligar("app"), lambda _fim, _agora: PassoDaVenda(ev.CANCELAMENTO), avisos.append
        )
        quem = SimpleNamespace(tenant_id=self.tenant, conversation_id=self.conversa)
        asyncio.run(porta.ao_acabar(quem, {}))
        self.assertEqual(len(avisos), 1)
        # Ler logo a seguir ao `rollback` chegava antes da escrita atrasada: procura-se quem ficou a espera.
        vigia = self.ligar("admin").cursor()
        prazo = time.monotonic() + 3
        while True:
            vigia.execute("SELECT count(*) FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))", (pid,))
            a_espera = vigia.fetchone()[0]
            if a_espera == 0 or time.monotonic() > prazo:
                break
            time.sleep(0.05)
        self.assertEqual(a_espera, 0, "a escrita ficou a espera da linha e chegava depois do turno")
        presa.rollback()
        self.assertEqual(self.ler(), "carrinho")


class TestDowngrade(ComBase):
    def test_desce_com_passos_guardados_e_volta(self) -> None:
        [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
        alembic_ok("downgrade", linha.split('"')[1])
        try:
            c = self.ligar("admin").cursor()
            c.execute("SELECT to_regprocedure('platform.estado_da_venda(uuid)')::text")
            self.assertIsNone(c.fetchone()[0])
        finally:
            alembic_ok("upgrade", "head")
