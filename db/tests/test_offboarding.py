"""A revisao do off-boarding e o lado dos dados contra a base (KAM-098).

O que so aqui se prova:

* **o esquema morde**: a chave `(tenant_id, fase)`, os dominios, a RLS `FORCE`,
  o `UPDATE` so do `estado` e do `resultado`, e o `kamba_app` sem nada;
* **a exportacao** corre com o papel da aplicacao e o contexto do tenant, nao
  traz nada de outro tenant (o ensaio cruzado do bloco), sai de um tenant
  `suspenso` (o criterio 7 do KAM-058) e audita cada geracao;
* **a purga** apaga pelos caminhos medidos e escreve o `purge_log` na mesma
  transaccao, deixa o que nao tem caminho como `recusada`, para numa disputa,
  nao apaga nada de um pedido cancelado, retoma depois de uma falha a meio, e
  volta a apagar depois de um restauro;
* **o certificado** le o `purge_log` da execucao, nao afirma o apagamento das
  copias, e a assinatura nao sobrevive a uma alteracao.

As fases do lado TypeScript (o pedido, os pendentes, o canal, a revogacao)
semeiam-se aqui como o administrador, com a forma que o `encerramento.ts`
escreve; correm de verdade no `packages/core-ts/tests_bd/offboarding.bd.test.ts`.

**Nada fica na base.** Cada unidade do lado dos dados corre na transaccao do
ensaio (a `LigacaoDeEnsaio` do KAM-071: `SAVEPOINT` e `SET ROLE` por unidade), e
o `tearDown` reverte tudo — incluindo as linhas *append-only* do `audit_log` e do
`purge_log`. Nenhum ensaio daqui transita o tenant, pelo que o
`tenant_state_log` fica intacto.

Nada aqui e um dado real.
"""

from __future__ import annotations

import io
import json
import re
import sys
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_RAIZ = Path(__file__).resolve().parents[2]
_NUCLEO = str(_RAIZ / "libs" / "py-core" / "src")
if _NUCLEO not in sys.path:
    sys.path.insert(0, _NUCLEO)

from kamba_core.offboarding import (  # noqa: E402
    CAMINHOS_DO_ENCERRAMENTO,
    RETIDAS_POR_PARECER,
    FaseForaDeOrdem,
    LigacaoRecusada,
    abrir_ligacao,
    emitir_certificado,
    exportar,
    ligacao_assinada,
    purgar,
    reaplicar_apos_restauro,
    tenants_purgados,
    verificar_certificado,
)
from kamba_core.offboarding.cofre import PAPEL_DO_COFRE, apagar_contactos_pelo_cofre  # noqa: E402
from kamba_core.offboarding.purga import UNIDADES_EXTERNAS, sem_caminho  # noqa: E402
from kamba_core.retencao import hold, politica  # noqa: E402
from kamba_core.storage.fake import MotorEmMemoria  # noqa: E402
from kamba_core.storage.guarda import ArmazenamentoPorTenant  # noqa: E402

from tests import factories  # noqa: E402
from tests.base import (  # noqa: E402
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic,
    alembic_ok,
    sqlstate,
)

VIOLACAO_DE_UNICIDADE = "23505"
FASES = ("verificacao", "pendentes", "canal", "exportacao", "revogacao", "purga", "certificado")
DIAS = {"verificacao": 0, "canal": 1, "pendentes": 7, "exportacao": 7, "revogacao": 7,
        "purga": 30, "certificado": 30}
D0 = datetime.now(timezone.utc) - timedelta(days=31)
D31 = D0 + timedelta(days=31)
CHAVE = b"k" * 32


class LigacaoDeEnsaio:
    """Uma unidade com um papel, dentro da transaccao do ensaio (a do KAM-071)."""

    autocommit = False

    def __init__(self, conexao, papel: str = "kamba_batch") -> None:
        self.conexao = conexao
        self.papel = papel

    def _executar(self, *instrucoes: str) -> None:
        cursor = self.conexao.cursor()
        for instrucao in instrucoes:
            cursor.execute(instrucao)

    def cursor(self):
        self._executar("SAVEPOINT unidade", f"SET ROLE {self.papel}")
        return self.conexao.cursor()

    def commit(self) -> None:
        self._executar("RESET ROLE", "RELEASE SAVEPOINT unidade")

    def rollback(self) -> None:
        self._executar("ROLLBACK TO SAVEPOINT unidade", "RELEASE SAVEPOINT unidade", "RESET ROLE")

    def close(self) -> None:
        pass


