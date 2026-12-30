"""A revisao 0042 e o *job* de retencao contra a base (KAM-071).

As listas fechadas do *gate* 8 afirmam que a revisao **declarou** o que devia.
Esta bateria mede que o declarado **morde**, e que o *job* do
`kamba_core.retencao` faz contra o PostgreSQL o que os ensaios unitarios provam
sobre a base falsa.

## O *job* corre como `kamba_batch`, e nada fica na base

O *job* abre uma ligacao por unidade e confirma cada uma. Aqui as unidades
correm **dentro da transaccao do ensaio**: a `LigacaoDeEnsaio` abre um
`SAVEPOINT` e faz `SET ROLE kamba_batch` por unidade, o `commit` larga o
`SAVEPOINT` e o `rollback` volta a ele. Duas coisas saem disso, e as duas sao o
que se quer:

* os privilegios medidos sao os do `kamba_batch` — com o `BYPASSRLS` dele, que
  e o que faz do `tenant_id = %s` de cada instrucao a unica barreira entre dois
  tenants;
* o `tearDown` reverte tudo, incluindo as linhas de `audit_log` do hold e da
  sessao, que de outra forma ficavam na base para sempre (o *trigger*
  *append-only* recusa-as ao dono, e era a armadilha que o KAM-070 pagou).

## Os dois casos que tem de ficar vermelhos

* **Uma purga que apaga dados de outro tenant.** Dois tenants com linhas na
  janela, hold num deles: as dele ficam. E o canario do mesmo ensaio troca a
  instrucao por uma sem o `tenant_id` e exige que a fuga aconteca contra a base
  real — senao o ensaio podia estar verde por outra razao.
* **Um restauro que traz de volta o que a purga e o *erasure ledger* tiraram.**
  A linha purgada volta (com o `purge_log` a dizer que a janela correu), e a
  reaplicacao tira-a outra vez; o titular apagado depois da copia vem na lista.
"""

from __future__ import annotations

import re
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_RAIZ = Path(__file__).resolve().parents[2]
_NUCLEO = str(_RAIZ / "libs" / "py-core" / "src")
for _pasta in (_NUCLEO, str(_RAIZ / "tools")):
    if _pasta not in sys.path:
        sys.path.insert(0, _pasta)

from kamba_core.direitos import SujeitoApagado  # noqa: E402
from kamba_core.retencao import hold, jobs, politica, purge_log  # noqa: E402

from k3s_staging import jornada, purga_das_conversas  # noqa: E402

import particoes  # noqa: E402
from tests import factories  # noqa: E402
import ligacao  # noqa: E402
from tests.base import (  # noqa: E402
    PRIVILEGIO_INSUFICIENTE,
    TABELAS,
    TABELAS_ATE_0041,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
    sqlstate,
)

PURGE_LOG = "platform.purge_log"
VIOLACAO_DE_INTEGRIDADE = "23000"
VALOR_INVALIDO = "22023"


class LigacaoDeEnsaio:
    """Uma unidade do *job* com um papel, dentro da transaccao do ensaio."""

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


class ComRetencao(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("admin")
        self.cursor = self.conexao.cursor()
        # O instante do ensaio e o `now()` da transaccao dele, e nao o relogio de
        # quando o modulo foi importado: as sementes `now() - interval` partem
        # deste mesmo instante, por mais que a suite demore (KAM-300).
        self.cursor.execute("SELECT now()")
        self.agora = self.cursor.fetchone()[0]

    def tenant(self) -> str:
        return factories.tenant(self.cursor)

    def execucao(self, *classes: str, **kw) -> jobs.Execucao:
        kw.setdefault("politica", tuple(c for c in politica.POLITICA if c.nome in classes))
        kw.setdefault("agora", self.agora)
        return jobs.Execucao(abrir_ligacao=lambda: LigacaoDeEnsaio(self.conexao), **kw)

    def consumido(self, tenant: str, dias: int) -> None:
        self.cursor.execute(
            "INSERT INTO platform.events_consumed "
            "(consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq, "
            " processado_at) VALUES ('retencao.ensaio', %s, %s, 'order', 'agg', 1, "
            " now() - make_interval(days => %s))",
            (str(uuid.uuid4()), tenant, dias),
        )

    def consumidos(self, tenant: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_consumed WHERE tenant_id = %s", (tenant,)
        )
        return self.cursor.fetchone()[0]

    def hold_no_tenant(self, tenant: str) -> None:
        hold.aplicar(self.cursor, tenant_id=tenant, contact_id=None, actor_type="staff",
                     actor_id="ensaio", motivo_ref="processo-de-ensaio")

    def linhas_do_log(self, execucao_id: str) -> list[tuple]:
        self.cursor.execute(
            f"SELECT classe, tabela, tenant_id::text, modo, resultado, motivo, linhas "
            f"FROM {PURGE_LOG} WHERE execucao_id = %s ORDER BY registado_at, tabela",
            (execucao_id,),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]


class TestOPurgeLog(ComRetencao):
    """Criterio 5: a linha sem conteudo, e *append-only* por privilegio."""

    def _registo(self, cursor, **kw):
        valores = dict(execucao_id=str(uuid.uuid4()), classe="events_outbox",
                       tabela="platform.events_outbox", tenant_id=None, modo="efectiva",
                       resultado="ok", motivo=None, linhas=1, objectos=0,
                       janela_ate=None, politica_versao="v", iniciado_at=self.agora)
        valores.update(kw)
        cursor.execute(purge_log.SQL_ESCREVER, tuple(valores.values()))

    def test_o_lote_escreve_e_nao_altera_nem_apaga(self) -> None:
        cursor = self.ligar("batch").cursor()
        self._registo(cursor)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"UPDATE {PURGE_LOG} SET linhas = 0")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"DELETE FROM {PURGE_LOG}")

    def test_a_aplicacao_nao_alcanca_a_tabela(self) -> None:
        cursor = self.ligar("app").cursor()
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"SELECT 1 FROM {PURGE_LOG}")

    def test_os_dominios_mordem(self) -> None:
        cursor = self.ligar("batch").cursor()
        for caso in (
            dict(motivo="erro"),                                # ok com motivo
            dict(resultado="recusada", motivo=None, linhas=0),  # recusa sem motivo
            dict(resultado="recusada", motivo="o joao", linhas=0),
            dict(resultado="falhou", motivo="erro", linhas=3),  # falhou que apagou
            dict(modo="talvez"),
            dict(tabela="platform.events_outbox; DROP"),
        ):
            with self.subTest(caso):
                cursor.execute("SAVEPOINT caso")
                try:
                    with self.assertRaises(Exception) as erro:
                        self._registo(cursor, **caso)
                finally:
                    cursor.execute("ROLLBACK TO SAVEPOINT caso")
                self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)

    def test_os_dominios_da_base_sao_os_do_modulo(self) -> None:
        """Duas superficies que dizem o mesmo: o `CHECK` e as tuplas do modulo."""
        for restricao, esperado in (
            ("purge_log_modo_ck", purge_log.MODOS),
            ("purge_log_resultado_ck", purge_log.RESULTADOS),
            ("purge_log_motivo_ck", purge_log.MOTIVOS),
        ):
            with self.subTest(restricao):
                self.cursor.execute(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = %s",
                    (restricao,),
                )
                definicao = self.cursor.fetchone()[0]
                self.assertEqual(tuple(re.findall(r"'([a-z_]+)'::text", definicao)), esperado)


