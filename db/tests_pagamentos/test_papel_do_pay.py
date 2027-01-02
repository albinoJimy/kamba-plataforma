"""KAM-288: o papel proprio do servico de pagamentos, contra PostgreSQL.

A revisao `0097` (decisoes 1A, 2A e 3A do fundador de 2026-12-03) da ao
`services/pay` o `kamba_pay_encomendas`, no lugar do `kamba_app`. O circuito do
KAM-278 com o papel novo corre em `test_servico_pay.py`; aqui fica o que ele
**nao** pode, uma recusa por ensaio, e cada uma confrontada com o `kamba_app`:

```text
tabela que nao usa     o papel novo leva 42501; o kamba_app le     (vermelho com o antigo)
escrever a encomenda   o papel novo leva 42501; o kamba_app escreve (vermelho com o antigo)
cobranca de assinatura o papel novo nao a ve nem a cria; o kamba_app ve-a
                       (vermelho com o antigo). Criar, o kamba_app ja nao criava:
                       a conta da KAMBA nao lhe e visivel, e o G-1 recusa (23514)
ledger fora da porta   42501 nos dois: o kamba_app nunca teve escrita no ledger
                       (0029), e o bloco di-lo
outro tenant           zero linhas nos dois: a tenant_iso ja o fazia
```

E a porta das lojas a reconciliar (2A): devolve so o tenant, so a quem a pode
chamar, e a variavel da politica do dono nao abre nada a quem a ligue a mao. Desde
a `0098` (KAM-298, opcao a do fundador de 2026-12-04) os estados fixos sao os tres
que se reconciliam, `ativo`, `teste_sandbox_ok` e `suspenso`; o `revogado` e os de
*onboarding* ficam de fora. E o consumo do `order.created`, com o SQL do
trabalhador do `core-ts`, corre com ele.
"""

from __future__ import annotations

import datetime
import json
import uuid
from pathlib import Path

import ligacao
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, ConsultaDoTypeScript, alembic_ok
from tests_pagamentos.base import ComLedger
from tests_pagamentos.test_subscricao_e_billing import (
    ABRIR,
    COBRANCA,
    CONTEXTO,
    EMITIR,
    FIM,
    INICIO,
    PRECO,
    ComBilling,
)

RAIZ = Path(__file__).resolve().parents[2]
TRABALHADOR = RAIZ / "packages" / "core-ts" / "src" / "eventos" / "trabalhador_bullmq.ts"

PAPEL = "kamba_pay_encomendas"
PROVIDER = "proxypay_rps"
LOJAS = "SELECT * FROM platform.pay_lojas_a_reconciliar(%s)"
#: O consumidor do `order.created` em `evt_subscricoes` (`services/pay/src/server.ts`).
CONSUMIDOR = "pay"

DEFINIR_TENANT = ConsultaDoTypeScript("SQL_DEFINIR_TENANT")
MARCAR_CONSUMIDO = ConsultaDoTypeScript("SQL_MARCAR_CONSUMIDO")
ULTIMO_SEQ = ConsultaDoTypeScript("SQL_ULTIMO_SEQ")
PARA_DLQ = ConsultaDoTypeScript("SQL_PARA_DLQ")
ENVELOPE_DO_EVENTO = ConsultaDoTypeScript("SQL_ENVELOPE_DO_EVENTO", TRABALHADOR)


