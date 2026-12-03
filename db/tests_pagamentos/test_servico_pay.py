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
```
"""

from __future__ import annotations

import datetime
import re
import uuid
from pathlib import Path

from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, VIOLACAO_DE_UNICIDADE, ConsultaDoTypeScript
from tests_pagamentos.base import VALOR, ComLedger

RAIZ = Path(__file__).resolve().parents[2]
SQL_DO_PAY = RAIZ / "services" / "pay" / "src" / "sql.ts"
RECONCILIACAO = RAIZ / "services" / "pay" / "src" / "reconciliacao.ts"
HOOKS = RAIZ / "packages" / "core-ts" / "src" / "pagamentos" / "hooks.ts"

PROVIDER = "proxypay_rps"
#: O `application_name` que o `server.ts` do `pay` poe nas ligacoes.
PRODUTOR = "pay"
ESTADOS_QUE_COBRAM = ["ativo", "teste_sandbox_ok"]


def _consulta(nome: str, ficheiro: Path = SQL_DO_PAY) -> ConsultaDoTypeScript:
    return ConsultaDoTypeScript(nome, ficheiro)


ENCOMENDA = _consulta("SQL_ENCOMENDA_A_COBRAR")
CONTA_DA_LOJA = _consulta("SQL_CONTA_DA_LOJA")
TECTO = _consulta("SQL_TECTO_DA_LOJA")
DA_ENCOMENDA = _consulta("SQL_COBRANCA_DA_ENCOMENDA")
POR_ID = _consulta("SQL_COBRANCA_POR_ID")
INSERIR = _consulta("SQL_INSERIR_COBRANCA")
POR_REFERENCIA = _consulta("SQL_COBRANCA_POR_REFERENCIA")
JA_REGISTADO = _consulta("SQL_JA_REGISTADO")
SEGREDOS = _consulta("SQL_SEGREDOS_DA_CONTA")
CONTAS = _consulta("SQL_CONTAS_DO_FACILITADOR", RECONCILIACAO)
LOJAS = _consulta("SQL_LOJAS_A_RECONCILIAR", RECONCILIACAO)
APPEND = _consulta("SQL_APPEND_PAYMENT_EVENT", HOOKS)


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

    def inserir(self, cobranca: str, referencia: str, valor: int = VALOR) -> None:
        validade = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
        self.correr(INSERIR, cobranca, self.tenant, self.encomenda, self.conta, PROVIDER, referencia, valor, validade)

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
        (conta,) = self.correr(CONTA_DA_LOJA, self.tenant, PROVIDER, ESTADOS_QUE_COBRAM)
        self.assertEqual((str(conta[0]), conta[1], conta[4]), (self.conta, "proxypay_api_key", "teste_sandbox_ok"))
        self.assertTrue(self.correr(TECTO, self.tenant)[0][0] >= VALOR)

        cobranca = str(uuid.uuid4())
        self.inserir(cobranca, "100000001")
        # Repetir o INSERT da mesma encomenda nao levanta: fica a primeira.
        self.inserir(str(uuid.uuid4()), "100000002")
        (lida,) = self.correr(DA_ENCOMENDA, self.encomenda)
        self.assertEqual((str(lida[0]), lida[2], lida[5]), (cobranca, "100000001", "iniciada"))
        self.assertEqual(len(self.correr(POR_ID, cobranca)), 1)

        (feito,) = self.facto(cobranca, "referencia_emitida", "sistema", "informativo")
        self.assertEqual(feito[3], "emitida")
        self.assertEqual(self.envelopes("payment.reference_issued"), [[PRODUTOR]])

    def test_acima_do_tecto_o_insert_e_recusado(self) -> None:
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.app, INSERIR.sql,
            INSERIR.args(str(uuid.uuid4()), self.tenant, self.encomenda, self.conta, PROVIDER, "100000003",
                         10**12, datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)),
        )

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


class TestCadeias(ComServicoPay):
    def test_cada_cadeia_do_pay_e_exercitada_aqui(self) -> None:
        """Nos dois sentidos: uma cadeia nova no `sql.ts` sem ensaio aqui avermelha."""
        texto = SQL_DO_PAY.read_text(encoding="utf-8")
        declaradas = set(re.findall(r'^  "(SQL_[A-Z_]+)",$', texto, re.M))
        exportadas = set(re.findall(r"^export const (SQL_[A-Z_]+) = `", texto, re.M))
        self.assertEqual(declaradas, exportadas)
        exercitadas = {c.nome for c in (ENCOMENDA, CONTA_DA_LOJA, TECTO, DA_ENCOMENDA, POR_ID, INSERIR,
                                        POR_REFERENCIA, JA_REGISTADO, SEGREDOS)}
        self.assertEqual(exercitadas, exportadas)