class ComOffboarding(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("admin")
        self.cur = self.conexao.cursor()
        self.armazenamento = ArmazenamentoPorTenant(MotorEmMemoria())

    def batch(self):
        return LigacaoDeEnsaio(self.conexao)

    def app(self):
        return LigacaoDeEnsaio(self.conexao, "kamba_app")

    def tenant(self, estado: str = "ativo") -> str:
        t = factories.tenant(self.cur)
        if estado != "onboarding":
            factories.aceitar_contratos_vigentes(self.cur, t)
            self.cur.execute("UPDATE platform.tenants SET estado = %s WHERE id = %s", (estado, t))
        return t

    def pedido(self, tenant: str, d0: datetime = D0, **estados: str) -> None:
        """As sete fases com a forma do `abrirPedido`, e os estados pedidos por cima."""
        for fase in FASES:
            resultado = {"origem": "titular", "confirmacoes": ["otp", "email"],
                         "d0": d0.isoformat(), "aviso": True} if fase == "verificacao" else {}
            estado = "concluida" if fase == "verificacao" else estados.get(fase, "pendente")
            if fase == "pendentes" and estado == "concluida":
                # KAM-233: o fecho dos `pendentes` deixa os telefones no STO, e a chave aqui.
                resultado = {"telefones": self.telefones_no_sto(tenant, d0)}
            self.cur.execute(
                "INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at, resultado) "
                "VALUES (%s, %s, %s, %s, %s::jsonb)",
                (tenant, fase, estado, d0 + timedelta(days=DIAS[fase]), json.dumps(resultado)),
            )

    def telefones_no_sto(self, tenant: str, d0: datetime) -> dict:
        """O objecto que o processo de lote grava (KAM-233), com um telefone ficticio do tenant."""
        from kamba_core.storage.chave import nova_chave
        from kamba_core.storage.port import Ctx, ObjectMeta

        ctx = Ctx(tenant)
        chave = nova_chave(ctx, "dsar", d0)
        corpo = {"coleccao": "telefones", "tenant_id": tenant,
                 "linhas": [{"contact_id": tenant, "finalidade": "entrega", "telefone": f"+244999{tenant[:6]}"}]}
        self.armazenamento.put(ctx, chave, json.dumps(corpo).encode("utf-8"),
                               ObjectMeta("application/json", "dsar", d0 + timedelta(days=30)))
        return {"chave": chave, "contactos": 1, "telefones": 1}

    def ate_a_purga(self, tenant: str) -> None:
        self.pedido(tenant, pendentes="concluida", canal="concluida",
                    exportacao="concluida", revogacao="concluida")
        self.unidades_de_fora(tenant)

    def unidades_de_fora(self, tenant: str, resultado: str = "ok", iniciado: datetime = D31) -> str:
        """As duas linhas que o processo de lote escreve antes da purga (KAM-332), com a forma
        do `purga_externa.ts`, numa execucao. Devolve-a."""
        execucao = str(uuid.uuid4())
        ok = resultado == "ok"
        for unidade in UNIDADES_EXTERNAS:
            self.cur.execute(
                "INSERT INTO platform.purge_log (execucao_id, classe, tabela, tenant_id, modo, resultado, "
                "motivo, linhas, objectos, janela_ate, politica_versao, iniciado_at) "
                "VALUES (%s, 'relacao', %s, %s, 'efectiva', %s, %s, 0, %s, NULL, %s, %s)",
                (execucao, unidade, tenant, resultado, None if ok else "erro", 1 if ok else 0,
                 politica.VERSAO_DA_POLITICA, iniciado))
        return execucao

    def semear_operacionais(self, tenant: str, contacto: str) -> None:
        """Uma linha em cada uma de cinco operacionais da `0086` (KAM-233), e nas quatro da `0101`
        (KAM-248), como o administrador."""
        self.cur.execute(
            "INSERT INTO platform.owner_actions (tenant_id, contact_id, tipo, ref, expira_at) "
            "VALUES (%s, %s, 'aprovar_conteudo', %s, now() + interval '15 minutes')",
            (tenant, contacto, tenant))
        self.cur.execute(
            "INSERT INTO platform.brand_profile (tenant_id, nome, publico) VALUES (%s, 'Loja', 'todos')",
            (tenant,))
        self.cur.execute(
            "INSERT INTO platform.content_calendar "
            "(calendar_id, tenant_id, semana_iso, geracao, decisao, versao_politica) "
            "VALUES (gen_random_uuid(), %s, '2026-W48', 1, 'permitida', 'v1') RETURNING calendar_id::text",
            (tenant,))
        calendario = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO platform.content_items (tenant_id, calendar_id, semana_iso, tipo, tema, agendado_at) "
            "VALUES (%s, %s, '2026-W48', 'dica', 'tema', now())",
            (tenant, calendario))
        self.cur.execute(
            "INSERT INTO platform.catalog_ingestions (tenant_id, media_ref) VALUES (%s, %s)",
            (tenant, f"t/{tenant}/catalogo/2026/11/{uuid.uuid4()}"))
        # KAM-390: uma importacao por CSV.
        self.cur.execute(
            "INSERT INTO platform.catalog_imports (tenant_id, ficheiro_sha256, publicar, "
            " confirmar_variacao, linhas, total, relatorio, criado_por) "
            "VALUES (%s, repeat('a', 64), false, false, '[]', 0, '[]', 'dono')",
            (tenant,))
        # KAM-438: um lembrete marcado.
        self.cur.execute(
            "INSERT INTO platform.reminders (tenant_id, contact_id, tipo, referencia_id, enviar_at, proxima_at, validade_ate) "
            "SELECT tenant_id, contact_id, 'marcacao', gen_random_uuid(), now(), now(), now() + interval '1 day' "
            "  FROM platform.contacts WHERE tenant_id = %s LIMIT 1", (tenant,))
        # KAM-393: um carrinho guardado.
        self.cur.execute(
            "INSERT INTO platform.saved_carts (tenant_id, contact_id, draft_id, linhas, total_minor, expira_at) "
            "SELECT tenant_id, contact_id, 'd1', '[{\"sku\": \"a\", \"qty\": 1}]', 1, now() + interval '7 days' "
            "  FROM platform.contacts WHERE tenant_id = %s LIMIT 1", (tenant,))
        # KAM-412: as contas de vendas de um dia, e o que se procurou nele.
        self.cur.execute(
            "INSERT INTO dat.agg_tenant_dia (tenant_id, dia, dias, pedidos_criados, clientes_pedido, pedidos_pagos, "
            " clientes_pago, pedidos_cancelados, pedidos_expirados, gmv_pago_minor) "
            "VALUES (%s, current_date, 1, 0, 0, 0, 0, 0, 0, 0)", (tenant,))
        self.cur.execute(
            "INSERT INTO dat.procura_dia (tenant_id, dia, tipo, chave) VALUES (%s, current_date, 'termo', 'arroz')", (tenant,))
        # KAM-475: um aviso por dar.
        self.cur.execute(
            "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, motivo) "
            "VALUES (%s, 'agr_vendedor', gen_random_uuid(), 'dono', 'order.paid', 'janela_fechada')", (tenant,))
        # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): a prova do encerramento
        # (`0101`), o desafio do OTP e o guia do caso, e uma revogacao do painel.
        self.cur.execute(
            "INSERT INTO platform.offboarding_prova (tenant_id, prova, segredo_hmac, expira_at) "
            "VALUES (%s, 'otp', %s, now() + interval '10 minutes')", (tenant, "a" * 64))
        # KAM-425: uma definicao da loja. Que o historico sai todo mede-se no
        # `test_definicoes_da_loja_schema.py`.
        self.cur.execute(
            "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
            "VALUES (%s, 'ensaio.dias', 1, '7', 'owner', 'dono-1')", (tenant,))
        # KAM-433: um codigo por escrever.
        self.cur.execute(
            "INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) "
            "VALUES (%s, %s, now() + interval '1 hour')", (tenant, "c" * 64))
        # KAM-402: dados bancarios a espera do codigo.
        self.cur.execute(
            "INSERT INTO platform.payment_account_changes (tenant_id, banco, titular, iban, codigo_resumo, prazo) "
            "VALUES (%s, 'BAI', 'Loja de ensaio', 'AO29000000000000000123456', %s, now() + interval '1 hour')",
            (tenant, "d" * 64))
        # KAM-397: um ponto de levantamento.
        self.cur.execute(
            "INSERT INTO platform.pickup_points (tenant_id, nome, endereco, contacto_publico, horario, "
            " preparacao_min, actor_type, actor_id) "
            "VALUES (%s, 'Maianga', 'Rua da Samba, 12', '+244222345678', "
            " array_fill('08:00-18:00'::text, ARRAY[7]), 60, 'owner', 'dono-1')", (tenant,))
        self.cur.execute(
            "INSERT INTO platform.onboarding_case "
            "(tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
            " phone_enc, phone_hmac, fase) "
            "VALUES (%s, 'convite', 'negocio de ensaio', 'moda', %s, %s, %s, %s, 'activo') "
            "RETURNING id::text",
            (tenant, b"\x01", uuid.uuid4().bytes * 2, b"\x02", uuid.uuid4().bytes * 2))
        caso = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO platform.onboarding_otp (onboarding_id, tenant_id, codigo_hmac, expira_at) "
            "VALUES (%s, %s, %s, now() + interval '5 minutes')", (caso, tenant, "b" * 64))
        self.cur.execute(
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id) VALUES (%s, %s)",
            (caso, tenant))
        self.cur.execute(
            "INSERT INTO platform.painel_revogacao (tenant_id, sid, expira_at) "
            "VALUES (%s, gen_random_uuid(), now() + interval '90 days')", (tenant,))

    def semear(self, tenant: str) -> dict[str, str]:
        """Um contacto, um canal e uma conversa: o minimo com FK entre classes."""
        canal = factories.canal(self.cur, tenant)
        contacto = factories.contacto(self.cur, tenant)
        self.cur.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) "
            "VALUES (%s, %s, %s) RETURNING id::text",
            (tenant, contacto, canal),
        )
        conversa = self.cur.fetchone()[0]
        # KAM-564: uma mensagem e uma resposta, que apontam para a conversa sem cascata.
        self.cur.execute(
            "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto) "
            "VALUES (%s, %s, %s, 'whatsapp', 'ola')", (tenant, contacto, conversa))
        self.cur.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto) "
            "VALUES (%s, 'turno-1', %s, %s, 'whatsapp', 'bom dia')", (tenant, contacto, conversa))
        return {"canal": canal, "contacto": contacto, "conversa": conversa}

    def contar(self, tabela: str, tenant: str) -> int:
        self.cur.execute(f"SELECT count(*) FROM {tabela} WHERE tenant_id = %s", (tenant,))
        return self.cur.fetchone()[0]

    def fase(self, tenant: str, fase: str) -> tuple[str, dict]:
        self.cur.execute(
            "SELECT estado, resultado FROM platform.offboarding_run WHERE tenant_id = %s AND fase = %s",
            (tenant, fase),
        )
        estado, resultado = self.cur.fetchone()
        return estado, (json.loads(resultado) if isinstance(resultado, str) else resultado)

    def purge_log(self, execucao: str) -> list[tuple[str, str, str | None, int]]:
        self.cur.execute(
            "SELECT tabela, resultado, motivo, linhas FROM platform.purge_log "
            "WHERE execucao_id = %s ORDER BY tabela", (execucao,))
        return [tuple(r) for r in self.cur.fetchall()]


# ------------------------------------------------------------------- esquema


#: KAM-233: as operacionais que a `semear_operacionais` enche, e as seis em que
#: o `kamba_batch` so le o `tenant_id` (revisao `0086`).
OPERACIONAIS_SEMEADAS = (
    "platform.owner_actions", "platform.brand_profile", "platform.content_calendar",
    "platform.content_items", "platform.catalog_ingestions", "platform.catalog_imports",
    # KAM-248 (decisao do fundador de 2026-12-09, P4 = A), revisao `0101`.
    "platform.offboarding_prova", "platform.onboarding_otp", "platform.onboarding_guia",
    "platform.painel_revogacao",
    # KAM-425 (revisao das definicoes da loja).
    "platform.tenant_settings",
    # KAM-438 (revisao da fila de lembretes).
    "platform.reminders",
    # KAM-393 (revisao dos carrinhos guardados).
    "platform.saved_carts",
    # KAM-412 (revisao dos indicadores de vendas).
    "dat.agg_tenant_dia", "dat.procura_dia",
    # KAM-475 (revisao dos avisos guardados).
    "platform.held_notices",
    # KAM-433 (revisao da segunda pessoa da loja).
    "platform.payment_confirmer_requests",
)
SO_O_TENANT = (
    "platform.owner_actions", "platform.owner_phone_changes", "platform.quote_requests",
    "platform.brand_profile", "platform.content_calendar", "platform.content_items",
    # KAM-248 (revisao `0101`): a prova, o desafio do OTP e as revogacoes. O guia
    # nao: o lote ja o lia inteiro desde a `0090`.
    "platform.offboarding_prova", "platform.onboarding_otp", "platform.painel_revogacao",
    # KAM-425 (revisao das definicoes da loja).
    "platform.tenant_settings",
    # KAM-390 (revisao do stock do dono).
    "platform.catalog_imports",
    # KAM-475 (revisao dos avisos guardados).
    "platform.held_notices",
    # KAM-556 (revisao do dono sem o telemovel).
    "platform.owner_recovery",
)


