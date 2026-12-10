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
"""

from __future__ import annotations

import secrets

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
