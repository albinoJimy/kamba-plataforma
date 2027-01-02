"""KAM-278: o SQL do servico de pagamentos contra PostgreSQL, com os papeis dele.

O texto e o que o TypeScript envia (`services/pay/src/sql.ts`, o `reconciliacao.ts`
e as cadeias do `hooks.ts`), pelo `ConsultaDoTypeScript`; o papel e o do servico:
desde o KAM-288 (revisao `0097`, decisao 1A do fundador) o `kamba_pay_encomendas`
para cobrar e escrever, e nao o `kamba_app`; o `kamba_pay_hooks` para receber. O
que o papel novo **nao** pode mede-se em `test_papel_do_pay.py`. O que aqui se mede
e o que so a base pode dizer:

```text
a ordem           a cobranca entra **com** a referencia, e repetir o INSERT nao
                  levanta; o facto `referencia_emitida` leva-a a `emitida` e
                  publica o `payment.reference_issued`
o tecto           acima do tecto o INSERT e recusado (23514): por isso o servico
                  confere antes de pedir o numero
o worker          recebido e confirmado na mesma transaccao; o mesmo pagamento
                  outra vez e o G7 (`SQL_JA_REGISTADO`) e o 23505
o produtor        o envelope sai com o `application_name` da ligacao (KAM-282)
a chave           a referencia da chave le-se com o papel do servico; o papel dos
                  hooks nao a ve
as lojas          a reconciliacao acha-as pela porta que devolve so o tenant
o estado          as contas leem-se com a palavra do dominio da base, e a de
                  `staging` esta em `teste_sandbox_ok`
a expiracao       (KAM-289) as vencidas leem-se pelo limite; o `cobranca_expirada`
                  do sistema leva a `expirada` e publica o `payment.expired`; o
                  tardio (`pagamento_confirmado` sobre `expirada`) paga
a suspensa        (KAM-298) a loja so com conta `suspenso` sai da porta, e a
                  cobranca vencida dela expira; o pagamento da fila ganha
a manual         (KAM-318) a loja so com conta `manual`: o tecto le-se com o papel
                  do servico, a cobranca entra sem referencia e com o metodo
                  `manual`, e a demo do KAM-108 (declarar, confirmar) publica o
                  `payment.manual_confirmed`
a barreira        (KAM-289) o INSERT so entra sobre uma encomenda `criada`, e a
                  tranca da encomenda serializa-o com o cancelamento do COM, nas
                  duas ordens
```
"""

from __future__ import annotations

import datetime
import re
import uuid
from pathlib import Path

from tests import factories
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, VIOLACAO_DE_UNICIDADE, ConsultaDoTypeScript
from tests_pagamentos.base import VALOR, ComLedger
from tests_pagamentos.manual_base import TECTO_MANUAL as MANUAL_MAX, ComConfirmacaoManual

RAIZ = Path(__file__).resolve().parents[2]
SQL_DO_PAY = RAIZ / "services" / "pay" / "src" / "sql.ts"
EXPIRACAO_DO_CORE = RAIZ / "packages" / "core-ts" / "src" / "pagamentos" / "expiracao.ts"
CONSULTAS_DO_COM = RAIZ / "services" / "com" / "src" / "orders" / "consultas.ts"
RECONCILIACAO = RAIZ / "services" / "pay" / "src" / "reconciliacao.ts"
HOOKS = RAIZ / "packages" / "core-ts" / "src" / "pagamentos" / "hooks.ts"

PROVIDER = "proxypay_rps"
#: O `application_name` que o `server.ts` do `pay` poe nas ligacoes.
PRODUTOR = "pay"
ESTADOS_QUE_COBRAM = ["ativo", "teste_sandbox_ok"]
#: O `metodo` da cobranca do ProxyPay (`$9` desde o KAM-318, que o pos variavel para a manual).
METODO = "referencia"


def _consulta(nome: str, ficheiro: Path = SQL_DO_PAY) -> ConsultaDoTypeScript:
    return ConsultaDoTypeScript(nome, ficheiro)


ENCOMENDA = _consulta("SQL_ENCOMENDA_A_COBRAR")
CONTA_DA_LOJA = _consulta("SQL_CONTA_DA_LOJA")
TECTO = _consulta("SQL_TECTO_DA_LOJA")
TECTO_MANUAL = _consulta("SQL_TECTO_MANUAL_DA_LOJA")
DA_ENCOMENDA = _consulta("SQL_COBRANCA_DA_ENCOMENDA")
POR_ID = _consulta("SQL_COBRANCA_POR_ID")
INSERIR = _consulta("SQL_INSERIR_COBRANCA")
POR_REFERENCIA = _consulta("SQL_COBRANCA_POR_REFERENCIA")
JA_REGISTADO = _consulta("SQL_JA_REGISTADO")
SEGREDOS = _consulta("SQL_SEGREDOS_DA_CONTA")
CONTAS = _consulta("SQL_CONTAS_DO_FACILITADOR", RECONCILIACAO)
LOJAS = _consulta("SQL_LOJAS_A_RECONCILIAR", RECONCILIACAO)
APPEND = _consulta("SQL_APPEND_PAYMENT_EVENT", HOOKS)
VENCIDAS = _consulta("SQL_COBRANCAS_VENCIDAS")
MANUAIS_VENCIDAS = _consulta("SQL_COBRANCAS_MANUAIS_VENCIDAS")
POR_RESPONDER = _consulta("SQL_DECLARACOES_POR_RESPONDER")
SEM_RESPOSTA = _consulta("SQL_CONFIRMACAO_SEM_RESPOSTA")
COM_RECEBIDO = _consulta("SQL_COBRANCA_COM_RECEBIDO")
PAGAVEIS = _consulta("SQL_COBRANCAS_PAGAVEIS")
ESTADO_DA_COBRANCA = _consulta("SQL_ESTADO_DA_COBRANCA")
#: KAM-343: o `payment.reference_failed` de uma recusa definitiva, pelo papel do servico.
EMITIR_RECUSA = _consulta("SQL_EMITIR_RECUSA")
TRANCAR = _consulta("SQL_TRANCAR_COBRANCA_DA_ENCOMENDA", EXPIRACAO_DO_CORE)
#: A metade do COM da barreira: ha cobranca desta encomenda?
COBRANCA_EXISTE = _consulta("SQL_COBRANCA_DA_ENCOMENDA_EXISTE", CONSULTAS_DO_COM)
#: A leitura do cancelamento por prazo, como `kamba_batch` (KAM-289, 2A).
SEM_REFERENCIA = _consulta("SQL_ENCOMENDAS_SEM_REFERENCIA", CONSULTAS_DO_COM)

#: `lock_not_available`: a tranca nao veio dentro do `lock_timeout`.
TRANCA_OCUPADA = "55P03"


