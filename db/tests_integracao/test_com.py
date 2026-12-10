"""O COM como processo (`services/com/src/server.ts`) contra a base real.

O `tests_entrada` do gate 8 ja lanca este processo, mas para os criterios do
KAM-279 (o circuito da paga) e do screening: o 8 prova esses criterios, e tira-los
de la mudava o criterio de um gate que bloqueia. Aqui o COM entra na lista
uniforme do gate 5 com a ida mais barata pela API interna que le a base: o
`/internal/list-offers`, com o contexto do *tenant* posto pela ligacao
`kamba_app` (RLS `FORCE`).

A oferta semeia-se pelo administrador, como o comando da loja de `staging` a
escreve; uma lista vazia nao distinguia «leu a base» de «nao leu nada».
"""

from __future__ import annotations

import json
import secrets
import uuid

from tests import factories
from tests_entrada import node
from tests_integracao.base import (
    ComServico,
    chave_de_32,
    json_de,
    pedir,
    porta_livre,
    url_da_base,
)

CREDENCIAL = f"gate5-com-{secrets.token_hex(12)}"


class TestOComContraABase(ComServico):
    SERVICO = "com"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_ENV": "dev",
                "KAMBA_COM_DB_URL": url_da_base("app"),
                # `<kid>:<base64 de 32 octetos>`: o `lerSegredo` de `orders/intents.ts`
                # recusa o arranque com outra forma.
                "KAMBA_SECRET_SEGREDO_INTENTS": f"v1:{chave_de_32()}",
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL,
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "com",
            porta=cls.porta,
        )
        cls.processos.append(cls.com)
        cls.esperar_que_responda(cls.com, cls.porta)

    def _listar(self, tenant: str, credencial: str = CREDENCIAL) -> tuple[int, dict]:
        corpo = json.dumps(
            {"actor": {"kind": "agente", "id": "gate5"}, "trace_id": uuid.uuid4().hex}
        ).encode()
        codigo, resposta = pedir(
            "POST",
            self.porta,
            "/internal/list-offers",
            corpo=corpo,
            cabecalhos={
                "content-type": "application/json",
                "x-kamba-interno": credencial,
                "x-kamba-tenant": tenant,
            },
        )
        return codigo, json_de(resposta)

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_a_lista_de_ofertas_le_a_base_no_contexto_do_tenant(self) -> None:
        cursor = self.cursor()
        tenant = factories.tenant(cursor, medusa_merchant_id=f"mer-{uuid.uuid4().hex[:8]}")
        outro = factories.tenant(cursor, medusa_merchant_id=f"mer-{uuid.uuid4().hex[:8]}")
        sku = f"gate5-{secrets.token_hex(4)}"
        for dono in (tenant, outro):
            cursor.execute(
                "INSERT INTO platform.offer_terms "
                "       (tenant_id, sku, nome, preco_tipo, preco_minor, currency, "
                "        preco_atualizado_at, stock_modo, stock_quantidade, estado) "
                "VALUES (%s, %s, 'Produto de ensaio', 'fixo', 1000, 'AOA', now(), "
                "        'garantido', 3, 'publicado')",
                (dono, sku if dono == tenant else f"{sku}-outro"),
            )
        codigo, resposta = self._listar(tenant)
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        skus = sorted(item["sku"] for item in resposta["valor"]["itens"])
        # So a do tenant pedido. O que isto mede e o contexto posto pela ligacao:
        # com `FORCE` e sem contexto viriam zero linhas. A oferta do outro fica de
        # fora tambem pelo `WHERE tenant_id` da consulta, e por isso esta linha
        # nao prova a RLS por si — prova-a o `tests_ten` do gate 6.
        self.assertEqual(skus, [sku])

    def test_sem_a_credencial_interna_responde_401(self) -> None:
        codigo, _ = self._listar(str(uuid.uuid4()), credencial="errada")
        self.assertEqual(codigo, 401)