class TestOHold(ComRetencao):
    """Criterio 6: o hold vive no `audit_log`, e o *job* le-o."""

    def test_aplicar_e_levantar_pela_aplicacao_e_o_lote_ve(self) -> None:
        """A aplicacao escreve (tem `EXECUTE` no `audit_append`) e o lote le."""
        tenant = self.tenant()
        contacto = factories.contacto(self.cursor, tenant)
        self.cursor.execute("SET ROLE kamba_app")
        factories.contexto(self.cursor, tenant)
        hold.aplicar(self.cursor, tenant_id=tenant, contact_id=contacto, actor_type="staff",
                     actor_id="dpo", motivo_ref="proc-1")
        hold.aplicar(self.cursor, tenant_id=tenant, contact_id=None, actor_type="staff",
                     actor_id="dpo", motivo_ref="proc-2")
        hold.levantar(self.cursor, tenant_id=tenant, contact_id=None, actor_type="staff",
                      actor_id="dpo", motivo_ref="proc-2")
        self.cursor.execute("SET ROLE kamba_batch")
        holds = hold.ler(self.cursor)
        self.cursor.execute("RESET ROLE")
        self.assertNotIn(tenant, holds.tenants)
        self.assertEqual(holds.contactos_de(tenant), frozenset({contacto}))

    def test_o_motivo_nao_fica_em_claro(self) -> None:
        tenant = self.tenant()
        self.hold_no_tenant(tenant)
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s "
            "AND action = 'retention.hold_aplicado' AND payload_hash = sha256('processo-de-ensaio')",
            (tenant,),
        )
        self.assertEqual(self.cursor.fetchone()[0], 1)


class TestAPurgaNaoSaiDoTenant(ComRetencao):
    """O primeiro caso que tem de ficar vermelho."""

    def _dois_tenants_com_hold_em_b(self):
        a, b = self.tenant(), self.tenant()
        for t in (a, b):
            self.consumido(t, 100)
            self.consumido(t, 10)
        self.hold_no_tenant(b)
        return a, b

    def test_a_purga_de_a_nao_toca_em_b(self) -> None:
        a, b = self._dois_tenants_com_hold_em_b()
        relatorio = jobs.executar(self.execucao("events_consumed"))
        self.assertEqual((self.consumidos(a), self.consumidos(b)), (1, 2))
        linhas = self.linhas_do_log(relatorio.execucao_id)
        self.assertIn(("events_consumed", "platform.events_consumed", a, "efectiva", "ok", None, 1), linhas)
        self.assertIn(("events_consumed", "platform.events_consumed", b, "efectiva", "retida", "hold_tenant", 0), linhas)
        self.assertFalse(relatorio.sev2)

    def test_canario_sem_o_tenant_a_fuga_acontece_na_base(self) -> None:
        a, b = self._dois_tenants_com_hold_em_b()
        # O predicado fica a ler o tenant e deixa de o exigir: a unidade de A
        # apaga tambem a linha de B, que a unidade de B (retida) nunca tocou.
        sem_tenant = jobs.Caminho(
            "platform.events_consumed",
            jobs.CAMINHO_CONSUMIDOS.sql_tenants,
            jobs.CAMINHO_CONSUMIDOS.sql_contar,
            "DELETE FROM platform.events_consumed "
            "WHERE (tenant_id = %s::uuid OR true) AND processado_at < %s",
        )
        with mock.patch.dict(jobs.CAMINHOS, {"events_consumed": (sem_tenant,)}):
            jobs.executar(self.execucao("events_consumed"))
        self.assertEqual(self.consumidos(b), 1, "o canario nao mordeu: o ensaio de cima nao mede nada")

    def test_o_dry_run_conta_e_nao_apaga(self) -> None:
        a = self.tenant()
        self.consumido(a, 100)
        relatorio = jobs.executar(self.execucao("events_consumed", dry_run=True))
        self.assertEqual(self.consumidos(a), 1)
        self.assertIn(("events_consumed", "platform.events_consumed", a, "dry_run", "ok", None, 1),
                      self.linhas_do_log(relatorio.execucao_id))

    def test_a_sessao_de_lote_fica_no_audit_log(self) -> None:
        """Criterio 8: o *job* usa o `kamba_batch` com sessao registada."""
        relatorio = jobs.executar(self.execucao("events_consumed"))
        self.cursor.execute(
            "SELECT actor_type, actor_id FROM platform.audit_log "
            "WHERE action = 'batch.run' AND entity = 'retencao' AND entity_id = %s",
            (relatorio.execucao_id,),
        )
        self.assertEqual([tuple(l) for l in self.cursor.fetchall()], [("system", jobs.ACTOR_DO_LOTE)])


class TestORestauro(ComRetencao):
    """O segundo caso que tem de ficar vermelho, como um restauro o produz.

    A base do ensaio faz de **copia de T**: tem a linha que a purga ja tinha
    tirado (voltou com o restauro) e **nao** tem o apagamento nem o hold que
    aconteceram depois de T — porque nenhuma copia de T os pode ter. Os dois vem
    de fora, como na operacao: a exportacao do *ledger* e o registo dos holds.
    """

    def test_o_que_volta_com_o_restauro_sai_outra_vez(self) -> None:
        a = self.tenant()
        self.consumido(a, 100)
        jobs.executar(self.execucao("events_consumed"))
        self.assertEqual(self.consumidos(a), 0)
        # A copia: a linha volta, e o `purge_log` diz que a janela ja correu.
        self.consumido(a, 100)
        contacto = str(uuid.uuid4())
        ledger_de_fora = (SujeitoApagado(contact_id=contacto, erased_at=self.agora - timedelta(days=2)),)
        relatorio, sujeitos = jobs.reaplicar_apos_restauro(
            self.execucao("events_consumed"), self.agora - timedelta(days=5),
            ledger_externo=ledger_de_fora, holds_externos=hold.Holds(),
        )
        self.assertEqual(self.consumidos(a), 0)
        self.assertEqual(relatorio.linhas("events_consumed"), 1)
        # A copia nao tem o apagamento; e a fonte de fora que o traz.
        self.assertEqual([s.contact_id for s in sujeitos], [contacto])

    def test_um_hold_que_a_copia_nao_tem_continua_a_reter(self) -> None:
        a, b = self.tenant(), self.tenant()
        for t in (a, b):
            self.consumido(t, 100)
        jobs.reaplicar_apos_restauro(
            self.execucao("events_consumed"), self.agora - timedelta(days=5),
            ledger_externo=(), holds_externos=hold.Holds(tenants=frozenset({b})),
        )
        self.assertEqual((self.consumidos(a), self.consumidos(b)), (0, 1))


def semear_conversa(c, tenant: str, contacto: str, conversa: str, idade: str) -> None:
    """Uma linha com `idade` em cada tabela por tenant da classe `conversas` (KAM-564).

    A passagem so sai com outra mais nova na mesma conversa, e essa semeia-a o ensaio.
    """
    h = uuid.uuid4().hex * 2
    c.execute(
        "INSERT INTO platform.agent_messages (tenant_id, contact_id, conversation_id, canal, texto, criado_at) "
        "VALUES (%s, %s, %s, 'whatsapp', 'ola', now() - %s::interval)", (tenant, contacto, conversa, idade))
    c.execute(
        "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, "
        " criado_at) VALUES (%s, %s, %s, %s, 'whatsapp', 'bom dia', now() - %s::interval)",
        (tenant, h, contacto, conversa, idade))
    c.execute(
        "INSERT INTO platform.draft_decisions (draft_id, tenant_id, thread_id, turn_seq, turn_id, criado_at) "
        "VALUES (%s, %s, %s, 1, 't', now() - %s::interval)", (h, tenant, f"{tenant}:{contacto}", idade))
    c.execute(
        "INSERT INTO platform.tool_idempotency (key, tenant_id, tool, args_hash, created_at) "
        "VALUES (%s, %s, 'create_order', sha256('a'), now() - %s::interval)", (h, tenant, idade))
    auditoria_de_tool(c, tenant, contacto, idade)
    c.execute(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo, opened_at) "
        "VALUES (%s, %s, %s, 'resumed', 'pedido', now() - %s::interval)", (h, tenant, conversa, idade))


