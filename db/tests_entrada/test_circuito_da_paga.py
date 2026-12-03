"""O circuito `criada -> aguarda_pagamento -> paga` com os processos de producao (KAM-279).

Os criterios 5 e 8 do KAM-279 pedem o circuito num PostgreSQL e numa fila reais,
uma linha no `order_state_log` por passo, um so `order.paid` com o `produtor`
preenchido, e que repetir cada evento nao acrescente transicao, reserva nem evento.
Aqui corre o caminho inteiro sem uma linha de codigo de ensaio no meio:

    POST /internal/propose-cart e /internal/create-order   (services/com/src/server.ts,
        com COM_RESERVA_NA_CRIACAO=1, como no compose de staging)
        -> encomenda `criada`, reserva provisoria e order.created, na mesma transaccao
    payment.reference_issued no outbox -> publicador.ts -> fila
        -> com/src/payments/consumidor.ts -> `aguarda_pagamento`, prazo da reserva
    payment.confirmed no outbox -> publicador.ts -> fila
        -> com/src/payments/consumidor.ts -> `paga`, reserva consumida, stock a descer,
           order.paid no outbox -> publicador.ts -> publicado

**Quem emite os dois `payment.*` e o ensaio, pelo `evt_emitir`**, como o
`test_produtor`: o servico de pagamentos (KAM-278) e quem os emite em `staging`, e o
ensaio com ele e o do KAM-281.

**A repeticao entra pelo caminho por onde uma repeticao real chega**: o publicador
republica o que tem `publicado_at` nulo, e o ensaio volta a pôr os tres eventos nesse
estado. Dentro da janela do `removeOnComplete` a fila absorve-a pelo `jobId`
(`packages/core-ts/src/eventos/filas_bullmq.ts`); fora dela quem a absorve e o
`events_consumed` do consumidor, medido nos ensaios dele (`services/com/tests/`,
`payments.referencia.test.ts` e `orders.pagamento_tardio.test.ts`). O que se mede aqui
e o efeito: nenhuma transicao, reserva nem evento a mais, e o stock no mesmo sitio.

Nada aqui e um dado real.
"""

from __future__ import annotations

import base64
import json
import secrets
import time
import urllib.error
import urllib.request
import uuid

from tests import factories
from tests_entrada import node
from tests_entrada.test_entrada import ARRANQUE, _sonda, esperar_por, porta_livre
from tests_entrada.test_produtor import PUBLICACAO, ComConsumidorDePagamentos

#: Geradas por corrida. Nunca um segredo real.
CREDENCIAL_DO_COM = f"ensaio-com-{secrets.token_hex(8)}"
SEGREDO_DE_INTENTS = f"v1:{base64.b64encode(secrets.token_bytes(32)).decode()}"

SKU = "ensaio-279"
PRECO = 150_000
QTY = 2
STOCK = 5
TOTAL = PRECO * QTY
#: O tecto manual do tenant, acima do total. Sem entitlement a criacao recusa.
TECTO = 10 * TOTAL


