"""O PAY como processo (`services/pay/src/server.ts`) contra a base real.

Nenhum outro ensaio lanca este processo: o `tests_pagamentos` do gate 8 prova o
SQL e os papeis por ligacao directa. Aqui prova-se que o processo de producao,
com as duas ligacoes do compose de `staging` (`kamba_pay_encomendas` e
`kamba_pay_hooks`), arranca e grava pela sua superficie.

A ida escolhida e a mais barata que escreve na base sem semente nenhuma: um
*callback* com um *token* que nao existe. O `atenderCallback` resolve-o pela
funcao `platform.resolve_webhook_token`, **grava** a entrega na
`payment_callbacks_inbox` com o estado `token_desconhecido` e so depois responde
404 (`packages/core-ts/src/pagamentos/hooks.ts`). Um 404 sem a linha seria um
servico que responde sem ter falado com a base.

A segunda classe liga o adaptador do ProxyPay (KAM-463), que nenhum ambiente tem
ligado: sem ela, a ligacao do contador das recusas so se via em producao.
"""

from __future__ import annotations

import concurrent.futures
import re
import secrets
import time
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_integracao.base import ComServico, pedir, porta_livre, url_da_base


class TestOPayContraABase(ComServico):
    SERVICO = "pay"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.pay = node.lancar(
            "services/pay",
            "src/server.ts",
            {
                "KAMBA_ENV": "dev",
                "KAMBA_PAY_DB_URL": url_da_base("pay_encomendas"),
                "KAMBA_PAY_HOOKS_DB_URL": url_da_base("pay_hooks"),
                # Dita, e nao herdada: o `gate_bd` exporta a URL de dentro da
                # rede, que com `node` no anfitriao nao resolve, e o consumidor
                # do PAY ficava cego com o `/healthz` verde.
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "pay",
            porta=cls.porta,
        )
        cls.processos.append(cls.pay)
        cls.esperar_que_responda(cls.pay, cls.porta)

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_um_token_desconhecido_grava_na_inbox_e_responde_404(self) -> None:
        token = secrets.token_urlsafe(24)
        marca = f"gate5-{secrets.token_hex(8)}".encode()
        codigo, _ = pedir(
            "POST",
            self.porta,
            f"/hooks/pay/proxypay/{token}",
            corpo=b'{"ensaio":"' + marca + b'"}',
            cabecalhos={"content-type": "application/json"},
        )
        self.assertEqual(codigo, 404, self.pay.diagnostico())
        cursor = self.cursor()
        cursor.execute(
            "SELECT estado, account_id FROM platform.payment_callbacks_inbox "
            " WHERE position(%s IN body) > 0",
            (marca,),
        )
        self.assertEqual(
            [tuple(linha) for linha in cursor.fetchall()],
            [("token_desconhecido", None)],
            "o 404 saiu sem a entrega gravada pela ligacao dos hooks",
        )


class TestORecusadoConta(ComServico):
    """Um aviso com a assinatura errada, ate ao `/metrics` do processo (KAM-463)."""

    SERVICO = "pay"

    @classmethod
    def arrancar(cls) -> None:
        cursor = cls.admin.cursor()
        tenant = factories.tenant(cursor)
        cls.token = secrets.token_urlsafe(32)
        cls.conta = str(uuid.uuid4())
        cursor.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, "
            " credenciais_ref, entidade, webhook_token, liquidacao_destino, estado) "
            "VALUES (%s, 'pme', %s, 'proxypay_rps', 'proxypay_api_key', '00123', %s, "
            " 'conta_pme_fora_plataforma', 'teste_sandbox_ok')",
            (cls.conta, tenant, cls.token),
        )
        cls.porta = porta_livre()
        cls.pay = node.lancar(
            "services/pay",
            "src/server.ts",
            {
                # As flags so ligam em `staging`. A base do facilitador nao responde: a
                # verificacao da assinatura e local, e a volta so corre ao fim de 5 min.
                "KAMBA_ENV": "staging",
                "KAMBA_PAY_PROXYPAY_ENABLED": "true",
                "KAMBA_PAY_PROXYPAY_BASE": "http://127.0.0.1:9",
                "KAMBA_PAY_CONFORMIDADE": "proxypay_rps",
                "KAMBA_SECRET_PROXYPAY_API_KEY": secrets.token_hex(16),
                "KAMBA_PAY_DB_URL": url_da_base("pay_encomendas"),
                "KAMBA_PAY_HOOKS_DB_URL": url_da_base("pay_hooks"),
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "pay-recusa",
            porta=cls.porta,
        )
        cls.processos.append(cls.pay)
        cls.esperar_que_responda(cls.pay, cls.porta)

    def _contador(self, nome: str) -> int:
        _, corpo = pedir("GET", self.porta, "/metrics")
        achado = re.search(rf"^{nome} (\d+)$", corpo.decode(), re.MULTILINE)
        self.assertIsNotNone(achado, f"o /metrics nao serve {nome}")
        return int(achado.group(1))

    def test_a_assinatura_errada_responde_401_e_o_contador_sobe_um(self) -> None:
        self.assertRegistou(self.pay, "service_started")
        self.assertEqual(self._contador("pay_callback_rejeitado_total"), 0)
        marca = f"kam463-{secrets.token_hex(8)}".encode()
        codigo, _ = pedir(
            "POST",
            self.porta,
            f"/hooks/pay/proxypay_rps/{self.token}",
            corpo=b'{"ensaio":"' + marca + b'"}',
            cabecalhos={"content-type": "application/json", "x-signature": "0" * 64},
        )
        self.assertEqual(codigo, 401, self.pay.diagnostico())
        self.assertEqual(self._contador("pay_callback_rejeitado_total"), 1)
        self.assertEqual(self._contador("pay_reconciliacao_falhada_total"), 0)
        self.assertEqual(self._contador("pay_reconciliacao_recuperado_total"), 0)
        cursor = self.cursor()
        cursor.execute(
            "SELECT i.estado, i.authn_ok, "
            "       (SELECT count(*) FROM platform.payment_events e WHERE e.account_id = i.account_id) "
            "  FROM platform.payment_callbacks_inbox i WHERE position(%s IN i.body) > 0",
            (marca,),
        )
        self.assertEqual([tuple(linha) for linha in cursor.fetchall()], [("hmac_invalido", False, 0)])

    def _avisar(self, marca: bytes, token: str) -> int:
        codigo, _ = pedir(
            "POST", self.porta, f"/hooks/pay/proxypay_rps/{token}", corpo=b'{"ensaio":"' + marca + b'"}',
            cabecalhos={"content-type": "application/json", "x-signature": "0" * 64},
        )
        return codigo

    def _guardados(self, marca: bytes) -> int:
        cursor = self.cursor()
        cursor.execute("SELECT count(*) FROM platform.payment_callbacks_inbox WHERE position(%s IN body) > 0", (marca,))
        return int(cursor.fetchone()[0])

    def test_com_a_conta_presa_o_aviso_volta_e_as_outras_lojas_sao_servidas(self) -> None:
        """KAM-539: mais avisos presos do que ligacoes. 503 faz o facilitador repetir, e 2xx seria um aviso perdido."""
        marca, outra = (f"kam539-{secrets.token_hex(8)}".encode() for _ in range(2))
        presa = ligacao.ligar("admin")
        self.addCleanup(presa.close)
        presa.cursor().execute("SELECT 1 FROM platform.payment_accounts WHERE id = %s FOR UPDATE", (self.conta,))
        with concurrent.futures.ThreadPoolExecutor(20) as fios:
            presos = [fios.submit(self._avisar, marca, self.token) for _ in range(15)]
            time.sleep(1)
            inicio = time.monotonic()
            self.assertEqual(self._avisar(outra, secrets.token_urlsafe(24)), 404, self.pay.diagnostico())
            self.assertLess(time.monotonic() - inicio, 5)
            self.assertEqual({p.result(timeout=20) for p in presos}, {503}, self.pay.diagnostico())
        self.assertIn("base_ocupada", {str(linha.get("error_code")).split(":")[0] for linha in self.pay.linhas()})
        self.assertEqual((self._guardados(marca), self._guardados(outra)), (0, 1))
        presa.rollback()
        self.assertEqual(self._avisar(marca, self.token), 401)
        self.assertEqual(self._guardados(marca), 1)