def auditoria_de_tool(c, tenant: str, contacto: str | None, idade: str) -> int:
    c.execute(
        "INSERT INTO platform.tool_audit (tenant_id, contact_id, tool, klass, args_hash, status, ts) "
        "VALUES (%s, %s, 'search_catalog', 'read', sha256('a'), 'ok', now() - %s::interval) RETURNING id",
        (tenant, contacto, idade))
    return c.fetchone()[0]


def passagem(c, tenant: str, conversa: str, idade: str, status: str = "resumed", mensagem=None) -> str:
    ident = uuid.uuid4().hex
    c.execute(
        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo, opened_at, "
        " mensagem) VALUES (%s, %s, %s, %s, 'pedido', now() - %s::interval, %s)",
        (ident, tenant, conversa, status, idade, mensagem))
    return ident


class TestCadaCaminhoFicaNoSeuTenant(ComRetencao):
    """O primeiro caso vermelho, em **cada** caminho por tenant e nao so num.

    Dois tenants com uma linha na janela em cada tabela que o *job* purga, e um
    hold em B. Tudo o que e de A sai; nada do que e de B sai. As mutacoes
    `OR true` do `db/mutacoes.py` trocam o predicado de cada caminho e exigem
    que este ensaio as apanhe.
    """

    def _semear(self, tenant: str) -> None:
        c = self.cursor
        c.execute(
            "INSERT INTO platform.events_outbox (event_id, tipo, versao, tenant_id, "
            " agregado_tipo, agregado_id, agregado_seq, particao, envelope, criado_at, "
            " publicado_at) VALUES (gen_random_uuid(), 'order.created', 1, %s, 'order', "
            " 'agg-ret', 1, 0, '{}'::jsonb, now() - interval '30 days', "
            " now() - interval '29 days')", (tenant,))
        c.execute(
            "INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, "
            " envelope, erro, tentativas, estado, criado_at, resolvido_at, resolvido_por) "
            "VALUES ('retencao.ensaio', gen_random_uuid(), 'order.created', 1, %s, "
            " '{}'::jsonb, 'x', 3, 'descartada', now() - interval '50 days', "
            " now() - interval '40 days', 'ops') RETURNING id", (tenant,))
        dlq = c.fetchone()[0]
        c.execute("INSERT INTO platform.evt_dlq_aprovacoes (dlq_id, aprovador) VALUES (%s, 'ops')",
                  (dlq,))
        canal = factories.canal(c, tenant)
        contacto = factories.contacto(c, tenant)
        conversa = str(uuid.uuid4())
        c.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id, "
            " last_inbound_at, window_expires_at, last_human_activity_at) VALUES "
            "(%s, %s, %s, %s, now() - interval '201 days', now() - interval '200 days', "
            " now() - interval '201 days')",
            (conversa, tenant, contacto, canal))
        c.execute(
            "INSERT INTO platform.outbound_messages (id, tenant_id, channel_id, contact_id, "
            " conversation_id, idempotency_key, kind, state, created_at) VALUES "
            "(%s, %s, %s, %s, %s, %s, 'service', 'queued', now() - interval '200 days')",
            (str(uuid.uuid4()), tenant, canal, contacto, conversa, f"ret-{uuid.uuid4()}"))
        c.execute(
            "INSERT INTO platform.media_assets (tenant_id, contact_id, conversation_id, wamid, "
            " media_id, classe, estado, retain_until) VALUES (%s, %s, %s, %s, %s, "
            " 'media_audio', 'pendente', now() - interval '1 hour')",
            (tenant, contacto, conversa, f"wamid.{uuid.uuid4().hex[:12]}",
             f"media-{uuid.uuid4().hex[:12]}"))
        # KAM-564: o resto da classe `conversas`.
        semear_conversa(c, tenant, contacto, conversa, "200 days")

    TABELAS = (
        "platform.agent_messages", "platform.agent_replies", "platform.handoffs",
        "platform.draft_decisions", "platform.tool_idempotency", "platform.tool_audit",
        "platform.events_outbox", "platform.events_dlq", "platform.evt_dlq_aprovacoes",
        "platform.outbound_messages", "platform.media_assets",
    )

    def _contar(self, tabela: str, tenant: str) -> int:
        if tabela == "platform.evt_dlq_aprovacoes":
            self.cursor.execute(
                "SELECT count(*) FROM platform.evt_dlq_aprovacoes a "
                "JOIN platform.events_dlq d ON d.id = a.dlq_id WHERE d.tenant_id = %s",
                (tenant,))
        else:
            self.cursor.execute(f"SELECT count(*) FROM {tabela} WHERE tenant_id = %s", (tenant,))
        return self.cursor.fetchone()[0]

    def test_tudo_o_que_e_de_a_sai_e_nada_do_que_e_de_b(self) -> None:
        a, b = self.tenant(), self.tenant()
        for t in (a, b):
            self._semear(t)
        self.hold_no_tenant(b)
        # A passagem mais recente da conversa fica sempre: a de A sai porque ha outra depois.
        # A de B tambem tem uma depois, senao ficava pela regra e nao pelo tenant.
        novas = []
        for t in (a, b):
            self.cursor.execute("SELECT id FROM platform.conversations WHERE tenant_id = %s", (t,))
            novas.append(passagem(self.cursor, t, str(self.cursor.fetchone()[0]), "1 day"))

        class Armazenamento:
            def delete(self, ctx, ref) -> None:
                pass

        relatorio = jobs.executar(self.execucao(
            "events_outbox", "events_dlq", "conversas", "audio", storage=Armazenamento()))
        self.assertEqual(relatorio.falhas, [])
        self.cursor.execute("DELETE FROM platform.handoffs WHERE handoff_id = ANY(%s)", (novas,))
        self.assertEqual(self.cursor.rowcount, 2, "a passagem mais recente saiu")
        for tabela in self.TABELAS:
            with self.subTest(tabela):
                self.assertEqual(self._contar(tabela, b), 1, "a purga tocou no tenant retido")
                self.assertEqual(self._contar(tabela, a), 0, "a purga nao apagou o que devia")