class ComDoisPapeis(ComLedger):
    """Uma loja com conta e encomenda, e o papel novo e o antigo no contexto dela."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(self.tenant, provider=PROVIDER, estado="teste_sandbox_ok")
        self.encomenda = self.criar_encomenda(self.tenant)
        self.novo = self.cursor_papel("pay_encomendas", self.tenant)
        self.antigo = self.cursor_papel("app", self.tenant)


class TestRecusas(ComDoisPapeis):
    def test_uma_tabela_que_o_servico_nao_usa(self) -> None:
        sql = "SELECT count(*) FROM platform.contacts"
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.novo, sql)
        self.antigo.execute(sql)
        self.assertIsNotNone(self.antigo.fetchone(), "o kamba_app le os contactos da loja")

    def test_escrever_a_encomenda(self) -> None:
        sql = "UPDATE platform.orders_mirror SET atualizado_at = now() WHERE id = %s"
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.novo, sql, (self.encomenda,))
        self.antigo.execute(sql, (self.encomenda,))
        self.assertEqual(self.antigo.rowcount, 1, "o kamba_app escreve a encomenda")

    def test_o_ledger_fora_da_porta(self) -> None:
        """Vermelho nos dois: o `kamba_app` nunca teve `INSERT` no ledger (`0029`)."""
        sql = (
            "INSERT INTO platform.payment_events (charge_id, tipo_evento) "
            "VALUES (%s, 'pagamento_recebido')"
        )
        for cursor in (self.novo, self.antigo):
            self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, sql, (str(uuid.uuid4()),))

    def test_a_linha_de_outro_tenant(self) -> None:
        """Zero linhas nos dois: a `tenant_iso` ja o fazia, e o papel novo e `NOBYPASSRLS`."""
        outro = self.criar_tenant()
        for cursor in (self.cursor_papel("pay_encomendas", outro), self.cursor_papel("app", outro)):
            cursor.execute("SELECT count(*) FROM platform.orders_mirror WHERE id = %s", (self.encomenda,))
            self.assertEqual(cursor.fetchone()[0], 0)
            cursor.execute("SELECT count(*) FROM platform.payment_accounts WHERE id = %s", (self.conta,))
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_o_token_do_callback_nao_se_le(self) -> None:
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.novo,
            "SELECT webhook_token FROM platform.payment_accounts WHERE id = %s", (self.conta,),
        )

    def test_o_papel_nao_assume_outro(self) -> None:
        for papel in ("kamba_app", "kamba_pay", "kamba_batch", "kamba_migrator"):
            with self.subTest(papel=papel):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.novo, f"SET ROLE {papel}")


class TestCobrancasDeAssinatura(ComBilling):
    """O ciclo, a cobranca dele e o facto da emissao, **numa transaccao que nunca
    se confirma**: o ledger e append-only, e um ciclo com eventos que ficasse na
    base partia as descidas abaixo da `0055` que a suite corre depois (o
    `TestDowngradeDa0051`). Uma ligacao de administrador muda de papel para cada
    leitura (`SET LOCAL ROLE`), como no `test_dlq_reabertura`: o contexto da RLS
    vale para a transaccao inteira."""

    def setUp(self) -> None:
        super().setUp()
        self.cur = self.ligar("admin").cursor()
        self.cur.execute(CONTEXTO.sql, CONTEXTO.args(self.tenant))
        self.cur.execute(ABRIR.sql, ABRIR.args(self.subscricao, self.tenant, INICIO, FIM, "Banco de ensaio"))
        self.ciclo = str(self.cur.fetchone()[1])
        self.cobranca = str(uuid.uuid4())
        validade = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=72)
        self.cur.execute(
            COBRANCA.sql,
            COBRANCA.args(self.cobranca, self.tenant, self.ciclo, self.conta, "manual", None, PRECO, validade),
        )
        self.cur.fetchall()
        self.cur.execute(EMITIR.sql, EMITIR.args(self.cobranca, self.conta, PRECO))
        self.cur.fetchall()

    def como(self, papel: str, sql: str, parametros: tuple = ()) -> int:
        self.cur.execute(f"SET LOCAL ROLE {papel}")
        try:
            self.cur.execute(sql, parametros)
            return int(self.cur.fetchone()[0])
        finally:
            self.cur.execute("RESET ROLE")

    def test_o_papel_novo_nao_ve_a_cobranca_nem_o_ledger_do_ciclo(self) -> None:
        cobrancas = "SELECT count(*) FROM platform.payment_charges WHERE id = %s"
        self.assertEqual(self.como("kamba_app", cobrancas, (self.cobranca,)), 1,
                         "o kamba_app ve a cobranca de assinatura")
        self.assertEqual(self.como(PAPEL, cobrancas, (self.cobranca,)), 0)
        # O ledger do ciclo, pelas colunas do G7: o antigo ve o facto da emissao,
        # o novo nao ve nada; e o `charge_id` nem se le.
        do_ciclo = "SELECT count(*) FROM platform.payment_events WHERE account_id = %s"
        self.assertGreater(self.como("kamba_app", do_ciclo, (self.conta,)), 0,
                           "o kamba_app ve o ledger do ciclo")
        self.assertEqual(self.como(PAPEL, do_ciclo, (self.conta,)), 0)
        self.cur.execute(f"SET LOCAL ROLE {PAPEL}")
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.cur,
            "SELECT count(*) FROM platform.payment_events WHERE charge_id = %s", (self.cobranca,),
        )
        self.cur.execute("RESET ROLE")

    def test_o_papel_novo_nao_cria_uma_cobranca_de_ciclo(self) -> None:
        sql = (
            "INSERT INTO platform.payment_charges (id, tenant_id, billing_cycle_id, tentativa, "
            "account_id, provider, metodo, amount_minor, currency) "
            "VALUES (%s, %s, %s, 2, %s, 'manual', 'transferencia', 100, 'AOA')"
        )
        args = (str(uuid.uuid4()), self.tenant, self.ciclo, self.conta)
        self.cur.execute(f"SET LOCAL ROLE {PAPEL}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cur, sql, args)
        # O `kamba_app` ja nao a criava: a conta da KAMBA nao lhe e visivel, e o G-1 recusa.
        self.cur.execute("SET LOCAL ROLE kamba_app")
        self.assertErroSql(VIOLACAO_DE_CHECK, self.cur, sql, args)
        self.cur.execute("RESET ROLE")


class TestLojasAReconciliar(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.sandbox = self.criar_tenant()
        self.criar_conta(self.sandbox, provider=PROVIDER, estado="teste_sandbox_ok")
        self.activa = self.criar_tenant()
        self.criar_conta(self.activa, provider=PROVIDER, estado="ativo")
        self.suspensa = self.criar_tenant()
        self.criar_conta(self.suspensa, provider=PROVIDER, estado="suspenso")
        self.manual = self.criar_tenant()
        self.criar_conta(self.manual, provider="manual", estado="ativo")
        # KAM-298: os estados que a forma aprovada deixa de fora.
        self.por_iniciar = self.criar_tenant()
        self.criar_conta(self.por_iniciar, provider=PROVIDER, estado="nao_iniciado")
        self.revogada = self.criar_tenant()
        self.criar_conta(self.revogada, provider=PROVIDER, estado="revogado")

    def lojas(self, cursor, provider: str = PROVIDER) -> set[str]:
        cursor.execute(LOJAS, (provider,))
        return {str(linha[0]) for linha in cursor.fetchall()}

    def test_devolve_so_o_tenant_das_lojas_que_se_reconciliam(self) -> None:
        """Os dois estados que cobram e o `suspenso` (KAM-298): a loja cuja unica
        conta esta suspensa entra na volta da expiracao. Vermelho
        sobre a porta da `0097`, que a deixava de fora."""
        cursor = self.cursor_papel("pay_encomendas")
        tenants = self.lojas(cursor)
        self.assertLessEqual({self.sandbox, self.activa, self.suspensa}, tenants)
        self.assertNotIn(self.manual, tenants)

    def test_os_estados_que_a_forma_deixa_de_fora_nao_saem(self) -> None:
        """Uma loja so com conta `nao_iniciado`, e outra so com conta `revogado`,
        nao saem da porta (KAM-298: o papel nao volta a listar as lojas em
        qualquer estado). **Vermelho com os estados livres**: sem o `IN` da
        funcao, ou com ele vindo de quem chama, as duas saiam."""
        tenants = self.lojas(self.cursor_papel("pay_encomendas"))
        self.assertNotIn(self.por_iniciar, tenants)
        self.assertNotIn(self.revogada, tenants)
        # A lista e a da funcao, e nada mais: medida na definicao.
        (definicao,) = self.consultar(
            "SELECT pg_get_functiondef('platform.pay_lojas_a_reconciliar(text)'::regprocedure)"
        )
        self.assertIn("a.estado IN ('ativo', 'teste_sandbox_ok', 'suspenso')", definicao[0])
        # A forma: um `uuid` por linha, e nenhuma coluna da conta.
        self.assertEqual(
            self.consultar(
                "SELECT pg_get_function_result(%s::regprocedure)",
                ("platform.pay_lojas_a_reconciliar(text)",),
            ),
            [("SETOF uuid",)],
        )

    def test_os_estados_sao_da_funcao_e_nao_de_quem_chama(self) -> None:
        """Com os estados livres, o papel listava as lojas com conta em qualquer
        estado (achado da revisao): a assinatura so aceita o facilitador."""
        self.assertEqual(
            self.consultar(
                "SELECT pg_get_function_identity_arguments(p.oid) FROM pg_proc p "
                "WHERE p.proname = 'pay_lojas_a_reconciliar'"
            ),
            [("p_provider text",)],
        )
        # Por outro facilitador, so as lojas com conta dele: a suspensa do
        # ProxyPay nao sai pelo `manual`.
        cursor = self.cursor_papel("pay_encomendas")
        self.assertIn(self.manual, self.lojas(cursor, "manual"))
        self.assertNotIn(self.suspensa, self.lojas(cursor, "manual"))

    def test_sem_contexto_o_papel_nao_ve_conta_nenhuma(self) -> None:
        """A porta atravessa lojas; o papel nao. Sem contexto, a tabela le zero."""
        cursor = self.cursor_papel("pay_encomendas")
        cursor.execute("SELECT count(*) FROM platform.payment_accounts")
        self.assertEqual(cursor.fetchone()[0], 0)

    def test_so_o_papel_novo_a_executa(self) -> None:
        for identidade in ("app", "batch", "pay", "pay_hooks", "agr", "resolver", "identity", "audit"):
            with self.subTest(identidade=identidade):
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, self.cursor_papel(identidade), LOJAS, (PROVIDER,),
                )

    def test_a_variavel_ligada_a_mao_nao_abre_nada_e_a_porta_desliga_a(self) -> None:
        cursor = self.cursor_papel("pay_encomendas")
        cursor.execute("SELECT set_config('app.pay_lojas_busca', 'on', true)")
        cursor.execute("SELECT count(*) FROM platform.payment_accounts")
        self.assertEqual(cursor.fetchone()[0], 0, "a politica do dono nao e deste papel")
        self.lojas(cursor)
        cursor.execute("SELECT current_setting('app.pay_lojas_busca', true)")
        self.assertEqual(cursor.fetchone()[0], "off")

    def test_a_politica_e_so_do_dono_so_de_leitura_e_so_com_a_variavel(self) -> None:
        self.assertEqual(
            self.consultar(
                "SELECT cmd::text, permissive::text, roles::text, qual FROM pg_policies "
                "WHERE tablename = 'payment_accounts' AND policyname = 'pay_lojas_busca'"
            ),
            [("SELECT", "PERMISSIVE", "{kamba_migrator}",
              "(current_setting('app.pay_lojas_busca'::text, true) = 'on'::text)")],
        )

    def test_so_esta_porta_le_a_conta_como_dono(self) -> None:
        """A variavel que a politica le pode ser ligada pela aplicacao. O que ela
        abriria e codigo do dono a ler a `payment_accounts` na mesma transaccao:
        uma funcao `SECURITY DEFINER`, ou uma vista sem `security_invoker`, que a
        leia **ou que chegue a quem a le** — um gatilho `INVOKER` corre como o dono
        dentro de uma `DEFINER` (achado da revisao).

        Por isso, tres listas fechadas, todas pela definicao inteira
        (`pg_get_functiondef`, que ve tambem um corpo `BEGIN ATOMIC`):

        1. as funcoes que leem a conta, de qualquer seguranca;
        2. as `SECURITY DEFINER` entre elas: a porta, e as duas da conta bancaria (KAM-402), que
           filtram pelo tenant do contexto: com a variavel ligada continuam a ver so a loja delas. A
           `ts_mudanca_de_conta` (KAM-504) so compara o nome da tabela que a disparou, e nao le conta nenhuma. A
           `mensalidade_conta_confirmar` (KAM-534) so mexe na conta da KAMBA, a que nao tem loja, e so a consola a chama;
        3. as `SECURITY DEFINER` que escrevem na tabela do G-1 ou chamam uma das
           da lista 1: nenhuma.

        Falha no dia em que uma mudar, para que alguem decida antes."""
        leem = self.consultar(
            "SELECT p.proname::text, p.prosecdef FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND p.prokind = 'f' "
            "AND pg_get_functiondef(p.oid) ILIKE '%%payment_accounts%%' ORDER BY 1"
        )
        self.assertEqual(
            leem,
            [
                ("assert_beneficiary", False),
                # KAM-650: so a `breakglass_ler` a chama, no tenant do ciclo.
                ("caso_da_conta", False),
                ("conta_bancaria_confirmar", True),
                ("conta_bancaria_pedir", True),
                ("mensalidade_conta_confirmar", True),
                ("pay_lojas_a_reconciliar", True),
                ("resolve_webhook_token", False),
                ("ts_mudanca_de_conta", True),
            ],
        )
        self.assertEqual(
            self.consultar(
                "SELECT p.proname::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'platform' AND p.proname LIKE 'conta_bancaria_%%' "
                "AND pg_get_functiondef(p.oid) LIKE '%%WHERE a.tenant_id = v_tenant AND a.provider%%' ORDER BY 1"
            ),
            [("conta_bancaria_confirmar",), ("conta_bancaria_pedir",)],
        )
        self.assertEqual(
            self.consultar(
                "SELECT p.proname::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE p.prosecdef AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
                "AND p.proname <> 'pay_lojas_a_reconciliar' "
                "AND (pg_get_functiondef(p.oid) ~* 'INSERT\\s+INTO\\s+(platform\\.)?payment_charges' "
                # Chamadas, e nao mencoes: a `append_payment_event` cita o
                # `assert_beneficiary` num comentario, e nao o chama.
                "     OR pg_get_functiondef(p.oid) ~* 'resolve_webhook_token\\s*\\(' "
                "     OR pg_get_functiondef(p.oid) ~* 'assert_beneficiary\\s*\\(') ORDER BY 1"
            ),
            [],
        )
        self.assertEqual(
            self.consultar(
                "SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind IN ('v', 'm') AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
                "AND pg_get_viewdef(c.oid) ILIKE '%%payment_accounts%%' "
                "AND NOT coalesce('security_invoker=true' = ANY (c.reloptions), false) ORDER BY 1"
            ),
            [],
        )


class TestConsumo(ComLedger):
    """O consumo do `order.created` com o papel novo: o SQL do trabalhador do
    `core-ts`, na mesma ligacao e transaccao, como ele o envia (achado da revisao:
    o circuito so corria o SQL do `sql.ts`)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.cursor = self.ligar("pay_encomendas").cursor()
        self.cursor.execute(DEFINIR_TENANT.sql, DEFINIR_TENANT.args(self.tenant, True))
        self.cursor.fetchone()

    def correr(self, consulta: ConsultaDoTypeScript, *valores: object) -> int:
        self.cursor.execute(consulta.sql, consulta.args(*valores))
        if self.cursor.description:
            self.cursor.fetchall()
        return int(self.cursor.rowcount)

    def test_o_trabalhador_le_marca_e_manda_a_dlq(self) -> None:
        evento = str(uuid.uuid4())
        encomenda = str(uuid.uuid4())
        self.correr(ENVELOPE_DO_EVENTO, evento)
        self.assertEqual(
            self.correr(MARCAR_CONSUMIDO, CONSUMIDOR, evento, self.tenant, "order", encomenda, 1), 1
        )
        # A repeticao e o `ON CONFLICT`: zero, e e a primeira camada da idempotencia.
        self.assertEqual(
            self.correr(MARCAR_CONSUMIDO, CONSUMIDOR, evento, self.tenant, "order", encomenda, 1), 0
        )
        self.correr(ULTIMO_SEQ, CONSUMIDOR, "order", encomenda, str(uuid.uuid4()))
        envelope = json.dumps({"id": evento, "tipo": "order.created", "versao": 1,
                               "tenant_id": self.tenant})
        outro = str(uuid.uuid4())
        self.assertEqual(
            self.correr(PARA_DLQ, CONSUMIDOR, outro, "order.created", 1, self.tenant, envelope,
                        "o adaptador nao esta activo", 1),
            1,
        )
        self.assertEqual(
            self.correr(PARA_DLQ, CONSUMIDOR, outro, "order.created", 1, self.tenant, envelope,
                        "o adaptador nao esta activo", 2),
            0,
        )

    def test_nao_le_a_dlq_nem_o_outbox(self) -> None:
        for sql in ("SELECT erro FROM platform.events_dlq", "SELECT envelope FROM platform.events_outbox"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor, sql)