class TestEsquema(ComOffboarding):
    def test_uma_linha_por_tenant_e_por_fase(self) -> None:
        t = self.tenant()
        self.pedido(t)
        self.cur.execute("SAVEPOINT s")
        with self.assertRaises(Exception) as erro:
            self.cur.execute(
                "INSERT INTO platform.offboarding_run (tenant_id, fase, prazo_at) VALUES (%s, 'purga', now())",
                (t,))
        self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_UNICIDADE)
        self.cur.execute("ROLLBACK TO SAVEPOINT s")

    def test_os_dominios_fecham(self) -> None:
        t = self.tenant()
        for coluna, valor in (("fase", "'arquivo'"), ("estado", "'apagada'")):
            with self.subTest(coluna=coluna):
                self.cur.execute("SAVEPOINT s")
                with self.assertRaises(Exception) as erro:
                    fase = valor if coluna == "fase" else "'purga'"
                    estado = valor if coluna == "estado" else "'pendente'"
                    self.cur.execute(
                        "INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) "
                        f"VALUES (%s, {fase}, {estado}, now())", (t,))
                self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
                self.cur.execute("ROLLBACK TO SAVEPOINT s")

    def test_o_lote_muda_o_estado_o_prazo_e_o_resultado_e_nao_a_fase(self) -> None:
        """O prazo reescreve-o a reabertura de um pedido cancelado; a fase e o tenant, ninguem."""
        t = self.tenant()
        self.pedido(t)
        self.cur.execute("SET ROLE kamba_batch")
        self.cur.execute(
            "UPDATE platform.offboarding_run SET estado = 'em_curso', resultado = '{\"a\":1}', "
            "prazo_at = now() WHERE tenant_id = %s AND fase = 'purga'", (t,))
        self.assertEqual(self.cur.rowcount, 1)
        for instrucao in (
            "UPDATE platform.offboarding_run SET fase = 'certificado' "
            "WHERE tenant_id = %s AND fase = 'purga'",
            "DELETE FROM platform.offboarding_run WHERE tenant_id = %s",
        ):
            with self.subTest(instrucao=instrucao[:30]):
                self.cur.execute("SAVEPOINT s")
                with self.assertRaises(Exception) as erro:
                    self.cur.execute(instrucao, (t,))
                self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)
                self.cur.execute("ROLLBACK TO SAVEPOINT s")
        self.cur.execute("RESET ROLE")

    def test_a_aplicacao_nao_le_nada(self) -> None:
        t = self.tenant()
        self.pedido(t)
        self.cur.execute("SET ROLE kamba_app")
        factories.contexto(self.cur, t)
        with self.assertRaises(Exception) as erro:
            self.cur.execute("SELECT count(*) FROM platform.offboarding_run")
        self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)

    def test_a_rls_esta_ligada_e_forcada(self) -> None:
        self.cur.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
            "WHERE oid = 'platform.offboarding_run'::regclass")
        self.assertEqual(tuple(self.cur.fetchone()), (True, True))
        t, outro = self.tenant(), self.tenant()
        self.pedido(t)
        # **O dono da tabela**, e nao a auditoria: o `FORCE` e o que obriga o
        # dono a passar pela politica, e e so para ele que um `NO FORCE` muda
        # alguma coisa (a mutacao «as fases perdem o FORCE da RLS»).
        self.cur.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'platform.offboarding_run'::regclass")
        dono = self.cur.fetchone()[0]
        self.cur.execute(f"SET ROLE {dono}")
        for contexto, esperado in ((t, 7), (outro, 0), (None, 0)):
            with self.subTest(contexto=contexto):
                factories.contexto(self.cur, contexto)
                self.cur.execute("SELECT count(*) FROM platform.offboarding_run WHERE tenant_id = %s", (t,))
                self.assertEqual(self.cur.fetchone()[0], esperado)
        self.cur.execute("RESET ROLE")

    def test_o_chr_subscreve_a_suspensao_e_o_encerramento(self) -> None:
        self.cur.execute(
            "SELECT tipo, versao_max, exige_ordem, activo FROM platform.evt_subscricoes "
            "WHERE consumer = 'chr' ORDER BY tipo")
        self.assertEqual(
            [tuple(r) for r in self.cur.fetchall()],
            [("tenant.activated", 1, False, True), ("tenant.closed", 1, False, True),
             ("tenant.suspended", 1, False, True)],
        )

    def test_o_downgrade_recusa_com_fases_escritas(self) -> None:
        """Achado 11: a tabela e o registo das purgas. Nao exige estar na cabeca."""
        revisao = next((_RAIZ / "db" / "migrations" / "versions").glob("*_offboarding.py"))
        anterior = re.search(r'(?m)^down_revision = "([^"]+)"', revisao.read_text(encoding="utf-8")).group(1)
        ligacao_propria = self.ligar("admin")
        cur = ligacao_propria.cursor()
        tenant = factories.tenant(cur)
        cur.execute(
            "INSERT INTO platform.offboarding_run (tenant_id, fase, prazo_at) VALUES (%s, 'verificacao', now())",
            (tenant,))
        ligacao_propria.commit()
        try:
            resultado = alembic("downgrade", anterior)
            self.assertNotEqual(resultado.returncode, 0)
            self.assertIn("downgrade da 0068 recusado", resultado.stderr + resultado.stdout)
        finally:
            cur.execute("DELETE FROM platform.offboarding_run WHERE tenant_id = %s", (tenant,))
            cur.execute("DELETE FROM platform.tenants WHERE id = %s", (tenant,))
            ligacao_propria.commit()
            # **A descida recusada na 0068 ja tinha descido o que esta por cima
            # dela**: cada revisao corre na sua transaccao, e so a da 0068
            # desfez. Sem voltar a cabeca, os ensaios seguintes da classe correm
            # numa base sem as tabelas das revisoes 0069 em diante — o que o
            # KAM-233 expos, ao pôr nos caminhos da purga tabelas dessas revisoes.
            alembic_ok("upgrade", "head")

    def test_os_caminhos_da_purga_sao_os_que_o_lote_pode_apagar(self) -> None:
        """Os caminhos foram medidos contra a base; isto mantem-nos medidos."""
        for caminho in CAMINHOS_DO_ENCERRAMENTO:
            for tabela in caminho.tabelas:
                with self.subTest(tabela=tabela):
                    self.cur.execute("SELECT has_table_privilege('kamba_batch', %s, 'DELETE')", (tabela,))
                    # KAM-397: o que se limpa nao se apaga, e o lote nem pode.
                    self.assertEqual(self.cur.fetchone()[0], not (caminho.limpar and tabela == caminho.tabela))
        # KAM-233 (`0086`): o lote le das operacionais so o `tenant_id`, e nao a
        # tabela inteira — o `BYPASSRLS` dele nao lhe da a marca nem o pedido.
        for tabela in SO_O_TENANT:
            with self.subTest(so_o_tenant=tabela):
                self.cur.execute("SELECT has_table_privilege('kamba_batch', %s, 'SELECT')", (tabela,))
                self.assertFalse(self.cur.fetchone()[0])
                self.cur.execute(
                    "SELECT has_column_privilege('kamba_batch', %s, 'tenant_id', 'SELECT')", (tabela,))
                self.assertTrue(self.cur.fetchone()[0])
        # O caso de onboarding nao: tres provas lhe apontam por FK.
        self.cur.execute("SELECT has_table_privilege('kamba_batch', 'platform.onboarding_case', 'DELETE')")
        self.assertFalse(self.cur.fetchone()[0])
        # E as do cofre nao: e por isso que saem pelo `apagar_contactos`.
        for tabela in ("platform.contacts", "platform.contact_deks", "platform.contact_details", "platform.contact_endpoints"):
            with self.subTest(tabela=tabela):
                self.cur.execute("SELECT has_table_privilege('kamba_batch', %s, 'DELETE')", (tabela,))
                self.assertFalse(self.cur.fetchone()[0])

    def test_o_delete_do_caso_e_recusado_pelas_tres_fk_sem_cascata(self) -> None:
        """KAM-233 (Q3b = A): mesmo com o privilegio, um caso com prova nao se apaga.

        Duas medicoes: o catalogo (as tres FK que apontam ao `onboarding_case`,
        todas sem cascata, `confdeltype = 'a'`, NO ACTION), e o `DELETE` de um
        caso com `kyc_check`, como o dono da base, que falha com 23503.
        """
        self.cur.execute(
            "SELECT conrelid::regclass::text, confdeltype FROM pg_constraint "
            "WHERE contype = 'f' AND confrelid = 'platform.onboarding_case'::regclass")
        fks = dict(self.cur.fetchall())
        # O conjunto **exacto**: uma FK nova ao caso muda o fundamento do certificado, e
        # tem de o avermelhar. Foi assim que a `0084` (KAM-236) trouxe a quarta, o OTP, e
        # a `0090` (KAM-239) a quinta, o estado do guia do ES.
        # As cinco de cima a purga apaga antes do caso (`0086`, e o OTP e o guia desde a
        # `0101`, KAM-248, decisao do fundador de 2026-12-09, P4 = A); as tres de baixo ficam.
        apagadas = {"platform.onboarding_gate", "platform.onboarding_smoke", "platform.waitlist_entry",
                    "platform.onboarding_otp", "platform.onboarding_guia",
                    # KAM-531: o aviso ao dono do registo.
                    "platform.onboarding_aviso"}
        ficam = {"platform.kyc_check", "platform.screening_decision", "platform.review_case"}
        self.assertEqual(set(fks), apagadas | ficam)
        caminhos = {t for c in CAMINHOS_DO_ENCERRAMENTO for t in c.tabelas}
        self.assertTrue(apagadas <= caminhos, "uma das tres deixou de sair antes do caso")
        self.assertFalse(ficam & caminhos)
        for prova, tipo in fks.items():
            with self.subTest(prova=prova):
                self.assertEqual(tipo, "a", f"{prova} deixou de apontar ao caso sem cascata")
        # E o DELETE de verdade, como o dono da base (que tem o privilegio): a FK recusa.
        tenant = factories.tenant(self.cur)
        factories.confianca(self.cur, tenant)
        self.cur.execute("SELECT count(*) FROM platform.kyc_check WHERE tenant_id = %s", (tenant,))
        self.assertGreater(self.cur.fetchone()[0], 0)
        self.cur.execute("SAVEPOINT caso")
        with self.assertRaises(Exception) as recusa:
            self.cur.execute("DELETE FROM platform.onboarding_case WHERE tenant_id = %s", (tenant,))
        self.assertEqual(sqlstate(recusa.exception), "23503")
        self.cur.execute("ROLLBACK TO SAVEPOINT caso")