class TestAMedicaoDeStaging(ComRetencao):
    """KAM-564: a `purga-das-conversas` de `tools/k3s_staging`, com o SQL dela e a tarefa verdadeira, na base deste ensaio."""

    class Parou(Exception):
        pass

    def setUp(self) -> None:
        super().setUp()
        self.loja = self.tenant()
        self.emitidos: dict[str, bool] = {}
        self.espaco = {"TENANT": self.loja, "TRACO": uuid.uuid4().hex[:12], "Falhou": self.Parou, "sql": self._sql,
                       # Numa transaccao o `registado_at` e o `now()` dela: o relogio do guiao tem de ser o mesmo.
                       "um": lambda t: self._sql("SELECT now();" if "q:relogio" in t else t)[0][0], "SO_CONTAR": "conta",
                       "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + purga_das_conversas.MEDICAO, self.espaco)  # noqa: S102 - o texto e do modulo
        self.espaco["correr_a_tarefa"] = self._tarefa

    def _sql(self, texto: str) -> list[list[str]]:
        """O `psql` do guiao, dentro da transaccao do ensaio."""
        for ordem in texto.split(";"):
            if ordem.split("*/")[-1].strip() not in ("", "BEGIN", "COMMIT"):
                self.cursor.execute(ordem)
        return [["" if v is None else str(v) for v in l] for l in self.cursor.fetchall()] if self.cursor.description else []

    def _tarefa(self, _sufixo: str, codigo: str | None = None) -> str:
        relatorio = jobs.executar(self.execucao("conversas", dry_run=codigo is not None))
        return "falhou" if relatorio.sev2 else "ok"

    def cliente(self) -> SimpleNamespace:
        """O que um cliente ficticio deixa na base depois de conversar, tudo de agora."""
        canal, contacto = factories.canal(self.cursor, self.loja), factories.contacto(self.cursor, self.loja)
        conversa, wamid = str(uuid.uuid4()), f"wamid.{uuid.uuid4().hex}"
        for ordem, valores in (
            ("conversations (id, tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) "
             "VALUES (%s, %s, %s, %s, now(), now() + interval '1 day')", (conversa, self.loja, contacto, canal)),
            ("agent_messages (tenant_id, contact_id, conversation_id, canal, texto) VALUES (%s, %s, %s, 'whatsapp', 'ola')",
             (self.loja, contacto, conversa)),
            ("agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto) VALUES (%s, %s, %s, %s, 'whatsapp', 'ola')",
             (self.loja, uuid.uuid4().hex * 2, contacto, conversa)),
            ("outbound_messages (tenant_id, channel_id, contact_id, conversation_id, idempotency_key, kind) "
             "VALUES (%s, %s, %s, %s, %s, 'service')", (self.loja, canal, contacto, conversa, uuid.uuid4().hex)),
            ("inbound_events (kind, event_key, waba_id) VALUES ('message', %s, '1')", (wamid,)),
        ):
            self.cursor.execute("INSERT INTO platform." + ordem, valores)
        return SimpleNamespace(contacto=contacto, wamids=[wamid])

    def test_sai_o_que_venceu_em_todas_as_tabelas_e_fica_o_resto(self) -> None:
        self.espaco["medir_a_base"](self.cliente(), self.cliente())
        self.assertEqual((len(self.emitidos), all(self.emitidos.values())), (6, True), self.emitidos)
        # Uma tabela nova na classe tem de entrar na medicao. As passagens ficam de fora, e o modulo diz porque.
        medidas = {f"platform.{t}" for t in self.espaco["DE_QUEM"]}
        self.assertEqual({c.tabela for c in jobs.CAMINHOS["conversas"]} - medidas, {"platform.handoffs"})

    def test_a_linha_que_uma_medicao_parada_a_meio_deixou_nao_para_a_seguinte(self) -> None:
        """2026-12-30: a primeira medicao parou antes de apagar, e a linha dela so a tarefa a pode tirar."""
        self.cursor.execute(
            "INSERT INTO platform.tool_audit (tenant_id, turn_id, tool, klass, args_hash, status, ts) VALUES "
            "(%s, 'medicao-564-antiga-x', 'medicao', 'read', sha256('a'), 'ok', now() - interval '92 days')", (self.loja,))
        self.espaco["medir_a_base"](self.cliente(), self.cliente())
        self.assertEqual(self._sql(f"SELECT count(*) FROM platform.tool_audit WHERE tenant_id = '{self.loja}'"), [["1"]])

    def test_uma_linha_vencida_de_outra_loja_para_a_medicao_antes_de_apagar(self) -> None:
        outra = self.tenant()
        auditoria_de_tool(self.cursor, outra, None, "100 days")
        with self.assertRaisesRegex(self.Parou, "nada se apagou"):
            self.espaco["medir_a_base"](self.cliente(), self.cliente())
        self.assertEqual(self._sql(f"SELECT count(*) FROM platform.tool_audit WHERE tenant_id = '{outra}'"), [["1"]])
        self.assertEqual(self._sql(f"SELECT count(*) FROM {PURGE_LOG} WHERE modo = 'efectiva' AND registado_at >= now()"), [["0"]])


class TestAsConversas(ComRetencao):
    """KAM-564: o texto conta-se por mensagem, a passagem mais recente fica, e o hold morde."""

    TEXTO = ("platform.agent_messages", "platform.agent_replies", "platform.draft_decisions",
             "platform.tool_idempotency", "platform.tool_audit")

    def conversa(self, tenant: str) -> tuple[str, str]:
        """Um contacto que escreveu hoje: a conversa dele nunca fecha."""
        canal = factories.canal(self.cursor, tenant)
        contacto = factories.contacto(self.cursor, tenant)
        ident = str(uuid.uuid4())
        self.cursor.execute(
            "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id, last_inbound_at, "
            " window_expires_at) VALUES (%s, %s, %s, %s, now(), now() + interval '1 day')",
            (ident, tenant, contacto, canal))
        return contacto, ident

    def contar(self, tabela: str, tenant: str) -> int:
        self.cursor.execute(f"SELECT count(*) FROM {tabela} WHERE tenant_id = %s", (tenant,))
        return self.cursor.fetchone()[0]

    def test_o_texto_antigo_sai_da_conversa_que_continua_e_a_fronteira_fica(self) -> None:
        tenant = self.tenant()
        contacto, conversa = self.conversa(tenant)
        semear_conversa(self.cursor, tenant, contacto, conversa, "91 days 1 second")
        semear_conversa(self.cursor, tenant, contacto, conversa, "91 days")
        relatorio = jobs.executar(self.execucao("conversas"))
        self.assertEqual(relatorio.falhas, [])
        for tabela in (*self.TEXTO, "platform.handoffs"):
            with self.subTest(tabela):
                self.assertEqual(self.contar(tabela, tenant), 1)
        jobs.executar(self.execucao("conversas", agora=self.agora + timedelta(seconds=1)))
        for tabela in self.TEXTO:
            with self.subTest(tabela):
                self.assertEqual(self.contar(tabela, tenant), 0)
        self.assertEqual(self.contar("platform.handoffs", tenant), 1, "a passagem mais recente fica")

    def test_ficam_a_passagem_a_espera_a_mais_recente_e_a_que_acabou_ha_pouco(self) -> None:
        tenant = self.tenant()
        _, conversa = self.conversa(tenant)
        a_espera = passagem(self.cursor, tenant, conversa, "300 days", "waiting")
        longa = passagem(self.cursor, tenant, conversa, "250 days")
        self.cursor.execute(
            "UPDATE platform.handoffs SET resumed_at = now() - interval '5 days' WHERE handoff_id = %s", (longa,))
        passagem(self.cursor, tenant, conversa, "200 days")
        recente = passagem(self.cursor, tenant, conversa, "150 days", "degraded", "Vou chamar um colega.")
        jobs.executar(self.execucao("conversas"))
        self.cursor.execute(
            "SELECT handoff_id, mensagem FROM platform.handoffs WHERE tenant_id = %s", (tenant,))
        self.assertEqual({tuple(l) for l in self.cursor.fetchall()},
                         {(a_espera, None), (longa, None), (recente, None)})

    def test_o_hold_de_um_cliente_guarda_o_que_ele_escreveu_com_a_ficha_antiga(self) -> None:
        """Duas fichas juntas: o texto fica com o `contact_id` da absorvida, e o hold leva o da que ficou."""
        tenant = self.tenant()
        fica, conversa = self.conversa(tenant)
        absorvida = factories.contacto(self.cursor, tenant)
        factories.fundir_contacto(self.cursor, tenant, absorvida, fica)
        semear_conversa(self.cursor, tenant, absorvida, conversa, "200 days")
        passagem(self.cursor, tenant, conversa, "100 days", "degraded", "Vou chamar um colega.")
        hold.aplicar(self.cursor, tenant_id=tenant, contact_id=fica, actor_type="staff",
                     actor_id="ensaio", motivo_ref="processo-de-ensaio")
        relatorio = jobs.executar(self.execucao("conversas"))
        linhas = self.linhas_do_log(relatorio.execucao_id)
        for tabela in (*self.TEXTO, "platform.handoffs"):
            with self.subTest(tabela):
                self.assertEqual(self.contar(tabela, tenant), 2 if tabela.endswith("handoffs") else 1)
                self.assertIn(("conversas", tabela, tenant, "efectiva", "retida", "hold_contacto", 0), linhas)
        self.cursor.execute("SELECT count(mensagem) FROM platform.handoffs WHERE tenant_id = %s", (tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 1, "o texto da passagem tambem fica")

    def _entrada(self, idade: str) -> str:
        chave = f"wamid.{uuid.uuid4().hex}"
        self.cursor.execute(
            "INSERT INTO platform.inbound_events (kind, event_key, waba_id, recebido_at) "
            "VALUES ('message', %s, 'waba-ensaio', now() - %s::interval)", (chave, idade))
        return chave

    def _ficaram(self, *chaves: str) -> set[str]:
        self.cursor.execute(
            "SELECT event_key FROM platform.inbound_events WHERE event_key = ANY(%s)", (list(chaves),))
        return {l[0] for l in self.cursor.fetchall()}

    def test_as_entradas_saem_pelo_prazo_e_qualquer_hold_as_retem(self) -> None:
        velha, na_fronteira = self._entrada("91 days 1 second"), self._entrada("91 days")
        tenant = self.tenant()
        self.hold_no_tenant(tenant)
        jobs.executar(self.execucao("conversas"))
        self.assertEqual(self._ficaram(velha, na_fronteira), {velha, na_fronteira})
        hold.levantar(self.cursor, tenant_id=tenant, contact_id=None, actor_type="staff",
                      actor_id="ensaio", motivo_ref="processo-de-ensaio")
        jobs.executar(self.execucao("conversas"))
        self.assertEqual(self._ficaram(velha, na_fronteira), {na_fronteira})

    def test_o_dry_run_conta_e_nada_sai(self) -> None:
        tenant = self.tenant()
        contacto, conversa = self.conversa(tenant)
        semear_conversa(self.cursor, tenant, contacto, conversa, "200 days")
        passagem(self.cursor, tenant, conversa, "150 days", "degraded", "Vou chamar um colega.")
        relatorio = jobs.executar(self.execucao("conversas", dry_run=True))
        self.assertEqual(relatorio.falhas, [])
        for tabela in self.TEXTO:
            with self.subTest(tabela):
                self.assertEqual(self.contar(tabela, tenant), 1)
                self.assertIn(("conversas", tabela, tenant, "dry_run", "ok", None, 1),
                              self.linhas_do_log(relatorio.execucao_id))
        self.assertEqual(self.contar("platform.handoffs", tenant), 2)

    def test_o_lote_apaga_as_respostas_e_nao_as_le(self) -> None:
        cursor = self.ligar("batch").cursor()
        for tabela in ("platform.agent_messages", "platform.agent_replies"):
            self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"SELECT texto FROM {tabela}")

    def test_a_base_so_deixa_o_lote_apagar_a_auditoria_vencida(self) -> None:
        """O prazo esta tambem no gatilho: nem um predicado errado do lote leva a auditoria recente."""
        tenant = self.tenant()
        contacto = factories.contacto(self.cursor, tenant)
        vencida = auditoria_de_tool(self.cursor, tenant, contacto, "90 days 1 second")
        na_fronteira = auditoria_de_tool(self.cursor, tenant, None, "90 days")
        apagar = "DELETE FROM platform.tool_audit WHERE id = %s"
        self.assertErroSql(VIOLACAO_DE_INTEGRIDADE, self.cursor, apagar, (vencida,))
        self.cursor.execute("SET LOCAL ROLE kamba_batch")
        self.assertErroSql(VIOLACAO_DE_INTEGRIDADE, self.cursor, apagar, (na_fronteira,))
        for sql in ("UPDATE platform.tool_audit SET status = 'ok' WHERE id = %s", "TRUNCATE platform.tool_audit"):
            with self.subTest(sql.split()[0]):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor, sql, (vencida,) if "%s" in sql else ())
        self.cursor.execute(apagar, (vencida,))
        self.assertEqual(self.cursor.rowcount, 1)
        self.cursor.execute("RESET ROLE")

    def test_o_fuso_de_quem_apaga_nao_encurta_o_prazo(self) -> None:
        """Um dia de calendario depende do fuso da sessao, e qualquer papel muda o seu."""
        tenant = self.tenant()
        # Um fuso que muda uma so vez entre ha 90 dias e hoje, a meio, seja qual for o dia em que isto corre.
        self.cursor.execute(
            "SELECT format('%s,J%s,J%s', f, least(365, extract(doy FROM now() - interval '45 days')::int), "
            "              least(365, extract(doy FROM now() + interval '60 days')::int)) "
            "  FROM unnest(ARRAY['AAA-167BBB167', 'AAA167BBB-167']) AS f")
        fusos = [*(l[0] for l in self.cursor.fetchall()), "Europe/Lisbon", "America/New_York", "UTC"]
        recente = auditoria_de_tool(self.cursor, tenant, None, "2159 hours")
        vencida = auditoria_de_tool(self.cursor, tenant, None, "2161 hours")
        apagar = "DELETE FROM platform.tool_audit WHERE id = %s"
        encurtam = 0
        for fuso in fusos:
            with self.subTest(fuso):
                self.cursor.execute("SELECT set_config('timezone', %s, true)", (fuso,))
                self.cursor.execute("SELECT now() - interval '90 days' > now() - interval '2159 hours'")
                encurtam += self.cursor.fetchone()[0]
                self.cursor.execute("SET LOCAL ROLE kamba_batch")
                self.assertErroSql(VIOLACAO_DE_INTEGRIDADE, self.cursor, apagar, (recente,))
                self.cursor.execute("RESET ROLE")
        self.assertGreater(encurtam, 0, "nenhum fuso encurta os 90 dias de calendario: o ensaio nao prova nada")
        self.cursor.execute("SET LOCAL ROLE kamba_batch")
        self.cursor.execute(apagar, (vencida,))
        self.assertEqual(self.cursor.rowcount, 1)
        self.cursor.execute("RESET ROLE")