class ComServicoPay(ComLedger):
    """Uma loja com a conta do facilitador em `teste_sandbox_ok` e uma encomenda."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.conta = self.criar_conta(
            self.tenant, provider=PROVIDER, estado="teste_sandbox_ok", credenciais_ref="proxypay_api_key"
        )
        self.encomenda = self.criar_encomenda(self.tenant)
        # KAM-288: o papel do servico, e nao o `kamba_app`.
        self.app = self.ligar("pay_encomendas").cursor()
        self.app.execute("SET application_name TO 'pay'")
        self.contexto(self.app, self.tenant)

    def contexto(self, cursor, tenant: str) -> None:
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant,))
        cursor.fetchone()

    def correr(self, consulta: ConsultaDoTypeScript, *valores: object, cursor=None) -> list[list]:
        c = cursor or self.app
        c.execute(consulta.sql, consulta.args(*valores))
        return [list(x) for x in c.fetchall()] if c.description else []

    def inserir(self, cobranca: str, referencia: str | None, valor: int = VALOR, *, metodo: str = METODO,
                tentativa: int = 1) -> None:
        validade = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
        self.correr(INSERIR, cobranca, self.tenant, self.encomenda, self.conta, PROVIDER, referencia, valor, validade,
                    metodo, tentativa)

    def facto(self, cobranca: str, tipo: str, metodo: str, decisao: str, evento: str | None = None) -> list[list]:
        return self.correr(
            APPEND, cobranca, tipo, self.conta, VALOR, metodo, True, decisao, None,
            "sistema" if metodo == "sistema" else "provider", None, evento, "{}", None,
        )

    def envelopes(self, tipo: str) -> list[list]:
        # O papel do servico nao le o *outbox* (escreve-o so pela porta do
        # ledger): confirma-se e le-se como administrador. A limpeza do
        # `ComLedger` apaga o *outbox* dos tenants do ensaio.
        self.confirmar(self.app, self.tenant)
        self.semente.execute(
            "SELECT envelope->>'produtor' FROM platform.events_outbox WHERE tenant_id = %s AND tipo = %s",
            (self.tenant, tipo),
        )
        return [list(x) for x in self.semente.fetchall()]


class TestEmissao(ComServicoPay):
    def test_a_cobranca_entra_com_a_referencia_e_o_facto_publica_com_o_produtor(self) -> None:
        (encomenda,) = self.correr(ENCOMENDA, self.encomenda)
        self.assertEqual((encomenda[1], encomenda[4]), (VALOR, "nao_aplicavel"))
        # KAM-398: o papel do servico le a criacao e o prazo, que e nulo sem escolha da loja.
        self.assertEqual((encomenda[7] is None, encomenda[8]), (False, None))
        (conta,) = self.correr(CONTA_DA_LOJA, self.tenant, PROVIDER, ESTADOS_QUE_COBRAM)
        self.assertEqual((str(conta[0]), conta[1], conta[4]), (self.conta, "proxypay_api_key", "teste_sandbox_ok"))
        self.assertTrue(self.correr(TECTO, self.tenant, False, VALOR, self.encomenda)[0][0] >= VALOR)

        cobranca = str(uuid.uuid4())
        self.inserir(cobranca, "100000001")
        # Repetir o INSERT da mesma encomenda nao levanta: fica a primeira.
        self.inserir(str(uuid.uuid4()), "100000002")
        (lida,) = self.correr(DA_ENCOMENDA, self.encomenda)
        self.assertEqual((str(lida[0]), lida[3], lida[6]), (cobranca, "100000001", "iniciada"))
        self.assertEqual(len(self.correr(POR_ID, cobranca)), 1)

        (feito,) = self.facto(cobranca, "referencia_emitida", "sistema", "informativo")
        self.assertEqual(feito[3], "emitida")
        self.assertEqual(self.envelopes("payment.reference_issued"), [[PRODUTOR]])

    def test_com_o_limite_ligado_o_tecto_e_o_de_quem_paga(self) -> None:
        """KAM-676: pagar ao receber so leva o do plano; pagar antes tem de caber, e a propria encomenda nao conta duas vezes."""
        # A `semente` confirma cada instrucao, e uma linha `trust.tecto` no `audit_log` nao se apaga: parava as descidas da suite.
        self.semente.execute("ALTER TABLE platform.trust_level DISABLE TRIGGER trust_level_auditado")
        self.addCleanup(self.semente.execute, "ALTER TABLE platform.trust_level ENABLE ALWAYS TRIGGER trust_level_auditado")
        self.semente.execute(
            "UPDATE platform.trust_level SET por_entregar_max_minor = greatest(tecto_pedido_minor, %s) WHERE tenant_id = %s "
            "RETURNING tecto_pedido_minor, por_entregar_max_minor", (VALOR, self.tenant))
        tecto, limite = self.semente.fetchone()
        self.assertGreater(self.correr(TECTO, self.tenant, True, limite + 1, self.encomenda)[0][0], limite)
        self.assertEqual(self.correr(TECTO, self.tenant, False, VALOR, self.encomenda)[0][0], tecto)
        self.assertEqual(self.correr(TECTO, self.tenant, False, limite + 1, self.encomenda)[0][0], 0)
        # O que ja esta por pagar ocupa lugar: outra encomenda do limite inteiro nao cabe ao lado desta.
        self.assertEqual(self.correr(TECTO, self.tenant, False, limite, None)[0][0], 0)

    def test_a_encomenda_que_a_loja_aceitou_cobra_se_desde_a_aceitacao(self) -> None:
        """KAM-432: o papel do servico le o instante, e e dele que se conta o prazo para pagar."""
        aceite = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=3)
        self.semente.execute(
            "UPDATE platform.orders_mirror SET criado_at = criado_at - interval '10 hours', "
            " confirmacao_dono = 'confirmada', confirmacao_dono_ate = now(), confirmacao_dono_at = %s WHERE id = %s",
            (aceite, self.encomenda))
        [linha] = self.correr(ENCOMENDA, self.encomenda)
        self.assertIn(aceite, linha)
        self.assertIn("confirmada", linha)

    def test_acima_do_tecto_o_insert_e_recusado(self) -> None:
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.app, INSERIR.sql,
            INSERIR.args(str(uuid.uuid4()), self.tenant, self.encomenda, self.conta, PROVIDER, "100000003",
                         10**12, datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24), METODO, 1),
        )

    def test_mudar_de_meio_anula_a_primeira_e_so_ha_uma_cobranca_activa(self) -> None:
        """KAM-400: a segunda tentativa, com o papel do servico e as cadeias do `mudanca.ts`."""
        # Fica confirmado na base, e o `downgrade` da 0114 recusa com um meio gravado.
        self.addCleanup(self.confirmar, self.semente, self.tenant)
        self.addCleanup(
            self.semente.execute,
            "UPDATE platform.orders_mirror SET meio_pagamento = NULL WHERE id = %s", (self.encomenda,))
        self.semente.execute(
            "UPDATE platform.orders_mirror SET meio_pagamento = 'numerario_loja' WHERE id = %s", (self.encomenda,))
        self.confirmar(self.semente, self.tenant)
        self.assertEqual(self.correr(ENCOMENDA, self.encomenda)[0][6], "numerario_loja")
        primeira, segunda = str(uuid.uuid4()), str(uuid.uuid4())
        self.inserir(primeira, "100000004")
        self.facto(primeira, "referencia_emitida", "sistema", "informativo")
        # Com a primeira por anular, a segunda nao entra: o indice so deixa uma activa.
        self.inserir(segunda, None, metodo="cod", tentativa=2)
        self.assertEqual(self.correr(POR_ID, segunda), [])
        (anulada,) = self.facto(primeira, "cobranca_cancelada", "sistema", "informativo")
        self.assertEqual(anulada[3], "cancelada")
        # A encomenda ja vai em `aguarda_pagamento`: a segunda entra, e outra primeira nao.
        self.semente.execute(
            "WITH mudada AS (UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1 "
            "                 WHERE id = %s RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id) "
            "SELECT tenant_id, id, 'criada', 'aguarda_pagamento', version, 'payment.reference_issued', %s, 'sistema', 'com' "
            "  FROM mudada",
            (self.encomenda, str(uuid.uuid4())))
        self.confirmar(self.semente, self.tenant)
        self.inserir(segunda, None, metodo="cod", tentativa=2)
        (ultima,) = self.correr(DA_ENCOMENDA, self.encomenda)
        self.assertEqual((str(ultima[0]), ultima[6], ultima[7], ultima[8]), (segunda, "iniciada", 2, "cod"))
        self.assertEqual(ultima[9], self.correr(POR_ID, primeira)[0][4], "o prazo da primeira e o tecto dos seguintes")
        self.facto(segunda, "referencia_emitida", "sistema", "informativo")
        self.confirmar(self.app, self.tenant)
        self.semente.execute(
            "SELECT id::text FROM platform.payment_charges WHERE order_id = %s AND estado IN ('iniciada', 'emitida')",
            (self.encomenda,))
        self.assertEqual([x[0] for x in self.semente.fetchall()], [segunda])

    def test_a_encomenda_de_outro_tenant_nao_se_ve(self) -> None:
        outro = self.criar_tenant()
        self.contexto(self.app, outro)
        self.assertEqual(self.correr(ENCOMENDA, self.encomenda), [])
        self.assertEqual(self.correr(CONTA_DA_LOJA, self.tenant, PROVIDER, ESTADOS_QUE_COBRAM), [])


class TestWorker(ComServicoPay):
    def setUp(self) -> None:
        super().setUp()
        self.cobranca = str(uuid.uuid4())
        self.inserir(self.cobranca, "100000010")
        self.facto(self.cobranca, "referencia_emitida", "sistema", "informativo")

    def test_recebido_e_confirmado_na_mesma_transaccao_e_o_g7(self) -> None:
        (g3,) = self.correr(POR_REFERENCIA, self.conta, "100000010")
        self.assertEqual((str(g3[0]), g3[5]), (self.cobranca, "emitida"))
        self.assertEqual(self.correr(JA_REGISTADO, PROVIDER, self.conta, "rps:1"), [[False]])
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:1")
        (feito,) = self.facto(self.cobranca, "pagamento_confirmado", "hmac", "aceite", "rps:1")
        self.assertEqual(feito[3], "paga")
        self.assertEqual(self.envelopes("payment.confirmed"), [[PRODUTOR]])
        self.assertEqual(self.correr(JA_REGISTADO, PROVIDER, self.conta, "rps:1"), [[True]])
        # A outra via (o callback e a fila ao mesmo tempo): o mesmo facto e o 23505.
        self.assertErroSql(
            VIOLACAO_DE_UNICIDADE, self.app, APPEND.sql,
            APPEND.args(self.cobranca, "pagamento_recebido", self.conta, VALOR, "consulta", True, "informativo",
                        None, "provider", None, "rps:1", "{}", None),
        )

    def test_a_cobranca_diz_se_foi_a_encomenda_que_se_cancelou(self) -> None:
        """KAM-399: so entao o pagamento de uma cobranca anulada segue para o COM, que o devolve."""
        self.facto(self.cobranca, "cobranca_cancelada", "sistema", "informativo")
        self.assertEqual(self.correr(POR_REFERENCIA, self.conta, "100000010")[0][5:], ["cancelada", False])
        self.confirmar(self.app, self.tenant)
        self.semente.execute(
            "WITH e AS (UPDATE platform.orders_mirror SET estado = 'cancelada', version = version + 1 "
            "            WHERE id = %s RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind, actor_id) "
            "SELECT tenant_id, id, 'criada', 'cancelada', version, 'cliente_desiste', 'agente', 'a-1' FROM e",
            (self.encomenda,),
        )
        self.assertEqual(self.correr(POR_REFERENCIA, self.conta, "100000010")[0][5:], ["cancelada", True])
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:77")
        (feito,) = self.facto(self.cobranca, "pagamento_duplicado", "hmac", "informativo", "rps:77")
        self.assertEqual(feito[3], "cancelada")
        self.assertEqual(self.envelopes("payment.confirmed"), [[PRODUTOR]])

    def test_quem_paga_a_referencia_antiga_paga_a_encomenda_e_a_cobranca_nova_anula_se(self) -> None:
        """KAM-555: o cliente mudou de meio e pagou a referencia que ja tinha. Sem isto ficava por pagar."""
        self.facto(self.cobranca, "cobranca_cancelada", "sistema", "informativo")
        self.confirmar(self.app, self.tenant)
        nova = self.criar_cobranca(
            self.tenant, self.conta, order_id=self.encomenda, amount_minor=VALOR, metodo="cod", referencia=None, tentativa=2)
        self.confirmar(self.semente, self.tenant)
        self.assertEqual(self.correr(POR_REFERENCIA, self.conta, "100000010")[0][5:], ["cancelada", False])
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:55")
        (feito,) = self.facto(self.cobranca, "pagamento_confirmado", "hmac", "aceite", "rps:55")
        self.assertEqual(feito[3], "paga")
        self.assertEqual(self.envelopes("payment.confirmed"), [[PRODUTOR]])
        # A nova continua viva e e a que o `order.paid` encontra: anula-se, e ninguem a paga outra vez.
        self.assertEqual((str(self.correr(DA_ENCOMENDA, self.encomenda)[0][0]), self.correr(DA_ENCOMENDA, self.encomenda)[0][6]), (nova, "emitida"))
        (anulada,) = self.facto(nova, "cobranca_cancelada", "sistema", "informativo")
        self.assertEqual(anulada[3], "cancelada")

    def test_a_referencia_e_por_conta(self) -> None:
        outra = self.criar_conta(self.tenant, provider=PROVIDER)  # fica fora dos estados que cobram
        self.assertEqual(self.correr(POR_REFERENCIA, outra, "100000010"), [])


class TestConta(ComServicoPay):
    def test_a_referencia_da_chave_le_se_com_o_papel_do_servico_e_nao_como_hooks(self) -> None:
        self.assertEqual(self.correr(SEGREDOS, self.conta), [["proxypay_api_key"]])
        hooks = self.ligar("pay_hooks").cursor()
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, hooks, SEGREDOS.sql, SEGREDOS.args(self.conta),
        )

    def test_as_contas_leem_se_com_a_palavra_do_dominio(self) -> None:
        (linha,) = self.correr(CONTAS, self.tenant, PROVIDER)
        self.assertEqual(linha[4], "teste_sandbox_ok")
        self.assertNotIn("activa", {x[4] for x in self.correr(CONTAS, self.tenant, PROVIDER)})

    def test_as_lojas_a_reconciliar_vem_da_porta(self) -> None:
        lojas = {str(x[0]) for x in self.correr(LOJAS, PROVIDER)}
        self.assertIn(self.tenant, lojas)


class TestRecusa(ComServicoPay):
    """KAM-343, criterio 12: a recusa sai pelo `evt_emitir`, com o papel e o produtor do servico."""

    def test_a_recusa_publica_o_payment_reference_failed_com_o_produtor(self) -> None:
        payload = '{"order_id": "%s", "motivo": "sem_conta"}' % self.encomenda
        (linha,) = self.correr(EMITIR_RECUSA, self.tenant, self.encomenda, payload)
        self.assertIsNotNone(linha[0])
        self.assertEqual(self.envelopes("payment.reference_failed"), [[PRODUTOR]])
        self.semente.execute(
            "SELECT envelope->'payload'->>'motivo', agregado_tipo, versao FROM platform.events_outbox "
            "WHERE tenant_id = %s AND tipo = 'payment.reference_failed'",
            (self.tenant,),
        )
        # A `v3`, a unica com a `falha_tecnica` (revisao `0104`).
        self.assertEqual([list(x) for x in self.semente.fetchall()], [["sem_conta", "order", 3]])

    def test_a_falha_tecnica_publica_pela_mesma_porta(self) -> None:
        """Decisao «avaria técnica A»: o motivo `falha_tecnica`, pela mesma cadeia e papel."""
        payload = '{"order_id": "%s", "motivo": "falha_tecnica"}' % self.encomenda
        (linha,) = self.correr(EMITIR_RECUSA, self.tenant, self.encomenda, payload)
        self.assertIsNotNone(linha[0])
        self.confirmar(self.app, self.tenant)
        self.semente.execute(
            "SELECT envelope->'payload'->>'motivo', versao FROM platform.events_outbox "
            "WHERE tenant_id = %s AND tipo = 'payment.reference_failed'",
            (self.tenant,),
        )
        self.assertEqual([list(x) for x in self.semente.fetchall()], [["falha_tecnica", 3]])

    def test_o_papel_nao_emite_outro_tipo(self) -> None:
        """A restritiva `pay_encomendas_so_a_recusa`: um `payment.confirmed` fora da porta recusa."""
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, self.app,
            "SELECT platform.evt_emitir('payment.confirmed', 1::smallint, %s::uuid, 'order', %s, '{}'::jsonb)",
            (self.tenant, self.encomenda),
        )

    def test_o_papel_continua_sem_ler_o_outbox(self) -> None:
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.app, "SELECT 1 FROM platform.events_outbox", ())


class TestCadeias(ComServicoPay):
    def test_cada_cadeia_do_pay_e_exercitada_aqui(self) -> None:
        """Nos dois sentidos: uma cadeia nova no `sql.ts` sem ensaio aqui avermelha."""
        texto = SQL_DO_PAY.read_text(encoding="utf-8")
        declaradas = set(re.findall(r'^  "(SQL_[A-Z_]+)",$', texto, re.M))
        exportadas = set(re.findall(r"^export const (SQL_[A-Z_]+) = `", texto, re.M))
        self.assertEqual(declaradas, exportadas)
        exercitadas = {c.nome for c in (ENCOMENDA, CONTA_DA_LOJA, TECTO, DA_ENCOMENDA, POR_ID, INSERIR,
                                        POR_REFERENCIA, JA_REGISTADO, SEGREDOS, VENCIDAS, ESTADO_DA_COBRANCA,
                                        PAGAVEIS, TECTO_MANUAL, EMITIR_RECUSA, MANUAIS_VENCIDAS,
                                        POR_RESPONDER, SEM_RESPOSTA, COM_RECEBIDO)}
        self.assertEqual(exercitadas, exportadas)


class TestPagaveis(ComServicoPay):
    """KAM-297: o comando da sandbox escolhe a cobranca a pagar com o papel do servico."""

    def setUp(self) -> None:
        super().setUp()
        self.cobranca = str(uuid.uuid4())
        self.inserir(self.cobranca, "100000050")
        self.agora = datetime.datetime.now(datetime.timezone.utc)

    def pagaveis(self, agora=None, tenant=None) -> list[str]:
        return [str(l[0]) for l in self.correr(PAGAVEIS, tenant or self.tenant, PROVIDER, agora or self.agora)]

    def test_so_a_emitida_antes_do_valid_until(self) -> None:
        self.assertEqual(self.pagaveis(), [], "a iniciada ainda nao se paga")
        self.facto(self.cobranca, "referencia_emitida", "sistema", "informativo")
        (linha,) = self.correr(PAGAVEIS, self.tenant, PROVIDER, self.agora)
        self.assertEqual((str(linha[0]), linha[1], linha[2], linha[3]), (self.cobranca, "100000050", VALOR, "emitida"))
        validade = self.correr(POR_ID, self.cobranca)[0][4]
        self.assertEqual(self.pagaveis(validade), [], "o limite e estrito")
        self.facto(self.cobranca, "cobranca_expirada", "sistema", "informativo")
        self.assertEqual(self.pagaveis(), [], "a expirada ja nao se paga")

    def test_outra_loja_nao_ve_a_cobranca(self) -> None:
        self.facto(self.cobranca, "referencia_emitida", "sistema", "informativo")
        outro = self.criar_tenant()
        self.contexto(self.app, outro)
        self.assertEqual(self.pagaveis(), [])
        self.assertEqual(self.pagaveis(tenant=outro), [])


class TestExpiracao(ComServicoPay):
    """KAM-289 (1A, 3A): a leitura das vencidas, a escrita da expiracao e o tardio."""

    def setUp(self) -> None:
        super().setUp()
        self.cobranca = str(uuid.uuid4())
        self.inserir(self.cobranca, "100000040")
        self.facto(self.cobranca, "referencia_emitida", "sistema", "informativo")
        self.validade = self.correr(POR_ID, self.cobranca)[0][4]

    def vencidas(self, limite) -> list[str]:
        return [str(l[0]) for l in self.correr(VENCIDAS, self.tenant, PROVIDER, limite, 100)]

    def test_as_vencidas_leem_se_pelo_limite_e_so_as_emitidas(self) -> None:
        um_segundo = datetime.timedelta(seconds=1)
        self.assertEqual(self.vencidas(self.validade), [], "o limite e estrito")
        self.assertEqual(self.vencidas(self.validade + um_segundo), [self.cobranca])
        (linha,) = self.correr(VENCIDAS, self.tenant, PROVIDER, self.validade + um_segundo, 100)
        self.assertEqual((str(linha[1]), linha[2]), (self.conta, VALOR))
        (cobranca,) = self.correr(ESTADO_DA_COBRANCA, self.cobranca)
        self.assertEqual([cobranca[0], cobranca[1], str(cobranca[2]), cobranca[3]], ["emitida", VALOR, self.encomenda, False])
        # Outra loja nao ve esta.
        outro = self.criar_tenant()
        self.contexto(self.app, outro)
        self.assertEqual(self.correr(VENCIDAS, self.tenant, PROVIDER, self.validade + um_segundo, 100), [])

    def test_a_expiracao_do_sistema_leva_a_expirada_e_publica_o_payment_expired(self) -> None:
        (feito,) = self.facto(self.cobranca, "cobranca_expirada", "sistema", "informativo")
        self.assertEqual(feito[3], "expirada")
        self.assertEqual(self.envelopes("payment.expired"), [[PRODUTOR]])
        self.assertEqual(self.vencidas(self.validade + datetime.timedelta(days=1)), [], "ja nao e vencida")
        # Duas voltas, uma escrita: a porta recusa a segunda.
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.app, APPEND.sql,
            APPEND.args(self.cobranca, "cobranca_expirada", self.conta, VALOR, "sistema", True, "informativo",
                        None, "sistema", None, None, "{}", None),
        )

    def test_o_tardio_sobre_a_expirada_paga_e_publica_o_payment_confirmed(self) -> None:
        self.facto(self.cobranca, "cobranca_expirada", "sistema", "informativo")
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:40")
        (feito,) = self.facto(self.cobranca, "pagamento_confirmado", "hmac", "aceite", "rps:40")
        self.assertEqual(feito[3], "paga")
        self.assertEqual(self.envelopes("payment.confirmed"), [[PRODUTOR]])

    def test_a_expiracao_sobre_uma_paga_e_recusada(self) -> None:
        """Um pagamento que entrou entre a reconciliacao e a escrita ganha: a porta recusa a aresta."""
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:41")
        self.facto(self.cobranca, "pagamento_confirmado", "hmac", "aceite", "rps:41")
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.app, APPEND.sql,
            APPEND.args(self.cobranca, "cobranca_expirada", self.conta, VALOR, "sistema", True, "informativo",
                        None, "sistema", None, None, "{}", None),
        )


class TestExpiracaoDaContaManual(ComServicoPay):
    """KAM-401: a transferencia e o numerario por pagar expiram; o que se declarou, nunca."""

    def setUp(self) -> None:
        super().setUp()
        self.manual = self.criar_conta(self.tenant, provider="manual", estado="ativo")
        self.por_metodo = {
            metodo: self.criar_cobranca(
                self.tenant, self.manual, provider="manual", metodo=metodo,
                order_id=self.criar_encomenda(self.tenant, total_minor=VALOR), amount_minor=VALOR,
            )
            for metodo in ("manual", "cod")
        }
        # Em `manual`: uma `cod` a espera ficava na base e travava o `downgrade` da `0117`.
        self.declarada = self.criar_cobranca(
            self.tenant, self.manual, provider="manual", metodo="manual", estado="pendente_confirmacao",
            order_id=self.criar_encomenda(self.tenant, total_minor=VALOR), amount_minor=VALOR,
        )
        self.limite = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30)

    def vencidas(self) -> set[str]:
        return {str(l[0]) for l in self.correr(MANUAIS_VENCIDAS, self.tenant, "manual", self.limite, 100)}

    def test_as_duas_expiram_e_a_declarada_fica(self) -> None:
        self.assertIn(self.tenant, {str(x[0]) for x in self.correr(LOJAS, "manual")}, "a porta devolve-a")
        self.assertEqual(self.vencidas(), set(self.por_metodo.values()))
        for metodo, cobranca in self.por_metodo.items():
            with self.subTest(metodo):
                (feito,) = self.correr(
                    APPEND, cobranca, "cobranca_expirada", self.manual, VALOR, "sistema", True, "informativo",
                    None, "sistema", None, None, "{}", None,
                )
                self.assertEqual(feito[3], "expirada")
        self.assertEqual(self.vencidas(), set())

    def test_a_que_a_loja_recusou_espera_um_dia(self) -> None:
        """A recusa devolve a transferencia a `emitida`: o minuto seguinte fechava quem ja pagou."""
        recusada = self.por_metodo["manual"]
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, "
            "canal_msg_id, criado_at) SELECT c.tenant_id, c.id, 'declaracao_cliente', o.contact_id, "
            "'wamid.paguei', now() - interval '23 hours' FROM platform.payment_charges c "
            "JOIN platform.orders_mirror o ON o.id = c.order_id WHERE c.id = %s RETURNING id",
            (recusada,),
        )
        (declaracao,) = self.semente.fetchone()
        self.assertEqual(self.vencidas(), {self.por_metodo["cod"]})
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = now() - interval '25 hours' WHERE id = %s",
            (declaracao,),
        )
        self.assertEqual(self.vencidas(), set(self.por_metodo.values()))

    def _a_caminho(self, cobranca: str) -> str:
        """A encomenda da cobranca, em numerario, com o estafeta a caminho."""
        self.semente.execute("SELECT order_id FROM platform.payment_charges WHERE id = %s", (cobranca,))
        (encomenda,) = self.semente.fetchone()
        self.semente.execute("UPDATE platform.orders_mirror SET meio_pagamento = 'numerario_entrega', entrega_modo = 'entrega' "
                             "WHERE id = %s", (encomenda,))
        # Nada disto fica: o recuo da 0134 (entrega), da 0120 e da 0114 recusa-se com estas linhas, e ha ensaios que recuam.
        self.addCleanup(self.semente.execute, "UPDATE platform.orders_mirror SET meio_pagamento = NULL WHERE id = %s", (encomenda,))
        for tabela in ("order_preparations", "order_delivery_log", "order_deliveries"):
            self.addCleanup(self.semente.execute, f"DELETE FROM platform.{tabela} WHERE order_id = %s", (encomenda,))
        # Numa so instrucao: a base exige o registo da transicao na mesma transaccao.
        self.semente.execute(
            "WITH o AS (UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1, "
            "  expira_at = now() + interval '1 day' WHERE id = %s RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
            "SELECT tenant_id, id, 'criada', 'aguarda_pagamento', 'ensaio', 'ops', 'ops-1', version FROM o", (encomenda,))
        self.semente.execute("INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
                             "VALUES (%s, %s, now(), 'loja', 'dono', 'dono-1')", (self.tenant, encomenda))
        self.semente.execute("UPDATE platform.order_preparations SET estado = 'pronta', version = 2 WHERE order_id = %s", (encomenda,))
        self.semente.execute("INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, prazo_at, actor_kind, actor_id) "
                             "VALUES (%s, %s, 'em_transito', now(), 'dono', 'dono-1')", (self.tenant, encomenda))
        return encomenda

    def _expirar(self, cobranca: str) -> list:
        return self.correr(
            APPEND, cobranca, "cobranca_expirada", self.manual, VALOR, "sistema", True, "informativo", None, "sistema",
            None, None, "{}", None)

    def test_paga_pela_referencia_antiga_a_que_ficou_com_uma_parte_expira_depois_de_entregue(self) -> None:
        """KAM-555: sem isto a entrega prendia-a para sempre, e a parte recebida nunca se devolvia."""
        encomenda = self.criar_encomenda(self.tenant, total_minor=VALOR)
        antiga = self.criar_cobranca(
            self.tenant, self.conta, order_id=encomenda, amount_minor=VALOR, referencia="100000055", estado="cancelada")
        cobranca = self.criar_cobranca(
            self.tenant, self.manual, provider="manual", metodo="cod", order_id=encomenda, amount_minor=VALOR, tentativa=2)
        self._a_caminho(cobranca)
        self.semente.execute("UPDATE platform.order_deliveries SET estado = 'entregue', recebido_por = 'cliente', version = 2 "
                             "WHERE order_id = %s", (encomenda,))
        self.assertNotIn(cobranca, self.vencidas(), "por pagar, a entrega prende-a")
        self.facto(antiga, "pagamento_confirmado", "hmac", "aceite", "rps:555")
        self.confirmar(self.app, self.tenant)
        self.assertIn(cobranca, self.vencidas())
        self.assertEqual(self._expirar(cobranca)[0][3], "expirada")

    def test_com_o_estafeta_a_caminho_o_pay_nao_expira_e_depois_da_falha_sim(self) -> None:
        """KAM-408: pelo papel do servico, que nao le a entrega. O gatilho dela corre na escrita dele."""
        cobranca = self.por_metodo["cod"]
        encomenda = self._a_caminho(cobranca)
        self.assertEqual(self.vencidas(), {self.por_metodo["manual"]})
        # A volta do servico leu-a antes de ela sair: a escrita recusa-se na mesma.
        self.app.execute("SAVEPOINT a_caminho")
        with self.assertRaisesRegex(Exception, "payment_charges_entrega_em_curso_ck"):
            self._expirar(cobranca)
        self.app.execute("ROLLBACK TO SAVEPOINT a_caminho")
        self.semente.execute("UPDATE platform.order_deliveries SET estado = 'falhada', motivo_falha = 'outro', version = 2 "
                             "WHERE order_id = %s", (encomenda,))
        self.assertNotIn(cobranca, self.vencidas(), "espera tres dias por um dia novo")
        self.semente.execute("ALTER TABLE platform.order_deliveries DISABLE TRIGGER order_deliveries_guardada")
        try:
            self.semente.execute("UPDATE platform.order_deliveries SET mudada_at = now() - interval '4 days' WHERE order_id = %s", (encomenda,))
        finally:
            self.semente.execute("ALTER TABLE platform.order_deliveries ENABLE ALWAYS TRIGGER order_deliveries_guardada")
        self.assertIn(cobranca, self.vencidas())
        self.assertEqual(self._expirar(cobranca)[0][3], "expirada")

    def test_a_declarada_sem_resposta_volta_e_ainda_tem_um_dia(self) -> None:
        """KAM-403: volta a por pagar uma vez, e a fase que isso grava adia a expiracao."""
        por_responder = lambda: [str(l[0]) for l in self.correr(POR_RESPONDER, self.tenant, "manual", 100)]  # noqa: E731
        self.semente.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, "
            "canal_msg_id, criado_at) SELECT c.tenant_id, c.id, 'declaracao_cliente', o.contact_id, "
            "'wamid.paguei', now() - interval '23 hours' FROM platform.payment_charges c "
            "JOIN platform.orders_mirror o ON o.id = c.order_id WHERE c.id = %s RETURNING id",
            (self.declarada,),
        )
        (declaracao,) = self.semente.fetchone()
        self.assertEqual(por_responder(), [])
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = now() - interval '25 hours' WHERE id = %s",
            (declaracao,),
        )
        self.assertEqual(por_responder(), [self.declarada])
        self.assertEqual([list(l) for l in self.correr(SEM_RESPOSTA, self.declarada)], [[True]])
        self.assertEqual(por_responder(), [])
        self.assertEqual([list(l) for l in self.correr(SEM_RESPOSTA, self.declarada)], [[False]])
        self.assertNotIn(self.declarada, self.vencidas())
        self.assertEqual([list(l) for l in self.correr(COM_RECEBIDO, self.declarada)], [[False]])


class TestLojaSoComContaSuspensa(ComServicoPay):
    """KAM-298 (opcao a do fundador, 2026-12-04): a loja cuja **unica** conta do
    facilitador esta `suspenso` entra na volta da expiracao, pela porta, e a
    cobranca vencida dela expira como as outras. **Os dois ensaios ficam
    vermelhos sobre a porta da `0097`**, que so devolvia as lojas com conta em
    `ativo` ou `teste_sandbox_ok`: os dois comecam pela porta.

    A volta e a do `expiracao.ts`, consulta a consulta: as lojas pela porta, as
    contas da loja, as vencidas, a releitura do estado e a escrita. A fila do
    facilitador (limpa, com um pagamento, ou sem resposta) esta no
    `services/pay/tests/expiracao.test.ts`, com uma base falsa.
    """

    def setUp(self) -> None:
        super().setUp()
        self.cobranca = str(uuid.uuid4())
        self.inserir(self.cobranca, "100000050")
        self.facto(self.cobranca, "referencia_emitida", "sistema", "informativo")
        self.validade = self.correr(POR_ID, self.cobranca)[0][4]
        # A unica conta da loja passa a suspensa depois de emitir (a conta
        # suspensa nao emite: o servico so cobra por uma conta que cobra), pelas
        # arestas do `estados.ts`: `teste_sandbox_ok -> ativo -> suspenso`. A
        # base nao as impoe; a semente segue-as na mesma.
        for estado in ("ativo", "suspenso"):
            self.semente.execute(
                "UPDATE platform.payment_accounts SET estado = %s WHERE id = %s", (estado, self.conta)
            )
        self.semente.execute(
            "SELECT estado FROM platform.payment_accounts WHERE tenant_id = %s AND provider = %s",
            (self.tenant, PROVIDER),
        )
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("suspenso",)], "a unica conta")
        self.limite = self.validade + datetime.timedelta(seconds=1)

    def test_entra_pela_porta_e_a_cobranca_vencida_expira(self) -> None:
        self.assertIn(self.tenant, {str(x[0]) for x in self.correr(LOJAS, PROVIDER)}, "a porta devolve-a")
        # O `conhecerLoja`: a conta suspensa le-se, com o estado da base.
        self.assertEqual([[str(c[0]), c[4]] for c in self.correr(CONTAS, self.tenant, PROVIDER)],
                         [[self.conta, "suspenso"]])
        (vencida,) = self.correr(VENCIDAS, self.tenant, PROVIDER, self.limite, 100)
        self.assertEqual((str(vencida[0]), str(vencida[1])), (self.cobranca, self.conta))
        (cobranca,) = self.correr(ESTADO_DA_COBRANCA, self.cobranca)
        self.assertEqual([cobranca[0], cobranca[1], str(cobranca[2]), cobranca[3]], ["emitida", VALOR, self.encomenda, False])
        (feito,) = self.facto(self.cobranca, "cobranca_expirada", "sistema", "informativo")
        self.assertEqual(feito[3], "expirada")
        self.assertEqual(self.envelopes("payment.expired"), [[PRODUTOR]])

    def test_o_pagamento_da_fila_ganha_e_a_expiracao_e_recusada(self) -> None:
        """O pagamento que a volta limpa traz da fila (4A do KAM-289) escreve-se
        aqui pela porta do *ledger*, como o *worker* o escreve, numa conta
        suspensa: a cobranca deixa de ser vencida, e a escrita da expiracao que
        vem a seguir e recusada pela porta. A volta em si (a leitura da fila)
        esta no `expiracao.test.ts`."""
        self.assertIn(self.tenant, {str(x[0]) for x in self.correr(LOJAS, PROVIDER)}, "a porta devolve-a")
        self.facto(self.cobranca, "pagamento_recebido", "hmac", "informativo", "rps:50")
        (feito,) = self.facto(self.cobranca, "pagamento_confirmado", "hmac", "aceite", "rps:50")
        self.assertEqual(feito[3], "paga")
        self.assertEqual(self.correr(VENCIDAS, self.tenant, PROVIDER, self.limite, 100), [])
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.app, APPEND.sql,
            APPEND.args(self.cobranca, "cobranca_expirada", self.conta, VALOR, "sistema", True, "informativo",
                        None, "sistema", None, None, "{}", None),
        )


class TestBarreira(ComServicoPay):
    """KAM-289 (2A): a cobranca e o cancelamento por prazo, com a mesma tranca, nas duas ordens.

    Duas ligacoes do `kamba_app`, cada uma com o seu contexto: a do servico (a
    `reservar` da emissao) e a do COM (o `cancelarSemReferencia`). O
    `lock_timeout` curto mostra que a segunda espera pela primeira; depois de a
    primeira confirmar, a segunda repete e decide com o que a primeira escreveu.
    """

    def setUp(self) -> None:
        super().setUp()
        self.validade = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)

    def ligacao_do_tenant(self):
        conexao = self.ligar("app")
        cursor = conexao.cursor()
        self.contexto(cursor, self.tenant)
        return conexao, cursor

    def trancar(self, cursor) -> None:
        cursor.execute(TRANCAR.sql, TRANCAR.args(self.encomenda))
        cursor.fetchall()

    def tranca_ocupada(self, cursor) -> None:
        """A tranca esta com a outra ligacao: com o `lock_timeout` curto, a espera da `55P03`."""
        cursor.execute("SET lock_timeout = '300ms'")
        self.assertErroSql(TRANCA_OCUPADA, cursor, TRANCAR.sql, TRANCAR.args(self.encomenda))

    def cancelar(self, cursor) -> None:
        """O que o `transition` do COM escreve: o CAS da encomenda e o registo, na mesma transaccao."""
        cursor.execute(
            "UPDATE platform.orders_mirror SET estado = 'cancelada', version = version + 1, "
            "       atualizado_at = now() "
            " WHERE tenant_id = %s AND id = %s AND estado = 'criada' RETURNING version",
            (self.tenant, self.encomenda),
        )
        (versao,) = cursor.fetchone()
        cursor.execute(
            "INSERT INTO platform.order_state_log "
            "       (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id) "
            "VALUES (%s, %s, 'criada', 'cancelada', %s, 'sem_referencia', NULL, 'sistema', 'sem_referencia')",
            (self.tenant, self.encomenda, versao),
        )

    def inserir_em(self, cursor, cobranca: str) -> None:
        self.correr(INSERIR, cobranca, self.tenant, self.encomenda, self.conta, PROVIDER, "100000050", VALOR,
                    self.validade, METODO, 1, cursor=cursor)

    def test_a_cobranca_primeiro_o_cancelamento_espera_e_ja_nao_cancela(self) -> None:
        pay, cp = self.ligacao_do_tenant()
        self.trancar(cp)
        cobranca = str(uuid.uuid4())
        self.inserir_em(cp, cobranca)

        com, cc = self.ligacao_do_tenant()
        self.tranca_ocupada(cc)
        com.rollback()
        pay.commit()

        self.contexto(cc, self.tenant)
        self.trancar(cc)
        self.assertEqual([str(l[0]) for l in self.correr(COBRANCA_EXISTE, self.tenant, self.encomenda, cursor=cc)],
                         [cobranca], "o COM ve a cobranca e nao cancela")
        com.rollback()

    def test_o_cancelamento_primeiro_a_cobranca_espera_e_nao_entra(self) -> None:
        com, cc = self.ligacao_do_tenant()
        self.trancar(cc)
        self.assertEqual(self.correr(COBRANCA_EXISTE, self.tenant, self.encomenda, cursor=cc), [])
        self.cancelar(cc)

        pay, cp = self.ligacao_do_tenant()
        self.tranca_ocupada(cp)
        pay.rollback()
        com.commit()

        self.contexto(cp, self.tenant)
        self.trancar(cp)
        self.inserir_em(cp, str(uuid.uuid4()))
        self.assertEqual(self.correr(DA_ENCOMENDA, self.encomenda, cursor=cp), [], "a cobranca nao entrou")
        (encomenda,) = self.correr(ENCOMENDA, self.encomenda, cursor=cp)
        self.assertEqual(encomenda[3], "cancelada", "e o servico le-o como recusa")
        pay.rollback()

    def test_a_instrucao_que_espera_pela_tranca_ve_o_cancelamento(self) -> None:
        """A espera a serio, e nao o `lock_timeout`: o servico bloqueia na tranca, o COM
        confirma, e o `INSERT` que vem a seguir a tranca ja ve a encomenda `cancelada`
        (READ COMMITTED: cada instrucao tem o seu instantaneo). Achado da revisao."""
        import threading

        com, cc = self.ligacao_do_tenant()
        self.trancar(cc)
        self.cancelar(cc)
        pay, cp = self.ligacao_do_tenant()
        resultado: dict = {}

        def servico() -> None:
            try:
                self.trancar(cp)  # espera aqui pelo COMMIT do COM
                resultado["inseridas"] = self.correr(
                    INSERIR, str(uuid.uuid4()), self.tenant, self.encomenda, self.conta, PROVIDER,
                    "100000051", VALOR, self.validade, METODO, 1, cursor=cp,
                )
                resultado["cobrancas"] = self.correr(DA_ENCOMENDA, self.encomenda, cursor=cp)
            except Exception as erro:  # noqa: BLE001 - devolve-se ao ensaio
                resultado["erro"] = erro

        fio = threading.Thread(target=servico)
        fio.start()
        fio.join(timeout=1.5)
        self.assertTrue(fio.is_alive(), "o servico devia estar a espera da tranca")
        com.commit()
        fio.join(timeout=30)
        self.assertFalse(fio.is_alive(), "o servico nao acordou depois do COMMIT do COM")
        self.assertNotIn("erro", resultado, resultado.get("erro"))
        self.assertEqual(resultado["cobrancas"], [], "a cobranca nao entrou")
        pay.rollback()

    def test_sem_a_tranca_as_duas_confirmavam(self) -> None:
        """O controlo: o *write skew* que a tranca fecha existe, e e por isso que ela esta la.

        Sem tranca, o COM le «sem cobranca» antes de o servico confirmar a dele, e
        cancela depois: as duas leituras foram verdadeiras no seu instante.
        """
        com, cc = self.ligacao_do_tenant()
        self.assertEqual(self.correr(COBRANCA_EXISTE, self.tenant, self.encomenda, cursor=cc), [])
        pay, cp = self.ligacao_do_tenant()
        self.inserir_em(cp, str(uuid.uuid4()))  # a encomenda ainda esta `criada`
        pay.commit()
        self.cancelar(cc)
        com.commit()
        (encomenda,) = self.consultar(
            "SELECT o.estado, count(c.id) FROM platform.orders_mirror o "
            "  LEFT JOIN platform.payment_charges c ON c.order_id = o.id "
            " WHERE o.id = %s GROUP BY o.estado",
            (self.encomenda,),
        )
        self.assertEqual(encomenda, ("cancelada", 1), "cancelada e com cobranca: o defeito sem a tranca")



class TestSemReferencia(ComServicoPay):
    """KAM-289 (2A): a leitura do cancelamento por prazo, como `kamba_batch`.

    Esta aqui e nao em `tests_encomendas` porque precisa de cobrancas, e as
    sementes delas (conta, nivel de confianca, a porta) sao desta suite. As
    sementes sao confirmadas (a `semente` e do administrador, em *autocommit*):
    a ligacao do lote nao veria o que outra ainda nao confirmou.
    """

    def ler(self, limite, papel: str = "batch") -> set[str]:
        cursor = self.ligar(papel).cursor()
        # O lote largo: a base da suite e partilhada pelos ensaios dela.
        cursor.execute(SEM_REFERENCIA.sql, SEM_REFERENCIA.args(limite, 100_000))
        return {str(l[0]) for l in cursor.fetchall()}

    def futuro(self):
        return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)

    def test_ve_a_criada_sem_cobranca_e_so_depois_do_prazo(self) -> None:
        self.assertIn(self.encomenda, self.ler(self.futuro()))
        passado = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        self.assertNotIn(self.encomenda, self.ler(passado))

    def test_a_que_tem_cobranca_nao_sai(self) -> None:
        com_cobranca = self.criar_encomenda(self.tenant)
        self.criar_cobranca(self.tenant, self.conta, order_id=com_cobranca)
        vistas = self.ler(self.futuro())
        self.assertNotIn(com_cobranca, vistas)
        self.assertIn(self.encomenda, vistas)

    def test_a_que_espera_pelo_dono_nao_sai(self) -> None:
        contacto = factories.contacto(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.orders_mirror "
            "(tenant_id, contact_id, intent_key, total_minor, lines_snapshot, confirmacao_dono) "
            "VALUES (%s, %s, %s, %s, '[]'::jsonb, 'pendente') RETURNING id",
            (self.tenant, contacto, f"intent-{uuid.uuid4().hex[:12]}", VALOR),
        )
        do_dono = str(self.semente.fetchone()[0])
        self.assertNotIn(do_dono, self.ler(self.futuro()))

    def test_atravessa_tenants_pelo_lote_e_nao_pela_app_sem_contexto(self) -> None:
        outro = self.criar_tenant()
        segunda = self.criar_encomenda(outro)
        self.assertLessEqual({self.encomenda, segunda}, self.ler(self.futuro()))
        self.assertEqual(self.ler(self.futuro(), "app"), set())


class TestManual(ComConfirmacaoManual):
    """KAM-318: a emissao manual do `pay` e a demo do KAM-108, pelos papeis de producao."""

    def setUp(self) -> None:
        super().setUp()
        self.pedido = self.criar_encomenda(self.tenant)
        self.pay = self.ligar("pay_encomendas").cursor()
        self.pay.execute("SET application_name TO 'pay'")
        self.pay.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        self.pay.fetchone()

    def sql(self, consulta: ConsultaDoTypeScript, *valores: object) -> list[list]:
        self.pay.execute(consulta.sql, consulta.args(*valores))
        return [list(x) for x in self.pay.fetchall()] if self.pay.description else []

    def test_o_tecto_manual_le_se_com_o_papel_do_servico(self) -> None:
        self.assertEqual(self.sql(TECTO_MANUAL, self.tenant), [[MANUAL_MAX]])
        # Sem a chave nos limites, `NULL`: o servico recusa (fechado).
        self.dar_limites(self.tenant, manual_max_minor=None)
        self.confirmar(self.pay, self.tenant)
        self.assertEqual(self.sql(TECTO_MANUAL, self.tenant), [[None]])

    def test_a_demo_do_kam_108_pelo_servico(self) -> None:
        (conta,) = self.sql(CONTA_DA_LOJA, self.tenant, "manual", ESTADOS_QUE_COBRAM)
        self.assertEqual(str(conta[0]), self.conta)
        cobranca = str(uuid.uuid4())
        validade = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
        self.sql(INSERIR, cobranca, self.tenant, self.pedido, self.conta, "manual", None, VALOR, validade, "manual", 1)
        (lida,) = self.sql(DA_ENCOMENDA, self.pedido)
        self.assertEqual((str(lida[0]), lida[3], lida[6]), (cobranca, None, "iniciada"))
        (feito,) = self.sql(APPEND, cobranca, "referencia_emitida", self.conta, VALOR, "sistema", True,
                            "informativo", None, "sistema", None, None, "{}", None)
        self.assertEqual(feito[3], "emitida")
        self.confirmar(self.pay, self.tenant)
        # O cliente declara pelo agente; o dono confirma pelo canal.
        self.assertEqual(self.declarar(cobranca, self.cliente, f"d:{uuid.uuid4().hex}")[2], "pendente_confirmacao")
        veredicto = self.confirmar_manual(cobranca, self.dono, f"c:{uuid.uuid4().hex}", VALOR)
        self.assertEqual((veredicto[2], veredicto[3]), ("paga", "confirma"))
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "SELECT envelope->'payload'->>'order_id' FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'payment.manual_confirmed'", (self.tenant,))
        self.assertEqual([str(x[0]) for x in self.semente.fetchall()], [self.pedido])