# ---------------------------------------------------------------- exportacao


class TestExportacao(ComOffboarding):
    def ficheiros(self, ref) -> dict[str, bytes]:
        corpo = b"".join(self.armazenamento._motor.get(str(ref.key)))
        with zipfile.ZipFile(io.BytesIO(corpo)) as z:
            return {n: z.read(n) for n in z.namelist()}

    def test_a_exportacao_de_a_nunca_contem_dados_de_b(self) -> None:
        a, b = self.tenant(), self.tenant()
        sa, sb = self.semear(a), self.semear(b)
        # KAM-218: uma oferta e a prova de aceite de cada tenant, lidas pelo SQL
        # real das duas coleccoes novas.
        for tenant, sku in ((a, "sku-de-a"), (b, "sku-de-b")):
            self.cur.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado) "
                "VALUES (%s, %s, %s, 'fixo', 100, 'rascunho')", (tenant, sku, f"produto {sku}"))
            self.cur.execute(
                "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, preco_minor, actor_type, actor_id) "
                "VALUES (%s, %s, 'Luanda', 'Belas', 100, 'owner', 'ensaio')", (tenant, f"zona {sku}"))
            self.cur.execute(
                "INSERT INTO platform.pickup_points (tenant_id, nome, endereco, horario, preparacao_min, actor_type, actor_id) "
                "VALUES (%s, %s, 'Rua de ensaio', '{08:00-18:00,\"\",\"\",\"\",\"\",\"\",\"\"}', 0, 'owner', 'ensaio')",
                (tenant, f"ponto {sku}"))
            # KAM-391: dois sitios com stock, e o artigo repartido por eles.
            self.cur.execute(
                "WITH p AS (INSERT INTO platform.stock_points (tenant_id, nome, actor_type, actor_id) "
                "  VALUES (%s, %s, 'owner', 'ensaio'), (%s, %s, 'owner', 'ensaio') "
                "  RETURNING tenant_id, id) "
                "INSERT INTO platform.stock_levels (tenant_id, sku, ponto_id, quantidade) SELECT tenant_id, %s, id, 0 FROM p",
                (tenant, f"armazem {sku}", tenant, f"loja {sku}", sku))
            self.cur.execute(
                "INSERT INTO platform.bank_entries (tenant_id, data_movimento, valor_minor, referencia, origem, "
                "actor_type, actor_id) VALUES (%s, '2026-12-24', 100, upper(%s), 'escrita', 'owner', 'ensaio')",
                (tenant, sku))
            # KAM-406: uma encomenda em preparacao, com um artigo em falta.
            self.cur.execute(
                "WITH o AS (INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, "
                "  lines_snapshot, meio_pagamento) SELECT tenant_id, contact_id, %s, 1, '[]', 'numerario_loja' "
                "  FROM platform.contacts WHERE tenant_id = %s LIMIT 1 RETURNING id) SELECT id::text FROM o",
                (f"ik-{sku}", tenant))
            encomenda = self.cur.fetchone()[0]
            self.cur.execute(
                "WITH u AS (UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = 2, "
                "  expira_at = now() + interval '1 day' WHERE id = %s RETURNING tenant_id, id) "
                "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
                "SELECT tenant_id, id, 'criada', 'aguarda_pagamento', 'ensaio', 'ops', 'ops-1', 2 FROM u", (encomenda,))
            self.cur.execute(
                "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
                "VALUES (%s, %s, now(), 'loja', 'dono', 'ensaio')", (tenant, encomenda))
            self.cur.execute(
                "INSERT INTO platform.order_missing_items (tenant_id, order_id, linhas, valor_minor, actor_kind, actor_id) "
                "VALUES (%s, %s, jsonb_build_array(jsonb_build_object('sku', %s::text)), 1, 'dono', 'ensaio')",
                (tenant, encomenda, f"falta-{sku}"))
            self.cur.execute(
                "INSERT INTO platform.order_cancel_requests (tenant_id, order_id) VALUES (%s, %s)", (tenant, encomenda))
            # KAM-411: uma correccao proposta ao cliente.
            self.cur.execute(
                "INSERT INTO platform.order_corrections (tenant_id, order_id, tipo, motivo, estado, linhas, entrega_modo, "
                " entrega_minor, total_minor, currency, actor_kind, actor_id) VALUES (%s, %s, 'versao_nova', 'outro', "
                " 'proposta', jsonb_build_array(jsonb_build_object('sku', %s::text)), 'levantamento', 0, 1, 'AOA', 'dono', 'ensaio')",
                (tenant, encomenda, f"corrigida-{sku}"))
            # KAM-408: um passo da entrega.
            self.cur.execute(
                "INSERT INTO platform.order_delivery_log (tenant_id, order_id, version, para, actor_kind, actor_id) "
                "VALUES (%s, %s, 1, 'em_transito', 'dono', 'ensaio')", (tenant, encomenda))
            factories.aceitar_contratos_vigentes(self.cur, tenant)
        self.cur.execute("SELECT signatario_ref::text FROM platform.contract_acceptance WHERE tenant_id = %s", (a,))
        assinante_a = self.cur.fetchone()[0]
        self.cur.execute("SELECT signatario_ref::text FROM platform.contract_acceptance WHERE tenant_id = %s", (b,))
        assinante_b = self.cur.fetchone()[0]
        # KAM-098: o texto das conversas, o de quem escreve e o da loja.
        for tenant, letra in ((a, "a"), (b, "b")):
            self.cur.execute("UPDATE platform.agent_messages SET texto = %s WHERE tenant_id = %s", (f"escrito-em-{letra}", tenant))
            self.cur.execute("UPDATE platform.agent_replies SET texto = %s WHERE tenant_id = %s", (f"dito-em-{letra}", tenant))
        self.pedido(a, pendentes="concluida")
        r = exportar(self.batch, self.app, a, self.armazenamento, D0 + timedelta(days=2))
        conteudo = b"".join(self.ficheiros(r["ref"]).values())
        for valor in ("escrito-em-a", "dito-em-a"):
            self.assertIn(valor.encode(), conteudo)
        for valor in ("escrito-em-b", "dito-em-b"):
            self.assertNotIn(valor.encode(), conteudo)
        self.assertEqual(r["manifesto"]["coleccoes"]["mensagens"], 2)
        for valor in (sa["contacto"], sa["conversa"], "sku-de-a", "SKU-DE-A", "falta-sku-de-a", "corrigida-sku-de-a", assinante_a):
            self.assertIn(valor.encode(), conteudo)
        for valor in (b, sb["contacto"], sb["conversa"], sb["canal"], "sku-de-b", "SKU-DE-B", assinante_b):
            with self.subTest(valor=valor):
                self.assertNotIn(valor.encode(), conteudo)
        self.assertEqual(r["manifesto"]["coleccoes"]["clientes"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["conversas"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["ofertas"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["zonas_de_entrega"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["pontos_de_levantamento"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["pontos_de_stock"], 2)
        self.assertEqual(r["manifesto"]["coleccoes"]["stock_por_ponto"], 2)
        self.assertEqual(r["manifesto"]["coleccoes"]["entradas_do_banco"], 1)
        self.assertIn("devolucoes", r["manifesto"]["coleccoes"])
        self.assertEqual(r["manifesto"]["coleccoes"]["preparacoes"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["artigos_em_falta"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["pedidos_de_cancelamento"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["correccoes"], 1)
        self.assertEqual(r["manifesto"]["coleccoes"]["entregas"], 1)
        self.assertGreaterEqual(r["manifesto"]["coleccoes"]["aceites"], 1)

    def test_o_manifesto_leva_o_sha256_de_cada_ficheiro(self) -> None:
        import hashlib
        a = self.tenant()
        self.semear(a)
        self.pedido(a, pendentes="concluida")
        r = exportar(self.batch, self.app, a, self.armazenamento, D0 + timedelta(days=2))
        ficheiros = self.ficheiros(r["ref"])
        manifesto = json.loads(ficheiros.pop("manifesto.json"))
        self.assertEqual(manifesto["versao"], "1.17.0")
        self.assertEqual(sorted(f["nome"] for f in manifesto["ficheiros"]), sorted(ficheiros))
        for f in manifesto["ficheiros"]:
            self.assertEqual(hashlib.sha256(ficheiros[f["nome"]]).hexdigest(), f["sha256"])
        self.assertIn({"coleccao": "catalogo", "razao": manifesto["indisponiveis"][0]["razao"]},
                      manifesto["indisponiveis"])

    def test_sai_de_um_tenant_suspenso(self) -> None:
        """KAM-058, criterio 7: a suspensao nao bloqueia o titular de exportar."""
        a = self.tenant(estado="suspenso")
        s = self.semear(a)
        self.pedido(a, pendentes="concluida")
        r = exportar(self.batch, self.app, a, self.armazenamento, D0 + timedelta(days=2))
        self.assertIn(s["contacto"].encode(), b"".join(self.ficheiros(r["ref"]).values()))
        self.assertEqual(self.fase(a, "exportacao")[0], "concluida")
        self.cur.execute("SELECT estado FROM platform.tenants WHERE id = %s", (a,))
        self.assertEqual(self.cur.fetchone()[0], "suspenso", "exportar nao muda o estado")

    def test_o_titular_exporta_os_seus_dados_de_um_tenant_suspenso(self) -> None:
        """KAM-058, criterio 7, pela exportacao do titular do KAM-070 (achado 9).

        A exportacao dos direitos (`direitos.exportacao.exportar`) nao le o estado
        do tenant: um contacto de uma loja suspensa recebe os seus dados como o de
        uma activa, sem pedido de encerramento nenhum.
        """
        from kamba_core import tenant_guard
        from kamba_core.direitos.contrato import Pedido, TIPO_EXPORTACAO
        from kamba_core.direitos.exportacao import exportar as exportar_do_titular

        t = self.tenant(estado="suspenso")
        s = self.semear(t)
        pedido = Pedido(str(uuid.uuid4()), t, s["contacto"], TIPO_EXPORTACAO, "recebido",
                        "subcontratante", D0, 30, D0 + timedelta(days=30))
        ligacao = self.app()
        with tenant_guard.tx(ligacao, t) as cursor:
            exportado = exportar_do_titular(cursor, pedido)
        self.assertEqual(exportado["contact_id"], s["contacto"])
        self.assertEqual([str(c["contact_id"]) for c in exportado["coleccoes"]["contacto"]], [s["contacto"]])
        self.assertEqual([str(c["id"]) for c in exportado["coleccoes"]["conversas"]], [s["conversa"]])
        self.cur.execute("SELECT estado FROM platform.tenants WHERE id = %s", (t,))
        self.assertEqual(self.cur.fetchone()[0], "suspenso")

    def test_cada_geracao_e_auditada(self) -> None:
        a = self.tenant()
        self.pedido(a, pendentes="concluida")
        for n in (1, 2):
            r = exportar(self.batch, self.app, a, self.armazenamento, D0 + timedelta(days=2 + n))
            self.assertEqual(r["geracao"], n)
        self.cur.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s "
            "AND entity = 'offboarding_exportacao' AND action = 'batch.run'", (a,))
        self.assertEqual(self.cur.fetchone()[0], 2)
        self.assertEqual(self.fase(a, "exportacao")[1]["geracoes"], 2)

    def test_sem_pendentes_fechados_ou_cancelado_nao_exporta(self) -> None:
        a = self.tenant()
        self.pedido(a)
        with self.assertRaises(FaseForaDeOrdem):
            exportar(self.batch, self.app, a, self.armazenamento, D0)
        b = self.tenant()
        self.pedido(b, pendentes="concluida")
        self.cur.execute(
            "UPDATE platform.offboarding_run SET resultado = resultado || '{\"cancelado_at\":\"x\"}' "
            "WHERE tenant_id = %s AND fase = 'verificacao'", (b,))
        with self.assertRaises(FaseForaDeOrdem):
            exportar(self.batch, self.app, b, self.armazenamento, D0)

    def test_a_ligacao_expirada_ou_de_outro_tenant_e_recusada(self) -> None:
        """Adversarial (e): o 403."""
        a, b = self.tenant(), self.tenant()
        self.pedido(a, pendentes="concluida")
        agora = D0 + timedelta(days=2)
        r = exportar(self.batch, self.app, a, self.armazenamento, agora)
        token = ligacao_assinada(CHAVE, a, str(r["ref"].key), agora)
        self.assertTrue(abrir_ligacao(CHAVE, token, a, agora + timedelta(hours=23), self.armazenamento))
        for nome, tenant, quando in (("expirada", a, agora + timedelta(hours=24)),
                                     ("outro tenant", b, agora)):
            with self.subTest(nome=nome), self.assertRaises(LigacaoRecusada):
                abrir_ligacao(CHAVE, token, tenant, quando, self.armazenamento)


# --------------------------------------------------------------------- purga


class TestPurga(ComOffboarding):
    def test_apaga_pelos_caminhos_regista_e_retem_o_resto(self) -> None:
        a, b = self.tenant(), self.tenant()
        sa = self.semear(a)
        sb = self.semear(b)
        # KAM-233: as operacionais da `0086`, nos dois tenants.
        self.semear_operacionais(a, sa["contacto"])
        self.semear_operacionais(b, sb["contacto"])
        self.ate_a_purga(a)
        r = purgar(self.batch, a, D31)
        # Varrimento: zero linhas do tenant nas tabelas com caminho.
        for caminho in CAMINHOS_DO_ENCERRAMENTO:
            for tabela in caminho.tabelas:
                with self.subTest(tabela=tabela):
                    self.assertEqual(self.contar(tabela, a), 1 if caminho.limpar else 0)
        # KAM-397: a linha do ponto fica para as encomendas, sem o que pode ser de uma pessoa.
        self.cur.execute(
            "SELECT tenant_id::text, endereco, contacto_publico, activo, actor_id FROM platform.pickup_points "
            " WHERE tenant_id IN (%s, %s)", (a, b))
        self.assertEqual({tuple(l) for l in self.cur.fetchall()}, {
            (a, "Endereço removido", None, False, "offboarding"),
            (b, "Rua da Samba, 12", "+244222345678", True, "dono-1"),
        })
        # O tenant B ficou inteiro.
        for tabela in ("platform.conversations", "platform.tenant_channels",
                       "platform.agent_messages", "platform.agent_replies"):
            self.assertEqual(self.contar(tabela, b), 1, tabela)
        for tabela in OPERACIONAIS_SEMEADAS:
            with self.subTest(de_b=tabela):
                self.assertEqual(self.contar(tabela, b), 1)
        # O contacto nao tem caminho sem o cofre, e diz-se.
        self.assertEqual(self.contar("platform.contacts", a), 1)
        log = self.purge_log(r["execucao_id"])
        self.assertIn(("platform.conversations", "ok", None, 1), log)
        self.assertIn(("platform.tenant_channels", "ok", None, 1), log)
        self.assertIn(("platform.contacts", "recusada", "sem_caminho", 0), log)
        for tabela in OPERACIONAIS_SEMEADAS:
            with self.subTest(apagada=tabela):
                self.assertIn((tabela, "ok", None, 1), log)
        # O KYC e a fraude ficam por parecer (Q3 = B), no `purge_log` real.
        for tabela in RETIDAS_POR_PARECER:
            with self.subTest(retida=tabela):
                self.assertIn((tabela, "retida", "branqueamento_sem_parecer", 0), log)
        self.assertEqual({t for t, res, *_ in log if res == "recusada"} | set(RETIDAS_POR_PARECER),
                         set(r["retidas"]))
        self.assertEqual(self.fase(a, "purga")[0], "concluida")
        self.assertEqual(r["apagadas"]["platform.conversations"], 1)
        self.assertTrue(sa)

    def test_com_o_cofre_os_contactos_saem_e_ficam_registados(self) -> None:
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        chamados: list[str] = []
        r = purgar(self.batch, a, D31, apagar_contactos=lambda t: (chamados.append(t), 1)[1])
        self.assertEqual(chamados, [a])
        self.assertIn(("platform.contacts", "ok", None, 1), self.purge_log(r["execucao_id"]))

    def test_repetir_nao_duplica(self) -> None:
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        primeira = purgar(self.batch, a, D31)
        segunda = purgar(self.batch, a, D31 + timedelta(hours=1))
        self.assertEqual(primeira["execucao_id"], segunda["execucao_id"])
        self.cur.execute("SELECT count(DISTINCT execucao_id) FROM platform.purge_log "
                         "WHERE tenant_id = %s AND tabela <> ALL(%s)", (a, list(UNIDADES_EXTERNAS)))
        self.assertEqual(self.cur.fetchone()[0], 1)

    def test_um_crash_a_meio_retoma_e_conclui(self) -> None:
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        tentativas = []

        def cofre(t: str) -> int:
            tentativas.append(t)
            if len(tentativas) == 1:
                raise RuntimeError("o cofre caiu a meio")
            return 1

        r = purgar(self.batch, a, D31, apagar_contactos=cofre)
        self.assertEqual(r["falhas"], ["platform.contacts"])
        self.assertEqual(self.fase(a, "purga")[0], "falhada")
        self.assertEqual(self.contar("platform.conversations", a), 0, "o que correu ficou feito")
        r = purgar(self.batch, a, D31 + timedelta(hours=1), apagar_contactos=cofre)
        self.assertEqual(r["falhas"], [])
        self.assertEqual(self.fase(a, "purga")[0], "concluida")

    def test_disputa_aberta_suspende_a_purga(self) -> None:
        """Adversarial (c)."""
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        hold.aplicar(self.cur, tenant_id=a, contact_id=None, actor_type="staff",
                     actor_id="ensaio", motivo_ref="disputa-de-ensaio")
        r = purgar(self.batch, a, D31)
        self.assertEqual(r["disputa"], ["hold_tenant"])
        self.assertEqual(self.fase(a, "purga")[0], "suspensa_disputa")
        self.assertEqual(self.contar("platform.conversations", a), 1, "nada saiu")
        self.cur.execute("SELECT DISTINCT resultado, motivo FROM platform.purge_log "
                         "WHERE tenant_id = %s AND tabela <> ALL(%s)", (a, list(UNIDADES_EXTERNAS)))
        self.assertEqual([tuple(r) for r in self.cur.fetchall()], [("retida", "hold_tenant")])
        # Levantado o hold, a purga corre.
        hold.levantar(self.cur, tenant_id=a, contact_id=None, actor_type="staff",
                      actor_id="ensaio", motivo_ref="disputa-de-ensaio")
        purgar(self.batch, a, D31 + timedelta(days=1))
        self.assertEqual(self.contar("platform.conversations", a), 0)

    def test_pedido_cancelado_nao_apaga_nada(self) -> None:
        """Adversarial (b): cancelado em D3."""
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        self.cur.execute(
            "UPDATE platform.offboarding_run SET resultado = resultado || "
            "'{\"cancelado_at\":\"2026-11-03T00:00:00+00:00\"}' "
            "WHERE tenant_id = %s AND fase = 'verificacao'", (a,))
        with self.assertRaises(FaseForaDeOrdem):
            purgar(self.batch, a, D31)
        self.assertEqual(self.contar("platform.conversations", a), 1)
        self.assertEqual(self.contar("platform.tenant_channels", a), 1)

    def test_antes_do_d30_ou_sem_revogacao_nao_purga(self) -> None:
        a = self.tenant()
        self.ate_a_purga(a)
        with self.assertRaises(FaseForaDeOrdem):
            purgar(self.batch, a, D0 + timedelta(days=29))
        b = self.tenant()
        self.pedido(b, pendentes="concluida", exportacao="concluida")
        with self.assertRaises(FaseForaDeOrdem):
            purgar(self.batch, b, D31)

    def test_o_restauro_traz_o_tenant_de_volta_e_a_reaplicacao_volta_a_apaga_lo(self) -> None:
        """Criterio 10 e adversarial (d), com restauro simulado."""
        a = self.tenant()
        self.ate_a_purga(a)
        antes_da_purga = D31 - timedelta(hours=1)
        purgar(self.batch, a, D31)
        externos = tenants_purgados(self.cur)
        self.assertIn(a, [t for t, _ in externos])
        # O «restauro»: uma copia de antes da purga traz o canal e a conversa de volta.
        s = self.semear(a)
        self.assertEqual(self.contar("platform.conversations", a), 1)
        # Uma copia de depois da purga nao pede reaplicacao.
        self.assertEqual(
            reaplicar_apos_restauro(self.batch, D31 + timedelta(hours=1), D31 + timedelta(days=1),
                                    purgados_externos=externos, holds_externos=hold.Holds()),
            [])
        self.assertEqual(self.contar("platform.conversations", a), 1)
        reapagados = reaplicar_apos_restauro(
            self.batch, antes_da_purga, D31 + timedelta(days=1),
            purgados_externos=externos, holds_externos=hold.Holds())
        self.assertEqual(reapagados, [a])
        self.assertEqual(self.contar("platform.conversations", a), 0)
        self.assertEqual(self.contar("platform.tenant_channels", a), 0)
        # A copia era de antes do encerramento: o tenant voltou `ativo`, e a
        # reaplicacao encerra-o outra vez pela porta, com o evento (achado 10).
        self.cur.execute("SELECT estado FROM platform.tenants WHERE id = %s", (a,))
        self.assertEqual(self.cur.fetchone()[0], "encerrado")
        self.cur.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'tenant.closed'", (a,))
        self.assertEqual(self.cur.fetchone()[0], 1)
        self.assertTrue(s)

    def test_sem_o_chatwoot_e_a_fila_em_ok_a_handoff_accounts_fica(self) -> None:
        """KAM-332, criterio 6: a conta le-se da `handoff_accounts`; sai depois das unidades de fora."""
        a = self.tenant()
        self.semear(a)
        self.pedido(a, pendentes="concluida", canal="concluida", exportacao="concluida", revogacao="concluida")
        conta = uuid.uuid4().int % 10**9 + 1
        self.cur.execute(
            "INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, bot_id, "
            "provider_user_id, token_ref, user_token_ref) "
            "VALUES (%s, 'chatwoot', %s, 1, 1, %s, 'ref-do-bot', 'ref-do-utilizador')", (a, conta, conta))
        with self.assertRaises(FaseForaDeOrdem):
            purgar(self.batch, a, D31)
        # A ultima de uma unidade em `falhou` tambem espera, mesmo com um `ok` antes.
        self.unidades_de_fora(a, iniciado=D31 - timedelta(hours=2))
        self.unidades_de_fora(a, resultado="falhou", iniciado=D31 - timedelta(hours=1))
        with self.assertRaises(FaseForaDeOrdem):
            purgar(self.batch, a, D31)
        self.assertEqual(self.contar("platform.handoff_accounts", a), 1)
        self.assertEqual(self.contar("platform.conversations", a), 1, "nada saiu")
        self.assertEqual(self.fase(a, "purga")[0], "em_curso")
        self.cur.execute("SELECT count(*) FROM platform.purge_log WHERE tenant_id = %s AND tabela <> ALL(%s)",
                         (a, list(UNIDADES_EXTERNAS)))
        self.assertEqual(self.cur.fetchone()[0], 0, "a espera nao escreve")
        fora = self.unidades_de_fora(a, iniciado=D31)
        r = purgar(self.batch, a, D31)
        self.assertEqual(self.contar("platform.handoff_accounts", a), 0)
        self.assertEqual(self.fase(a, "purga")[0], "concluida")
        self.assertIn(fora, r["execucoes"])
        # E o certificado le-as: o Chatwoot e a fila nas apagadas, e o Chatwoot fora do que fica.
        entregues: list[bytes] = []
        emitir_certificado(self.batch, a, D31, chave=CHAVE, kid="k", copias_expiram_em_dias=35,
                           entregar=lambda t, corpo: (entregues.append(corpo), True)[1])
        cert = json.loads(entregues[0])
        self.assertIn({"escopo": "chatwoot", "objectos": 1}, cert["apagadas"])
        self.assertIn({"escopo": "fila", "objectos": 1}, cert["apagadas"])
        self.assertNotIn("chatwoot", {x.get("escopo") for x in cert["retidas"]})

    def test_a_reaplicacao_exige_as_fontes_de_fora(self) -> None:
        with self.assertRaises(ValueError):
            reaplicar_apos_restauro(self.batch, D0, D31, purgados_externos=None,  # type: ignore[arg-type]
                                    holds_externos=hold.Holds())

    def test_o_que_nao_tem_caminho_e_o_resto_da_classe_relacao(self) -> None:
        relacao = {t.nome for t in politica.classe("relacao").tabelas}
        com = {c.tabela for c in CAMINHOS_DO_ENCERRAMENTO}
        self.assertTrue(com <= relacao, com - relacao)
        self.assertTrue(set(sem_caminho()) <= relacao)


# --------------------------------------------------------------- certificado


def _retencao_das_copias() -> int:
    texto = (_RAIZ / "infra" / "backup" / "cobertura.yaml").read_text(encoding="utf-8")
    return int(re.search(r"(?m)^\s*retencao_dias:\s*(\d+)\s*$", texto).group(1))



class TestCicloDosDados(ComOffboarding):
    """KAM-210, criterio 1: a listagem do ciclo das fases de dados, contra a base."""

    def test_a_listagem_traz_so_as_fases_que_ja_podem_correr(self) -> None:
        from kamba_core.offboarding.processo import fases_por_correr

        concluidas = dict(canal="concluida", pendentes="concluida",
                          exportacao="concluida", revogacao="concluida")
        exporta = self.tenant()
        self.pedido(exporta, pendentes="concluida")
        espera = self.tenant()
        self.pedido(espera)
        purga = self.tenant()
        self.pedido(purga, **concluidas)
        cedo = self.tenant()
        self.pedido(cedo, d0=D0 + timedelta(days=20), **concluidas)
        falhada = self.tenant()
        self.pedido(falhada, purga="falhada", **concluidas)
        disputa = self.tenant()
        self.pedido(disputa, purga="suspensa_disputa", **concluidas)
        certificado = self.tenant()
        self.pedido(certificado, purga="concluida", **concluidas)
        cancelado = self.tenant()
        self.pedido(cancelado, pendentes="concluida")
        self.cur.execute(
            "UPDATE platform.offboarding_run SET resultado = resultado || '{\"cancelado_at\": \"x\"}'::jsonb "
            "WHERE tenant_id = %s AND fase = 'verificacao'", (cancelado,))
        meus = {exporta, espera, purga, cedo, falhada, disputa, certificado, cancelado}
        listadas = [(t, f) for t, f in fases_por_correr(self.batch, D0 + timedelta(days=31)) if t in meus]
        self.assertEqual(sorted(listadas), sorted([
            (exporta, "exportacao"), (purga, "purga"), (certificado, "certificado")]))


class TestCertificado(ComOffboarding):
    def purgado(self) -> str:
        a = self.tenant()
        self.semear(a)
        self.ate_a_purga(a)
        purgar(self.batch, a, D31)
        return a

    def test_lista_o_que_saiu_e_o_que_ficou_e_nao_promete_as_copias(self) -> None:
        a = self.purgado()
        entregues: list[bytes] = []
        r = emitir_certificado(
            self.batch, a, D31, chave=CHAVE, kid="k-ensaio",
            copias_expiram_em_dias=_retencao_das_copias(),
            entregar=lambda t, corpo: (entregues.append(corpo), True)[1])
        self.assertEqual(self.fase(a, "certificado")[0], "concluida")
        cert = json.loads(entregues[0])
        self.assertTrue(verificar_certificado(cert, CHAVE))
        self.assertIn({"tabela": "platform.conversations", "linhas": 1}, cert["apagadas"])
        retidas = {x.get("classe") or x.get("tabela") for x in cert["retidas"]}
        self.assertTrue({"fiscal_pagamentos", "fiscal_encomendas", "platform.contacts"} <= retidas)
        for x in cert["retidas"]:
            self.assertTrue(x["fundamento"])
        # KAM-233 (Q3b = A): o caso de onboarding fica, e o certificado nomeia as tres FK.
        caso = next(x for x in cert["retidas"] if x.get("tabela") == "platform.onboarding_case")
        for fk in ("kyc_check", "screening_decision", "review_case"):
            self.assertIn(fk, caso["fundamento"])
        # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): o OTP e o guia saem pela purga.
        for fk in ("onboarding_otp", "onboarding_guia"):
            self.assertNotIn(fk, caso["fundamento"])
        # E o KYC e a fraude, retidos por parecer.
        for tabela in RETIDAS_POR_PARECER:
            fundamento = next(x["fundamento"] for x in cert["retidas"] if x.get("tabela") == tabela)
            self.assertIn("branqueamento", fundamento)
        self.assertFalse(cert["copias_de_seguranca"]["apagamento_afirmado"])
        self.assertEqual(
            datetime.fromisoformat(cert["copias_de_seguranca"]["podem_conter_dados_ate"]) - D31,
            timedelta(days=35))
        self.assertEqual(r["sha256"], cert["sha256"])
        # Alterado, nao verifica.
        cert["apagadas"][0]["linhas"] += 1
        self.assertFalse(verificar_certificado(cert, CHAVE))

    def test_a_entrega_que_falha_repete_o_mesmo_documento(self) -> None:
        a = self.purgado()
        primeira = emitir_certificado(self.batch, a, D31, chave=CHAVE, kid="k", copias_expiram_em_dias=35,
                                      entregar=lambda *_: False)
        self.assertEqual(self.fase(a, "certificado")[0], "em_curso")
        segunda = emitir_certificado(self.batch, a, D31 + timedelta(days=1), chave=CHAVE, kid="k",
                                     copias_expiram_em_dias=35, entregar=lambda *_: True)
        self.assertEqual(primeira["sha256"], segunda["sha256"])
        self.assertEqual(self.fase(a, "certificado")[0], "concluida")

    def test_o_certificado_espera_guardado_pela_entrega_do_painel_ou_do_email(self) -> None:
        """KAM-098: este processo guarda-o e nao o entrega; o contacto do dono so sai depois de ele o ter."""
        from kamba_core.offboarding.certificado import entrega_pelo_titular
        from kamba_core.offboarding.processo import fases_por_correr

        a = self.purgado()
        self.cur.execute(
            "INSERT INTO platform.owner_contacts (tenant_id, canal, endereco_enc, verificado_at) "
            "VALUES (%s, 'email', %s, now())", (a, b"x" * 60))
        emitir = lambda dia: emitir_certificado(  # noqa: E731
            self.batch, a, D31 + timedelta(days=dia), chave=CHAVE, kid="k", copias_expiram_em_dias=35,
            entregar=entrega_pelo_titular)
        contacto = factories.contacto(self.cur, a)
        self.cur.execute(
            "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, "
            "contact_id, decidido_at) VALUES (%s, 'troca:x', %s, true, now(), 'feita', %s, now())", (a, "ab" * 32, contacto))
        por_correr = lambda: [f for t, f in fases_por_correr(self.batch, D31 + timedelta(days=5)) if t == a]  # noqa: E731
        self.assertEqual(por_correr(), ["certificado"])
        emitir(0)
        estado, resultado = self.fase(a, "certificado")
        self.assertEqual(estado, "em_curso")
        self.assertTrue(verificar_certificado(resultado["documento"], CHAVE))
        self.assertEqual(self.contar("platform.owner_contacts", a), 1)
        self.assertEqual(self.contar("platform.owner_phone_changes", a), 1, "e quem diz a quem se entrega")
        self.assertEqual(por_correr(), [], "guardado e por entregar, ja nao ha o que este processo faca")
        # O `onboarding-web` manda-o, ou o dono descarrega-o, e o lote escreve a entrega.
        self.cur.execute(
            "UPDATE platform.offboarding_run SET resultado = resultado || "
            "'{\"entrega\": {\"canal\": \"email\"}}'::jsonb WHERE tenant_id = %s AND fase = 'certificado'", (a,))
        self.assertEqual(por_correr(), ["certificado"])
        emitir(1)
        estado, depois = self.fase(a, "certificado")
        self.assertEqual(estado, "concluida")
        self.assertEqual(depois["documento"], resultado["documento"], "o dono ainda o descarrega")
        self.assertEqual(self.contar("platform.owner_contacts", a), 0)
        self.assertEqual(self.contar("platform.owner_phone_changes", a), 0)

    def test_sem_purga_concluida_nao_ha_certificado(self) -> None:
        a = self.tenant()
        self.ate_a_purga(a)
        with self.assertRaises(FaseForaDeOrdem):
            emitir_certificado(self.batch, a, D31, chave=CHAVE, kid="k", copias_expiram_em_dias=35,
                               entregar=lambda *_: True)


# ------------------------------------------------- os contactos pelo cofre


class TestPurgaPeloCofre(ComOffboarding):
    """KAM-218, criterio 6: o *crypto-shredding* do KAM-008 na purga, como `kamba_identity`."""

    def cofre(self):
        return LigacaoDeEnsaio(self.conexao, PAPEL_DO_COFRE)

    def contacto_com_cifra(self, tenant: str) -> str:
        contacto = factories.contacto(self.cur, tenant)
        dek = factories.dek(self.cur, tenant, contacto)
        factories.endpoint_bsuid(self.cur, tenant, contacto, dek)
        factories.endpoint_telefone(self.cur, tenant, contacto, dek)
        self.cur.execute(
            "INSERT INTO platform.contact_details (tenant_id, contact_id, campo, estado, valor_enc, dek_id) "
            "VALUES (%s, %s, 'nome', 'dado', '\\x01', %s)", (tenant, contacto, dek))
        # KAM-395: uma morada de entrega, com a mesma chave.
        self.cur.execute(
            "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, bairros, preco_minor, "
            " activa, actor_type, actor_id) "
            "VALUES (%s, 'Viana', 'Luanda', 'Viana', '{Zango}', 150000, true, 'owner', 'dono-1') RETURNING id",
            (tenant,))
        zona = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO platform.delivery_addresses (tenant_id, contact_id, zona_id, referencia_enc, dek_id, "
            " expira_at) VALUES (%s, %s, %s, '\\x01', %s, now() + interval '1 day')",
            (tenant, contacto, zona, dek))
        return contacto

    def test_os_contactos_de_a_saem_pelo_cofre_e_os_de_b_ficam(self) -> None:
        a, b = self.tenant(), self.tenant()
        self.semear(a)
        self.contacto_com_cifra(a)
        cb = self.contacto_com_cifra(b)
        self.ate_a_purga(a)
        r = purgar(self.batch, a, D31, apagar_contactos=apagar_contactos_pelo_cofre(self.cofre))
        self.assertEqual(self.contar("platform.contact_endpoints", a), 0)
        self.cur.execute("SELECT count(*) FROM platform.contact_deks WHERE tenant_id = %s "
                         "AND (wrapped_dek IS NOT NULL OR destroyed_at IS NULL)", (a,))
        self.assertEqual(self.cur.fetchone()[0], 0, "o embrulho de cada DEK de A foi destruido")
        self.cur.execute("SELECT count(*) FROM platform.contacts WHERE tenant_id = %s "
                         "AND (erased_at IS NULL OR phone_hmac IS NOT NULL)", (a,))
        self.assertEqual(self.cur.fetchone()[0], 0)
        self.assertEqual(self.contar("platform.contact_details", a), 0)
        # B intacto: os endpoints, os dados, a DEK embrulhada e o contacto vivo.
        self.assertEqual(self.contar("platform.contact_details", b), 1)
        self.assertEqual(self.contar("platform.contact_endpoints", b), 2)
        self.assertEqual(self.contar("platform.delivery_addresses", b), 1)
        self.cur.execute("SELECT wrapped_dek IS NOT NULL FROM platform.contact_deks WHERE tenant_id = %s", (b,))
        self.assertTrue(self.cur.fetchone()[0])
        self.cur.execute("SELECT erased_at FROM platform.contacts WHERE contact_id = %s", (cb,))
        self.assertIsNone(self.cur.fetchone()[0])
        registos = self.purge_log(r["execucao_id"])
        # As tabelas do cofre, cada uma com a sua linha: a das DEK e a prova
        # do *crypto-shredding* (achado 1 da revisao adversarial).
        self.assertIn(("platform.contact_endpoints", "ok", None, 2), registos)
        self.assertIn(("platform.contact_details", "ok", None, 1), registos)
        self.assertIn(("platform.delivery_addresses", "ok", None, 1), registos)
        self.assertIn(("platform.contact_deks", "ok", None, 1), registos)
        self.assertIn(("platform.contacts", "ok", None, 2), registos)

    def test_repetir_nao_marca_nada_de_novo(self) -> None:
        a = self.tenant()
        self.contacto_com_cifra(a)
        apagar = apagar_contactos_pelo_cofre(self.cofre)
        self.assertEqual(apagar(a), {"platform.contact_endpoints": 2, "platform.contact_details": 1,
                                     "platform.delivery_addresses": 1, "platform.contact_deks": 1,
                                     "platform.contacts": 1})
        self.cur.execute("SELECT erased_at FROM platform.contacts WHERE tenant_id = %s", (a,))
        antes = self.cur.fetchone()[0]
        self.assertEqual(apagar(a), {"platform.contact_endpoints": 0, "platform.contact_details": 0,
                                     "platform.delivery_addresses": 0, "platform.contact_deks": 0,
                                     "platform.contacts": 0})
        self.cur.execute("SELECT erased_at FROM platform.contacts WHERE tenant_id = %s", (a,))
        self.assertEqual(self.cur.fetchone()[0], antes, "a data do apagamento nao muda")

    def test_o_lote_nao_tem_o_privilegio_que_o_cofre_usa(self) -> None:
        """O controlo: com o papel do lote, a mesma porta falha, e e por isso que leva o seu."""
        a = self.tenant()
        self.contacto_com_cifra(a)
        with self.assertRaises(Exception):
            apagar_contactos_pelo_cofre(self.batch)(a)


if __name__ == "__main__":
    import unittest

    unittest.main()


# ----------------------------------------------------- a revisao 0086 (KAM-233)


class TestDowngradeDaPurgaDasOperacionais(ComOffboarding):
    """A `0086` desce e volta, e recusa descer com uma retencao por parecer escrita.

    **Desce pelo `down_revision` lido do ficheiro, e nao por `-1`**, e volta a
    cabeca no fim, pela razao do `test_contacto_da_encomenda.py`: o numero da
    `0086` e o da vaga do lote, e a revisao de baixo e de outro ticket.
    """

    def _abaixo(self) -> str:
        [ficheiro] = (_RAIZ / "db" / "migrations" / "versions").glob("*_purga_das_operacionais.py")
        return re.search(r'(?m)^down_revision = "([^"]+)"', ficheiro.read_text(encoding="utf-8")).group(1)

    def _pode(self, privilegio: str) -> bool:
        self.cur.execute("SELECT has_table_privilege('kamba_batch', 'platform.owner_actions', %s)", (privilegio,))
        return self.cur.fetchone()[0]

    def test_desce_volta_e_recusa_com_o_motivo_novo_escrito(self) -> None:
        tenant = factories.tenant(self.cur)
        execucao = str(uuid.uuid4())
        self.cur.execute(
            "INSERT INTO platform.purge_log (execucao_id, classe, tabela, tenant_id, modo, resultado, "
            "motivo, linhas, politica_versao, iniciado_at) VALUES "
            "(%s, 'relacao', 'platform.kyc_check', %s, 'efectiva', 'retida', "
            "'branqueamento_sem_parecer', 0, 'v', now())",
            (execucao, tenant))
        self.conexao.commit()
        try:
            recusa = alembic("downgrade", self._abaixo())
            self.assertNotEqual(recusa.returncode, 0, "desceu com uma retencao por parecer escrita")
            self.assertIn("purge_log_motivo_ck", recusa.stderr + recusa.stdout)
        finally:
            self.cur.execute("DELETE FROM platform.purge_log WHERE execucao_id = %s", (execucao,))
            self.cur.execute("DELETE FROM platform.tenants WHERE id = %s", (tenant,))
            self.conexao.commit()
        try:
            alembic_ok("downgrade", self._abaixo())
            self.conexao.rollback()
            self.assertFalse(self._pode("DELETE"))
            self.cur.execute(
                "SELECT has_column_privilege('kamba_batch', 'platform.owner_actions', 'tenant_id', 'SELECT')")
            self.assertFalse(self.cur.fetchone()[0])
            # A coluna que o KAM-097 deu a ingestao nao sai com a descida.
            self.cur.execute(
                "SELECT has_column_privilege('kamba_batch', 'platform.catalog_ingestions', 'tenant_id', 'SELECT')")
            self.assertTrue(self.cur.fetchone()[0])
        finally:
            alembic_ok("upgrade", "head")
        self.conexao.rollback()
        self.assertTrue(self._pode("DELETE"))