class TestOsFicheirosDeFichasJuntas(ComRetencao):
    """KAM-570: juntar fichas passa os ficheiros para a que fica, e o hold segue-os."""

    def setUp(self) -> None:
        super().setUp()
        self.loja = self.tenant()
        # Tres fichas em cadeia: a primeira juntou-se a segunda, e essa a terceira.
        self.fichas = [factories.contacto(self.cursor, self.loja) for _ in range(3)]
        factories.fundir_contacto(self.cursor, self.loja, self.fichas[0], self.fichas[1])
        factories.fundir_contacto(self.cursor, self.loja, self.fichas[1], self.fichas[2])
        self.outro = factories.contacto(self.cursor, self.loja)
        self.outra_loja = self.tenant()
        self.alheio = factories.contacto(self.cursor, self.outra_loja)
        self.conversas = {}
        for loja, contacto in ((self.loja, self.fichas[2]), (self.loja, self.outro), (self.outra_loja, self.alheio)):
            self.conversas[contacto] = str(uuid.uuid4())
            self.cursor.execute(
                "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id) VALUES (%s, %s, %s, %s)",
                (self.conversas[contacto], loja, contacto, factories.canal(self.cursor, loja)))

    def _audio(self, tenant: str, contacto: str) -> None:
        self.cursor.execute(
            "INSERT INTO platform.media_assets (tenant_id, contact_id, conversation_id, wamid, media_id, classe, "
            " estado, retain_until, criado_at) VALUES (%s, %s, %s, %s, %s, 'media_audio', 'pendente', "
            " now() - interval '1 hour', now() - interval '80 hours')",
            (tenant, contacto, self.conversas[contacto], f"wamid.{uuid.uuid4().hex}", f"media-{uuid.uuid4().hex}"))

    def _audios(self, contacto: str) -> int:
        self.cursor.execute("SELECT count(*) FROM platform.media_assets WHERE contact_id = %s", (contacto,))
        return self.cursor.fetchone()[0]

    def _hold(self, ficha: str, accao=hold.aplicar) -> None:
        accao(self.cursor, tenant_id=self.loja, contact_id=ficha, actor_type="staff", actor_id="ensaio",
              motivo_ref="processo-de-ensaio")

    def _purgar(self) -> None:
        class Armazenamento:
            def delete(self, ctx, ref) -> None:
                pass

        self.assertEqual(jobs.executar(self.execucao("audio", storage=Armazenamento())).falhas, [])

    def test_o_hold_em_qualquer_das_fichas_guarda_o_audio_e_so_o_dele(self) -> None:
        for n, retida in enumerate(self.fichas):
            with self.subTest(ficha=n):
                self._hold(retida)
                antes = jobs.verificar_audio(lambda: LigacaoDeEnsaio(self.conexao), self.agora)
                for loja, contacto in ((self.loja, self.fichas[2]), (self.loja, self.outro),
                                       (self.outra_loja, self.alheio)):
                    self._audio(loja, contacto)
                self.assertEqual(jobs.verificar_audio(lambda: LigacaoDeEnsaio(self.conexao), self.agora),
                                 (antes[0] + 2, antes[1] + 2), "o retido nao conta como falha")
                self._purgar()
                self.assertEqual((self._audios(self.fichas[2]), self._audios(self.outro), self._audios(self.alheio)),
                                 (1, 0, 0))
                self._hold(retida, hold.levantar)
                self._purgar()
                self.assertEqual(self._audios(self.fichas[2]), 0, "levantado o hold, sai")

    def test_a_pergunta_nao_atravessa_lojas_e_repoe_o_contexto(self) -> None:
        pergunta = "SELECT platform.fichas_do_mesmo_cliente(%s::uuid, %s::uuid[])"
        factories.contexto(self.cursor, self.outra_loja)
        self.cursor.execute(pergunta, (self.loja, [self.fichas[0]]))
        self.assertEqual({str(c) for c in self.cursor.fetchone()[0]}, set(self.fichas))
        self.cursor.execute("SELECT current_setting('app.tenant_id')")
        self.assertEqual(self.cursor.fetchone()[0], self.outra_loja)
        self.cursor.execute(pergunta, (self.outra_loja, [self.fichas[0]]))
        self.assertEqual([str(c) for c in self.cursor.fetchone()[0]], [self.fichas[0]])

    def test_so_o_lote_a_executa_e_continua_sem_ler_a_contacts(self) -> None:
        self.cursor.execute(
            "SELECT rolname::text FROM pg_roles WHERE rolname LIKE 'kamba\\_%%' AND has_function_privilege("
            " rolname, 'platform.fichas_do_mesmo_cliente(uuid, uuid[])', 'EXECUTE') ORDER BY 1")
        self.assertEqual([l[0] for l in self.cursor.fetchall()], ["kamba_batch", "kamba_migrator"])
        self.cursor.execute("SELECT has_any_column_privilege('kamba_batch', 'platform.contacts', 'SELECT')")
        self.assertFalse(self.cursor.fetchone()[0])