class TestARestritiva(ComLedger):
    def test_as_duas_restritivas_sao_so_do_papel_novo(self) -> None:
        self.assertEqual(
            self.consultar(
                "SELECT tablename::text, cmd::text, permissive::text, roles::text, qual, with_check "
                "FROM pg_policies WHERE policyname = 'pay_encomendas_sem_ciclos' ORDER BY 1"
            ),
            [
                ("payment_charges", "ALL", "RESTRICTIVE", "{kamba_pay_encomendas}",
                 "(billing_cycle_id IS NULL)", "(billing_cycle_id IS NULL)"),
                ("payment_events", "ALL", "RESTRICTIVE", "{kamba_pay_encomendas}",
                 "(billing_cycle_id IS NULL)", "(billing_cycle_id IS NULL)"),
            ],
        )


class TestDescida(ComLedger):
    def test_a_descida_da_0100_tira_o_tecto_manual_e_o_tipo_novo(self) -> None:
        """KAM-318: sem a `0100` o papel nao le o tecto manual, e o dono nao tem accao de pagamento."""
        alembic_ok("downgrade", "0099")
        try:
            conexao = ligacao.ligar("admin")
            try:
                c = conexao.cursor()
                c.execute("SELECT has_function_privilege(%s, 'platform.ten_tecto(uuid, text)', 'EXECUTE'), "
                          "       has_column_privilege(%s, 'platform.entitlements', 'limites', 'SELECT'), "
                          "       pg_get_constraintdef(oid) FROM pg_constraint "
                          " WHERE conname = 'owner_actions_tipo_ck'", (PAPEL, PAPEL))
                (executa, le, definicao) = c.fetchone()
                self.assertEqual((executa, le), (False, False))
                self.assertNotIn("confirmar_pagamento", definicao)
            finally:
                conexao.rollback()
                conexao.close()
        finally:
            alembic_ok("upgrade", "head")
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute("SELECT has_function_privilege(%s, 'platform.ten_tecto(uuid, text)', 'EXECUTE'), "
                      "       has_column_privilege(%s, 'platform.entitlements', 'limites', 'SELECT'), "
                      "       has_column_privilege(%s, 'platform.payment_accounts', 'manual_instrucoes', 'SELECT')",
                      (PAPEL, PAPEL, PAPEL))
            self.assertEqual(tuple(c.fetchone()), (True, True, False))
        finally:
            conexao.rollback()
            conexao.close()

    def test_a_descida_da_0098_repoe_os_dois_estados_e_o_execute_fica(self) -> None:
        """A `0098` desce para a `0097`: a porta volta a deixar a conta suspensa
        de fora, e a ACL fica (o `CREATE OR REPLACE` guarda-a)."""
        alembic_ok("downgrade", "0097")
        try:
            conexao = ligacao.ligar("admin")
            try:
                c = conexao.cursor()
                c.execute("SELECT version_num FROM public.alembic_version")
                self.assertEqual([tuple(x) for x in c.fetchall()], [("0097",)])
                c.execute(
                    "SELECT pg_get_functiondef('platform.pay_lojas_a_reconciliar(text)'::regprocedure)"
                )
                definicao = c.fetchone()[0]
                self.assertIn("a.estado IN ('ativo', 'teste_sandbox_ok')", definicao)
                self.assertNotIn("suspenso", definicao)
                c.execute(
                    "SELECT prosecdef FROM pg_proc "
                    "WHERE oid = 'platform.pay_lojas_a_reconciliar(text)'::regprocedure"
                )
                self.assertTrue(c.fetchone()[0])
                for papel, pode in ((PAPEL, True), ("kamba_app", False), ("public", False)):
                    with self.subTest(papel=papel):
                        c.execute(
                            "SELECT has_function_privilege(%s, "
                            "'platform.pay_lojas_a_reconciliar(text)', 'EXECUTE')",
                            (papel,),
                        )
                        self.assertEqual(c.fetchone()[0], pode)
            finally:
                conexao.rollback()
                conexao.close()
        finally:
            alembic_ok("upgrade", "head")

    def test_a_descida_repoe_a_0096_e_o_papel_fica_sem_nada(self) -> None:
        """Desce **ate a `0096`** e nao um passo, pela razao do KAM-286: com uma
        revisao nova por cima, o Alembic desce-a primeiro e a base fica na `0096`
        na mesma. O papel continua a existir (nasce do `bootstrap`), sem nada."""
        alembic_ok("downgrade", "0096")
        try:
            conexao = ligacao.ligar("admin")
            try:
                c = conexao.cursor()
                c.execute("SELECT version_num FROM public.alembic_version")
                self.assertEqual([tuple(x) for x in c.fetchall()], [("0096",)])
                c.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (PAPEL,))
                self.assertEqual(c.fetchone()[0], 1)
                for consulta in (
                    "SELECT count(*) FROM information_schema.role_table_grants WHERE grantee = %s",
                    "SELECT count(*) FROM information_schema.column_privileges WHERE grantee = %s",
                    # Os trincos do `pg_catalog` da-os o `bootstrap`, que esta descida nao desfaz (KAM-651).
                    "SELECT count(*) FROM information_schema.role_routine_grants WHERE grantee = %s "
                    "AND NOT (specific_schema = 'pg_catalog' AND routine_name ~ '^pg_(try_)?advisory')",
                    "SELECT count(*) FROM pg_policies WHERE %s = ANY (roles)",
                ):
                    with self.subTest(consulta=consulta):
                        c.execute(consulta, (PAPEL,))
                        self.assertEqual(c.fetchone()[0], 0)
                c.execute("SELECT has_schema_privilege(%s, 'platform', 'USAGE')", (PAPEL,))
                self.assertFalse(c.fetchone()[0])
                c.execute(
                    "SELECT count(*) FROM pg_policies WHERE policyname IN "
                    "('pay_lojas_busca', 'pay_encomendas_sem_ciclos')"
                )
                self.assertEqual(c.fetchone()[0], 0)
                c.execute("SELECT to_regprocedure('platform.pay_lojas_a_reconciliar(text)')")
                self.assertIsNone(c.fetchone()[0])
                # O `append_payment_event` volta aos dois papeis da `0096`.
                c.execute(
                    "SELECT has_function_privilege(%s, 'platform.append_payment_event(uuid, text, "
                    "uuid, bigint, text, boolean, text, text, text, uuid, text, jsonb, timestamptz)', "
                    "'EXECUTE')",
                    (PAPEL,),
                )
                self.assertFalse(c.fetchone()[0])
            finally:
                conexao.rollback()
                conexao.close()
        finally:
            alembic_ok("upgrade", "head")