class TestOCircuitoDaPaga(ComConsumidorDePagamentos):
    """Criterios 5 e 8 do KAM-279."""

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.porta_do_com = porta_livre()
        com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                "KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO_DE_INTENTS,
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL_DO_COM,
                "COM_RESERVA_NA_CRIACAO": "1",
                "KAMBA_ENV": "dev",
                "PORT": str(cls.porta_do_com),
                "HOST": "127.0.0.1",
            },
            "com",
            porta=cls.porta_do_com,
        )
        cls.processos.append(com)
        if not esperar_por(lambda: _sonda(cls.porta_do_com), ARRANQUE):
            raise AssertionError(f"o com nao comecou a responder{com.diagnostico()}")

    # --------------------------------------------------------------- o COM

    def _com(self, rota: str, tenant: str, corpo: dict) -> tuple[int, dict]:
        dados = json.dumps({
            **corpo, "actor": {"kind": "agente", "id": "agr-ensaio"}, "trace_id": uuid.uuid4().hex,
        }).encode()
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{self.porta_do_com}{rota}",
            data=dados,
            method="POST",
            headers={
                "content-type": "application/json",
                "x-kamba-interno": CREDENCIAL_DO_COM,
                "x-kamba-tenant": tenant,
            },
        )
        try:
            with urllib.request.urlopen(pedido, timeout=30) as resposta:
                return resposta.status, json.loads(resposta.read())
        except urllib.error.HTTPError as erro:
            return erro.code, json.loads(erro.read() or b"{}")

    def _criar_encomenda(self, tenant: str, contacto: str) -> str:
        rascunho = {
            "contact_id": contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": [{"sku": SKU, "qty": QTY}],
        }
        codigo, proposta = self._com("/internal/propose-cart", tenant, rascunho)
        self.assertEqual(codigo, 200, proposta)
        self.assertEqual(int(proposta["valor"]["total_minor"]), TOTAL, proposta)
        codigo, criada = self._com(
            "/internal/create-order", tenant,
            {**rascunho, "cart_id": proposta["valor"]["cart_id"], "total_esperado_minor": str(TOTAL)},
        )
        self.assertEqual(codigo, 200, f"{criada}{self._registos()}")
        return str(criada["valor"]["orderId"])

    # ------------------------------------------------------------- sementes

    def _loja(self) -> tuple[str, str]:
        """Um tenant com o tecto, uma oferta `garantido` com stock e um contacto."""
        tenant = factories.tenant(self.cursor, medusa_merchant_id=f"mer-{uuid.uuid4().hex[:8]}")
        factories.entitlement(
            self.cursor, tenant, modulo="pagamentos", limites={"manual_max_minor": TECTO}
        )
        # A quantidade semeada como o comando da loja de `staging` a escreve (5A):
        # pelo administrador, e nunca pelo `kamba_app`.
        self.cursor.execute(
            "INSERT INTO platform.offer_terms "
            "       (tenant_id, sku, nome, preco_tipo, preco_minor, currency, preco_atualizado_at, "
            "        stock_modo, stock_quantidade, estado) "
            "VALUES (%s, %s, 'Produto de ensaio', 'fixo', %s, 'AOA', now(), 'garantido', %s, 'publicado')",
            (tenant, SKU, PRECO, STOCK),
        )
        return tenant, factories.contacto(self.cursor, tenant)

    def _emitir(self, tenant: str, encomenda: str, tipo: str, payload: dict) -> None:
        self.cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, "
            "p_produtor => 'ensaio')",
            (tipo, tenant, encomenda, json.dumps({"order_id": encomenda, **payload})),
        )

    # -------------------------------------------------------------- leituras

    def _estado(self, encomenda: str) -> str:
        self.cursor.execute("SELECT estado FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return str(self.cursor.fetchone()[0])

    def _fotografia(self, tenant: str, encomenda: str) -> dict:
        """O que a repeticao nao pode mudar."""
        c = self.cursor
        c.execute(
            "SELECT de, para, causa, actor_kind FROM platform.order_state_log "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY version",
            (tenant, encomenda),
        )
        passos = [tuple(linha) for linha in c.fetchall()]
        c.execute(
            "SELECT estado, qty, (confirmada_at IS NOT NULL) FROM platform.stock_reservations "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY line_no",
            (tenant, encomenda),
        )
        reservas = [tuple(linha) for linha in c.fetchall()]
        c.execute(
            "SELECT stock_quantidade, stock_reservada FROM platform.offer_terms "
            " WHERE tenant_id = %s AND sku = %s",
            (tenant, SKU),
        )
        stock = tuple(c.fetchone())
        c.execute(
            "SELECT tipo, count(*) FROM platform.events_outbox WHERE tenant_id = %s GROUP BY tipo",
            (tenant,),
        )
        eventos = dict(c.fetchall())
        c.execute("SELECT count(*) FROM platform.events_dlq WHERE tenant_id = %s", (tenant,))
        dlq = int(c.fetchone()[0])
        return {"passos": passos, "reservas": reservas, "stock": stock, "eventos": eventos, "dlq": dlq}

    def _consumidos(self, tenant: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_consumed WHERE tenant_id = %s AND consumer = %s",
            (tenant, "com-pagamentos"),
        )
        return int(self.cursor.fetchone()[0])

    # ---------------------------------------------------------------- o ensaio

    def test_da_encomenda_a_paga_e_a_repeticao_nao_muda_nada(self) -> None:
        tenant, contacto = self._loja()

        # 1. Criada pelo COM, com a reserva provisoria na mesma transaccao (2A).
        encomenda = self._criar_encomenda(tenant, contacto)
        self.assertEqual(self._estado(encomenda), "criada")
        inicio = self._fotografia(tenant, encomenda)
        self.assertEqual(inicio["reservas"], [("ativa", QTY, False)], inicio)
        self.assertEqual(inicio["stock"], (STOCK, QTY), inicio)

        # 2. A referencia emitida leva-a a `aguarda_pagamento` (1A).
        self._emitir(tenant, encomenda, "payment.reference_issued", {
            "provider": "proxypay", "referencia": "000000279", "valor_minor": TOTAL, "currency": "AOA",
            "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 48 * 3600)),
        })
        self.assertTrue(
            esperar_por(lambda: self._estado(encomenda) == "aguarda_pagamento", PUBLICACAO),
            f"a referencia nao foi aplicada: {self._fotografia(tenant, encomenda)}{self._registos()}",
        )

        # 3. O pagamento confirmado leva-a a `paga`, e o order.paid sai publicado.
        self._emitir(tenant, encomenda, "payment.confirmed", {
            "provider": "proxypay", "referencia": "000000279", "valor_minor": TOTAL, "currency": "AOA",
            "autenticacao": {"authn_method": "hmac", "authn_ok": True},
        })
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        self.assertEqual(self._estado(encomenda), "paga")

        fim = self._fotografia(tenant, encomenda)
        self.assertEqual(
            fim["passos"],
            [
                ("criada", "aguarda_pagamento", "payment.reference_issued", "sistema"),
                ("aguarda_pagamento", "paga", "payment.confirmed", "sistema"),
            ],
            fim,
        )
        self.assertEqual(fim["reservas"], [("consumida", QTY, True)], fim)
        # O disponivel desce uma vez: a quantidade e os reservados, do mesmo numero (6B).
        self.assertEqual(fim["stock"], (STOCK - QTY, 0), fim)
        self.assertEqual(
            fim["eventos"],
            {"order.created": 1, "payment.reference_issued": 1, "payment.confirmed": 1, "order.paid": 1},
            fim,
        )
        self.assertEqual(fim["dlq"], 0, fim)
        consumidos = self._consumidos(tenant)
        self.assertEqual(consumidos, 2)

        # 4. A repeticao: os tres eventos voltam a publicar-se.
        self.cursor.execute(
            "UPDATE platform.events_outbox SET publicado_at = NULL, proxima_tentativa_at = now() "
            " WHERE tenant_id = %s",
            (tenant,),
        )
        self.assertTrue(
            esperar_por(lambda: self._nao_publicados(tenant) == 0, PUBLICACAO),
            f"o publicador nao republicou{self._registos()}",
        )
        # O consumidor nao tem marca para «nao fiz nada»: espera-se a janela do consumo.
        time.sleep(PUBLICACAO / 4)
        self.assertEqual(self._fotografia(tenant, encomenda), fim)
        self.assertEqual(self._consumidos(tenant), consumidos)

    def _nao_publicados(self, tenant: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND publicado_at IS NULL",
            (tenant,),
        )
        return int(self.cursor.fetchone()[0])