class TestAsParticoes(ComRetencao):
    """Criterio 7: `DROP` de particao e criacao de M+1 e M+2.

    O *job* decide como `kamba_batch` e o `db/particoes.py` faz o DDL como
    `kamba_migrator` — os dois papeis, cada um na sua unidade, dentro da
    transaccao do ensaio.
    """

    MES = date(2020, 1, 1)

    def setUp(self) -> None:
        super().setUp()
        self.gestor = particoes.GestorDeParticoes(
            lambda: LigacaoDeEnsaio(self.conexao, "kamba_migrator")
        )

    def _particao_com_linha(self, tenant: str) -> None:
        self.gestor.criar("platform.events_log", self.MES)
        self.cursor.execute(
            "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, "
            " agregado_id, agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
            "VALUES (gen_random_uuid(), 'order.created', 1, %s, 'order', 'agg', 1, "
            " timestamptz '2020-01-15 12:00Z', now(), 'P1', '{}'::jsonb)",
            (tenant,),
        )

    def _existe(self, nome: str) -> bool:
        self.cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (nome,))
        return self.cursor.fetchone()[0]

    def test_larga_o_mes_vencido_e_cria_os_dois_seguintes(self) -> None:
        self._particao_com_linha(self.tenant())
        self.cursor.execute("SELECT count(*) FROM platform.events_log_2020_01")
        self.assertEqual(self.cursor.fetchone()[0], 1, "a linha nao caiu na particao do mes")
        relatorio = jobs.executar(self.execucao("events_log", particoes=self.gestor))
        self.assertFalse(self._existe("platform.events_log_2020_01"))
        seguinte = jobs._primeiro_do_mes(self.agora, 2)
        self.assertTrue(self._existe(f"platform.events_log_{seguinte:%Y_%m}"))
        self.assertIn(("events_log", "platform.events_log_2020_01", None, "efectiva", "ok", None, 1),
                      self.linhas_do_log(relatorio.execucao_id))
        self.assertFalse(relatorio.sev2)

    def test_um_hold_retem_o_mes(self) -> None:
        tenant = self.tenant()
        self._particao_com_linha(tenant)
        self.hold_no_tenant(tenant)
        jobs.executar(self.execucao("events_log", particoes=self.gestor))
        self.assertTrue(self._existe("platform.events_log_2020_01"))

    def test_a_particao_nova_nasce_isolada_e_sem_privilegios(self) -> None:
        """As duas exigencias do `verificar_particoes` do X-05."""
        for tabela, nome in (("platform.events_log", "events_log_2020_01"),
                             ("dat.llm_call_log", "llm_call_log_2020_01")):
            with self.subTest(tabela):
                self.gestor.criar(tabela, self.MES)
                self.gestor.criar(tabela, self.MES)  # idempotente
                self.cursor.execute(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity, c.relacl IS NULL, "
                    "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) "
                    "FROM pg_class c WHERE c.relname = %s", (nome,),
                )
                self.assertEqual(tuple(self.cursor.fetchone()), (True, True, True, 1))

    def test_a_particao_do_custo_herda_a_imutabilidade(self) -> None:
        self.gestor.criar("dat.llm_call_log", self.MES)
        self.cursor.execute(
            "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relname = 'llm_call_log_2020_01'"
        )
        self.assertGreaterEqual(self.cursor.fetchone()[0], 1)

    def test_o_gestor_recusa_o_que_nao_e_dele(self) -> None:
        este_mes = jobs._primeiro_do_mes(self.agora).date()
        casos = (
            lambda: self.gestor.largar("platform.events_log", este_mes),
            lambda: self.gestor.largar("platform.audit_log", self.MES),
            lambda: self.gestor.criar("platform.events_log", date(2020, 1, 2)),
        )
        for n, caso in enumerate(casos):
            with self.subTest(n), self.assertRaises(particoes.ParticaoRecusada):
                caso()

    def test_o_lote_nao_cria_particoes(self) -> None:
        """A posse do pai e do dono: o `kamba_batch` leva `42501`."""
        lote = particoes.GestorDeParticoes(lambda: LigacaoDeEnsaio(self.conexao))
        with self.assertRaises(Exception) as erro:
            lote.criar("platform.events_log", self.MES)
        self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)

    def test_sozinho_cria_os_dois_meses_seguintes_e_nao_larga_nada(self) -> None:
        """KAM-574: o que corre em producao com a purga parada. O fim do ano e a segunda corrida incluidos."""
        self.gestor.criar("platform.events_log", self.MES)
        for _ in range(2):
            self.assertEqual(particoes.criar_as_seguintes(self.gestor, date(2031, 11, 30)), [])
        esperadas = [f"{esquema}.{particoes.nome_da_particao(tabela, date(ano, mes, 1))}"
                     for tabela, (esquema, *_) in particoes.ALVOS.items() for ano, mes in ((2031, 11), (2031, 12), (2032, 1))]
        antiga = "platform." + particoes.nome_da_particao("platform.events_log", self.MES)
        for nome in (*esperadas, antiga):
            self.cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (nome,))
            self.assertTrue(self.cursor.fetchone()[0], nome)

    def test_o_mes_corrente_que_ja_tem_linhas_fica_como_esta_e_nao_e_falha(self) -> None:
        """KAM-582: numa base vazia nasce com os outros; numa que ja escreveu, so o `mover` o cria."""
        tenant = self.tenant()
        antes = self._na_omissao(tenant)
        # Fevereiro tambem tem uma linha la, e esse e o mes que vem: continua a ser uma falha.
        falhas = particoes.criar_as_seguintes(self.gestor, self.MES.replace(day=20))
        self.assertEqual(falhas, ["events_log_2020_02 (23514)", "llm_call_log_2020_02 (23514)"])
        self.assertEqual(self._conteudo(tenant), antes)
        for tabela, (esquema, *_) in particoes.ALVOS.items():
            for mes, existe in ((self.MES, False), (date(2020, 3, 1), True)):
                self.assertEqual(self._existe(f"{esquema}.{particoes.nome_da_particao(tabela, mes)}"), existe, (tabela, mes))

    def test_uma_que_falha_diz_se_e_nao_impede_as_outras(self) -> None:
        criadas = []

        def criar(tabela, mes):
            if mes.month == 12:
                raise RuntimeError("um texto da base que nao se repete")
            criadas.append((tabela, mes))

        falhas = particoes.criar_as_seguintes(SimpleNamespace(criar=criar), date(2031, 11, 30))
        self.assertEqual((len(falhas), len(criadas)), (len(particoes.ALVOS), 2 * len(particoes.ALVOS)))
        self.assertNotIn("nao se repete", " ".join(falhas))

    def _na_omissao(self, tenant: str) -> dict[str, list]:
        """Tres linhas em cada tabela: duas de Janeiro, nas pontas do mes, e uma de Fevereiro. Devolve o conteudo."""
        for quando in ("2020-01-01 00:00Z", "2020-01-31 23:59:59.999999Z", "2020-02-01 00:00Z"):
            self.cursor.execute(
                "INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, "
                " agregado_id, agregado_seq, ocorrido_em, registado_em, classe_pii, envelope) "
                "VALUES (gen_random_uuid(), 'order.created', 1, %s, 'order', 'agg', 1, "
                " %s::timestamptz, now(), 'P1', '{\"a\": 1}'::jsonb)", (tenant, quando))
            self.cursor.execute(
                "INSERT INTO dat.llm_call_log (ts, tenant_id, trace_id, papel, modelo, fornecedor, resultado) "
                "VALUES (%s::timestamptz, %s, 't', 'chat', 'm', 'f', 'ok')", (quando, tenant))
        return self._conteudo(tenant)

    def _conteudo(self, tenant: str) -> dict[str, list]:
        """As linhas inteiras de um tenant, lidas pelo pai."""
        lido = {}
        for tabela in particoes.ALVOS:
            self.cursor.execute(f"SELECT t::text FROM {tabela} t WHERE tenant_id = %s ORDER BY 1", (tenant,))
            lido[tabela] = [linha[0] for linha in self.cursor.fetchall()]
        return lido

    def _estado_da_omissao(self, tabela: str) -> tuple:
        """O que o `mover` tira e tem de repor: a RLS, a politica, o gatilho, a geracao do id e o lugar de `DEFAULT`."""
        self.cursor.execute(
            "SELECT c.relrowsecurity, c.relforcerowsecurity, c.relacl IS NULL, pg_get_expr(c.relpartbound, c.oid), "
            " (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid), "
            " (SELECT array_agg(t.tgname || t.tgenabled::text ORDER BY 1) FROM pg_trigger t WHERE t.tgrelid = c.oid), "
            " (SELECT string_agg(a.attidentity::text, '' ORDER BY a.attnum) FROM pg_attribute a "
            "   WHERE a.attrelid = c.oid AND a.attnum > 0), "
            " (SELECT count(*) FROM pg_index i JOIN pg_inherits h ON h.inhrelid = i.indexrelid WHERE i.indrelid = c.oid) "
            "FROM pg_class c WHERE c.oid = (SELECT partdefid FROM pg_partitioned_table WHERE partrelid = %s::regclass)",
            (tabela,))
        return tuple(self.cursor.fetchone())

    def test_um_mes_com_linhas_na_omissao_recusa_criar_se(self) -> None:
        """KAM-582: o `23514` que o ticket dava por INDICIO, medido."""
        self._na_omissao(self.tenant())
        for tabela in particoes.ALVOS:
            with self.subTest(tabela), self.assertRaises(Exception) as erro:
                self.gestor.criar(tabela, self.MES)
            self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)

    def test_mover_cria_o_mes_e_nao_perde_nenhuma_linha(self) -> None:
        """KAM-582, criterio 5. As linhas comparam-se inteiras, com o `id` do registo do custo."""
        antes = self._na_omissao(self.tenant())
        for tabela, (esquema, pai, _) in particoes.ALVOS.items():
            with self.subTest(tabela):
                estado = self._estado_da_omissao(tabela)
                self.assertEqual(self.gestor.mover(tabela, self.MES), 2)
                self.assertEqual(self._estado_da_omissao(tabela), estado)
                for nome, quantas in (("2020_01", 2), ("default", 1)):
                    self.cursor.execute(f"SELECT count(*) FROM {esquema}.{pai}_{nome} WHERE {'ts' if esquema == 'dat' else 'ocorrido_em'} < '2021-01-01'")
                    self.assertEqual(self.cursor.fetchone()[0], quantas, nome)
                self.cursor.execute(
                    "SELECT relrowsecurity, relforcerowsecurity, relacl IS NULL, "
                    "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) FROM pg_class c WHERE c.oid = %s::regclass",
                    (f"{esquema}.{pai}_2020_01",))
                self.assertEqual(tuple(self.cursor.fetchone()), (True, True, True, 1))
                with self.assertRaises(particoes.MesJaExiste):
                    self.gestor.mover(tabela, self.MES)
        tenant = antes["platform.events_log"][0].split(",")[3]
        self.assertEqual(self._conteudo(tenant), antes)

    def test_mover_que_falha_a_meio_nao_muda_nada(self) -> None:
        tenant = self.tenant()
        antes = self._na_omissao(tenant)
        estados = {tabela: self._estado_da_omissao(tabela) for tabela in particoes.ALVOS}
        with mock.patch.object(particoes, "_isolar", side_effect=RuntimeError("a base caiu")):
            self.assertFalse(particoes.mover_o_mes(self.gestor, self.MES))
        self.assertEqual(self._conteudo(tenant), antes)
        for tabela, estado in estados.items():
            self.assertEqual(self._estado_da_omissao(tabela), estado)
            self.assertFalse(self._existe("{}.{}_2020_01".format(*particoes.ALVOS[tabela][:2])))

    def test_mover_repetido_completa_o_que_faltava(self) -> None:
        self._na_omissao(self.tenant())
        self.gestor.mover("platform.events_log", self.MES)
        self.assertTrue(particoes.mover_o_mes(self.gestor, self.MES))
        self.assertTrue(self._existe("dat.llm_call_log_2020_01"))

    def test_o_mes_escreve_se_aaaa_mm(self) -> None:
        for texto in ("2027-13", "2027-1", "2027", "2027-01-01", "x"):
            with self.subTest(texto), mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                particoes.main(["mover", texto])

    def test_o_prazo_do_gestor_e_o_da_politica(self) -> None:
        """Importado e nao repetido: a mesma referencia."""
        self.assertIs(particoes.politica, politica)


class TestAPoliticaInteiraCorreNaBase(ComRetencao):
    """Cada instrucao do *job* corre contra o esquema real com o `kamba_batch`.

    Os ensaios unitarios leem o texto; este prova que o texto e SQL valido, que
    as colunas existem e que o lote tem o privilegio — em dry-run e em efectiva,
    com o prazo fiscal definido para que as contagens fiscais corram tambem.
    """

    def test_dry_run_e_efectiva_sem_falhas(self) -> None:
        class Armazenamento:
            def delete(self, ctx, ref) -> None:
                pass

        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                relatorio = jobs.executar(self.execucao(
                    *(c.nome for c in politica.POLITICA), dry_run=dry_run,
                    anos_fiscais=5, storage=Armazenamento(),
                    delegados={"lg_checkpoints": lambda ligacao, agora: 0},
                    particoes=particoes.GestorDeParticoes(
                        lambda: LigacaoDeEnsaio(self.conexao, "kamba_migrator")),
                ))
                self.assertEqual(relatorio.falhas, [])

    def test_a_verificacao_do_audio_corre(self) -> None:
        alvo, maximo = jobs.verificar_audio(lambda: LigacaoDeEnsaio(self.conexao), self.agora)
        self.assertIsInstance(alvo + maximo, int)

    def test_o_fiscal_sem_prazo_apaga_zero(self) -> None:
        """Criterio 4, contra a base: nenhuma instrucao de escrita nas fiscais."""
        relatorio = jobs.executar(self.execucao("fiscal_encomendas", "fiscal_pagamentos"))
        self.assertEqual(relatorio.linhas(), 0)
        self.assertEqual({r.motivo for r in relatorio.registos}, {"fiscal_sem_prazo"})

    def test_o_catalogo_esta_todo_mapeado(self) -> None:
        """Criterio 2: toda a tabela dos esquemas da aplicacao tem classe ou razao.

        Le o catalogo e nao uma lista: uma tabela nova que ninguem declarou
        aparece aqui. As particoes mensais que o *job* cria sao do pai.
        """
        self.cursor.execute(
            "SELECT n.nspname || '.' || c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind IN ('r', 'p') "
            "AND (NOT c.relispartition OR right(c.relname, 8) = '_default') "
            "AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'public', 'pg_toast')"
        )
        catalogo = {linha[0] for linha in self.cursor.fetchall()}
        declaradas = set(politica.tabelas_mapeadas()) | set(politica.SEM_DADOS_PESSOAIS)
        self.assertEqual(sorted(catalogo - declaradas), [], "tabelas sem classe de retencao")
        self.assertEqual(sorted(declaradas - catalogo), [], "classes que apontam para o vazio")


class TestDowngradeDa0042(ComBase):
    """O `downgrade` desce um degrau e recusa-se quando perderia a prova.

    Repoe o `head` no `tearDown`, pela razao do `TestDowngradeDa0038`: a ordem
    dos modulos do `unittest` nao e uma garantia. Desce por `-1` e nao por
    numero: o degrau de baixo e o da fila, e a fila decide-o na integracao.
    """

    def tearDown(self) -> None:
        super().tearDown()
        if not em_head():
            alembic_ok("upgrade", "head")

    def _presentes(self) -> set[str]:
        return {nome for (nome,) in self.consultar(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'platform'")}

    def test_desce_sobe_e_o_dominio_volta_as_nove(self) -> None:
        exigir_base_descartavel()
        # Para a `0041` e nao `-1`: desde a `0043` (KAM-087) a `0042` ja nao e
        # o topo, e um degrau so parava nela.
        alembic_ok("downgrade", "0041")
        self.assertEqual(self._presentes(), set(TABELAS_ATE_0041))
        [(definicao,)] = self.consultar(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'audit_log_action'")
        self.assertNotIn("retention.hold", definicao)
        self.assertEqual(definicao.count("::text"), 9)
        alembic_ok("upgrade", "head")
        self.assertEqual(self._presentes(), set(TABELAS))

    def test_com_linhas_de_purga_e_sem_copia_recusa(self) -> None:
        exigir_base_descartavel()
        conexao = ligacao.ligar("admin")
        try:
            cursor = conexao.cursor()
            cursor.execute(
                f"INSERT INTO {PURGE_LOG} (execucao_id, classe, tabela, modo, resultado, "
                " motivo, linhas, politica_versao, iniciado_at) VALUES "
                "(gen_random_uuid(), 'events_outbox', 'platform.events_outbox', "
                " 'efectiva', 'ok', NULL, 1, 'v', now())")
            conexao.commit()
            with mock.patch.dict("os.environ", {"KAMBA_DOWNGRADE_0042_COPIA": ""}):
                resultado = alembic("downgrade", "0041")
            self.assertNotEqual(resultado.returncode, 0)
            self.assertIn("KAMBA_DOWNGRADE_0042_COPIA", resultado.stderr + resultado.stdout)
            self.assertIn("purge_log", self._presentes())
        finally:
            cursor = conexao.cursor()
            cursor.execute(f"DELETE FROM {PURGE_LOG} WHERE politica_versao = 'v'")
            conexao.commit()
            conexao.close()
