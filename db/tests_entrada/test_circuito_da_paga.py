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

E, desde o KAM-289, o circuito da expiracao (decisoes 1A, 2A e 3A do fundador):

    a reserva da criacao vive 24 h 15 min a espera da referencia, e nao 2 min
    payment.expired no outbox -> fila -> consumidor.ts -> a reserva libertada, o
        stock de volta e `expirada`, na mesma transaccao; o order.expired publicado
    payment.confirmed tardio -> re-reserva e `paga` (regra 1 do `03` §6.6)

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

import ligacao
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


class ComLojaEEncomenda(ComConsumidorDePagamentos):
    """O `com` de pe, uma loja com stock, e as leituras da encomenda."""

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
        tenant = factories.tenant(self.cursor)
        factories.entitlement(
            self.cursor, tenant, modulo="pagamentos", limites={"manual_max_minor": TECTO}
        )
        factories.confianca(self.cursor, tenant, tecto=TECTO)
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
        if tipo == "payment.confirmed":
            self._provar(tenant, encomenda)
        self.cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, "
            "p_produtor => 'ensaio')",
            (tipo, tenant, encomenda, json.dumps({"order_id": encomenda, **payload})),
        )

    def _repeticoes(self) -> float:
        """Os eventos que o consumidor devolveu a fila, no `/metrics` dele."""
        with urllib.request.urlopen(f"http://127.0.0.1:{self.consumidor.porta}/metrics", timeout=10) as resposta:
            linhas = resposta.read().decode().splitlines()
        return sum(float(l.rsplit(" ", 1)[1]) for l in linhas if l.startswith("evt_retry_total"))

    def _provar(self, tenant: str, encomenda: str) -> None:
        """O `pagamento_confirmado` que o PAY escreve antes do evento (KAM-044), uma vez so."""
        self.cursor.execute("SELECT 1 FROM platform.payment_events WHERE order_id = %s AND tipo_evento = 'pagamento_confirmado'", (encomenda,))
        if not self.cursor.fetchall():
            factories.pagamento_confirmado(self.cursor, tenant, encomenda)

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
            " WHERE tenant_id = %s AND order_id = %s ORDER BY line_no, estado",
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

    def _nao_publicados(self, tenant: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND publicado_at IS NULL",
            (tenant,),
        )
        return int(self.cursor.fetchone()[0])

    def _referencia(self, tenant: str, encomenda: str, numero: str) -> None:
        self._emitir(tenant, encomenda, "payment.reference_issued", {
            "provider": "proxypay", "referencia": numero, "valor_minor": TOTAL, "currency": "AOA",
            "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 24 * 3600)),
        })
        self.assertTrue(
            esperar_por(lambda: self._estado(encomenda) == "aguarda_pagamento", PUBLICACAO),
            f"a referencia nao foi aplicada: {self._fotografia(tenant, encomenda)}{self._registos()}",
        )


class TestOCircuitoDaPaga(ComLojaEEncomenda):
    """Criterios 5 e 8 do KAM-279."""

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
            # O `stock.low` sai uma vez: a venda deixa tres unidades, abaixo do limiar (KAM-434).
            {"order.created": 1, "payment.reference_issued": 1, "payment.confirmed": 1, "order.paid": 1, "stock.low": 1},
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


    def test_a_cobranca_expirada_liberta_e_expira_e_o_tardio_paga(self) -> None:
        """KAM-289: o circuito da expiracao e do pagamento tardio, com os processos de producao.

        Corre vermelho com a encomenda deixada em `aguarda_pagamento`: o passo 3 espera
        pela `expirada`, e a reserva e o stock tem de ter voltado na mesma volta.
        """
        tenant, contacto = self._loja()

        # 1. A reserva da criacao espera pela referencia 24 h 15 min (2A), e nao 2 min.
        encomenda = self._criar_encomenda(tenant, contacto)
        self.cursor.execute(
            "SELECT extract(epoch FROM r.expira_at - o.criado_at) FROM platform.stock_reservations r "
            "  JOIN platform.orders_mirror o ON o.id = r.order_id WHERE r.order_id = %s",
            (encomenda,),
        )
        (segundos,) = self.cursor.fetchone()
        self.assertAlmostEqual(float(segundos), 24 * 3600 + 15 * 60, delta=60)

        # 2. A referencia emitida: `aguarda_pagamento`.
        self._emitir(tenant, encomenda, "payment.reference_issued", {
            "provider": "proxypay", "referencia": "000000289", "valor_minor": TOTAL, "currency": "AOA",
            "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 24 * 3600)),
        })
        self.assertTrue(
            esperar_por(lambda: self._estado(encomenda) == "aguarda_pagamento", PUBLICACAO),
            f"a referencia nao foi aplicada: {self._fotografia(tenant, encomenda)}{self._registos()}",
        )

        # 3. A cobranca expirada (o servico de pagamentos reconciliou antes de a escrever).
        self._emitir(tenant, encomenda, "payment.expired", {
            "provider": "proxypay", "referencia": "000000289",
            "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
        })
        self.exigir_publicado(tenant, "order.expired", "com:pagamentos")
        expirada = self._fotografia(tenant, encomenda)
        self.assertEqual(self._estado(encomenda), "expirada", expirada)
        self.assertEqual(expirada["reservas"], [("libertada", QTY, True)], expirada)
        self.assertEqual(expirada["stock"], (STOCK, 0), expirada)
        self.assertEqual(
            expirada["passos"][-1], ("aguarda_pagamento", "expirada", "payment.expired", "sistema"), expirada,
        )

        # 4. O pagamento tardio: re-reserva e paga, sem excepcao (ha stock).
        self._emitir(tenant, encomenda, "payment.confirmed", {
            "provider": "proxypay", "referencia": "000000289", "valor_minor": TOTAL, "currency": "AOA",
            "autenticacao": {"authn_method": "hmac", "authn_ok": True},
        })
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        fim = self._fotografia(tenant, encomenda)
        self.assertEqual(self._estado(encomenda), "paga", fim)
        # As duas reservas tem a mesma linha (a re-reserva, `0046`); a leitura ordena-as pelo estado.
        # A re-reserva do tardio (KAM-050) nasce sem `confirmada_at`: consome-se na mesma transaccao.
        self.assertEqual(fim["reservas"], [("consumida", QTY, False), ("libertada", QTY, True)], fim)
        self.assertEqual(fim["stock"], (STOCK - QTY, 0), fim)
        self.assertNotIn("order.exception", fim["eventos"], fim)
        self.assertEqual(fim["dlq"], 0, fim)

        # 5. A repeticao da expiracao nao liberta nem expira outra vez.
        self.cursor.execute(
            "UPDATE platform.events_outbox SET publicado_at = NULL, proxima_tentativa_at = now() "
            " WHERE tenant_id = %s AND tipo = 'payment.expired'",
            (tenant,),
        )
        self.assertTrue(
            esperar_por(lambda: self._nao_publicados(tenant) == 0, PUBLICACAO),
            f"o publicador nao republicou{self._registos()}",
        )
        time.sleep(PUBLICACAO / 4)
        self.assertEqual(self._fotografia(tenant, encomenda), fim)

    def _em_dois_pontos(self, tenant: str) -> None:
        """KAM-391: uma unidade em cada ponto, e a linha de `QTY` sai dos dois."""
        self.cursor.execute(
            "INSERT INTO platform.stock_points (tenant_id, nome, actor_type, actor_id) "
            "VALUES (%s, 'Loja', 'owner', 'dono-1'), (%s, 'Armazem', 'owner', 'dono-1')", (tenant, tenant))
        self.cursor.execute(
            "SELECT count(*) FROM (SELECT set_config('app.tenant_id', %s, false)) c, platform.stock_repartir(%s, "
            "ARRAY(SELECT id FROM platform.stock_points WHERE tenant_id = %s::uuid), '{1,1}'::bigint[])",
            (tenant, SKU, tenant))

    def _pagar_tarde(self, tenant: str, encomenda: str, referencia: str) -> dict:
        self._emitir(tenant, encomenda, "payment.confirmed", {
            "provider": "proxypay", "referencia": referencia, "valor_minor": TOTAL, "currency": "AOA",
            "autenticacao": {"authn_method": "hmac", "authn_ok": True},
        })
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        fim = self._fotografia(tenant, encomenda)
        self.assertEqual(self._estado(encomenda), "paga", fim)
        self.assertNotIn("order.exception", fim["eventos"], fim)
        self.assertEqual(sum(q for estado, q, _ in fim["reservas"] if estado == "consumida"), QTY, fim)
        self.assertEqual(fim["stock"], (0, 0), fim)
        return fim

    def test_o_tardio_de_uma_linha_em_dois_pontos_leva_a_linha_inteira(self) -> None:
        """KAM-391: so se voltava a reservar uma das partes, e as outras unidades pagas ficavam a venda."""
        tenant, contacto = self._loja()
        self._em_dois_pontos(tenant)
        encomenda = self._criar_encomenda(tenant, contacto)
        self.assertEqual(self._fotografia(tenant, encomenda)["reservas"], [("ativa", 1, False)] * 2)
        self._referencia(tenant, encomenda, "000000391")
        self._emitir(tenant, encomenda, "payment.expired", {
            "provider": "proxypay", "referencia": "000000391",
            "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
        })
        self.exigir_publicado(tenant, "order.expired", "com:pagamentos")
        self._pagar_tarde(tenant, encomenda, "000000391")

    def test_o_tardio_com_uma_so_parte_libertada_leva_a_linha_inteira(self) -> None:
        """KAM-391: o varrimento liberta reserva a reserva, e a outra parte ainda esta activa."""
        tenant, contacto = self._loja()
        self._em_dois_pontos(tenant)
        encomenda = self._criar_encomenda(tenant, contacto)
        self._referencia(tenant, encomenda, "000000392")
        self.cursor.execute(
            "WITH r AS (UPDATE platform.stock_reservations SET estado = 'libertada', motivo = 'expirada', "
            "  libertada_at = now(), version = version + 1 WHERE order_id = %s AND parte = 0 RETURNING tenant_id, sku, qty) "
            "UPDATE platform.offer_terms o SET stock_reservada = o.stock_reservada - r.qty "
            "  FROM r WHERE o.tenant_id = r.tenant_id AND o.sku = r.sku", (encomenda,))
        self.cursor.execute(
            "WITH o AS (UPDATE platform.orders_mirror SET estado = 'expirada', version = version + 1 "
            "  WHERE id = %s RETURNING tenant_id, id, version) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
            "SELECT tenant_id, id, 'aguarda_pagamento', 'expirada', 'ensaio', 'sistema', 'ensaio', version FROM o",
            (encomenda,))
        self._pagar_tarde(tenant, encomenda, "000000392")

    def test_um_pagamento_que_chega_antes_da_prova_volta_a_fila_e_passa_depois(self) -> None:
        """KAM-044: a `0221` recusa-o no COMMIT. O cliente ja pagou, e isso nao se pode perder."""
        tenant, contacto = self._loja()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._referencia(tenant, encomenda, "000000044")
        antes = self._repeticoes()
        self.cursor.execute(
            "SELECT platform.evt_emitir('payment.confirmed', 1::smallint, %s::uuid, 'order', %s, %s::jsonb, p_produtor => 'ensaio')",
            (tenant, encomenda, json.dumps({
                "order_id": encomenda, "provider": "proxypay", "referencia": "000000044", "valor_minor": TOTAL, "currency": "AOA",
                "autenticacao": {"authn_method": "hmac", "authn_ok": True}})))
        self.assertTrue(esperar_por(lambda: self._repeticoes() > antes, PUBLICACAO), f"nao voltou a fila{self._registos()}")
        recusado = self._fotografia(tenant, encomenda)
        self.assertEqual((self._estado(encomenda), recusado["stock"], recusado["dlq"]), ("aguarda_pagamento", (STOCK, QTY), 0), recusado)

        self._provar(tenant, encomenda)
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        fim = self._fotografia(tenant, encomenda)
        self.assertEqual((self._estado(encomenda), fim["stock"], fim["dlq"]), ("paga", (STOCK - QTY, 0), 0), fim)

    def test_o_tardio_espera_pela_encomenda_antes_de_prender_os_artigos(self) -> None:
        """KAM-501: o cancelamento e a expiracao prendem a encomenda e depois os artigos. Ao contrario, matavam-se."""
        tenant, contacto = self._loja()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._referencia(tenant, encomenda, "000000501")
        self.cursor.execute(
            "WITH r AS (UPDATE platform.stock_reservations SET estado = 'libertada', motivo = 'expirada', "
            "  libertada_at = now(), version = version + 1 WHERE order_id = %s RETURNING tenant_id, sku, qty) "
            "UPDATE platform.offer_terms o SET stock_reservada = o.stock_reservada - r.qty "
            "  FROM r WHERE o.tenant_id = r.tenant_id AND o.sku = r.sku", (encomenda,))
        self._provar(tenant, encomenda)  # antes da tranca, porque a cobranca aponta para a encomenda
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        outra.cursor().execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR UPDATE", (encomenda,))

        def a_espera() -> bool:
            self.cursor.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com:pagamentos' AND wait_event_type = 'Lock'")
            return self.cursor.fetchone()[0] > 0

        try:
            self._emitir(tenant, encomenda, "payment.confirmed", {
                "provider": "proxypay", "referencia": "000000501", "valor_minor": TOTAL, "currency": "AOA",
                "autenticacao": {"authn_method": "hmac", "authn_ok": True},
            })
            self.assertTrue(esperar_por(a_espera, PUBLICACAO), f"o pagamento nao ficou a espera{self._registos()}")
            self.cursor.execute(
                "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE SKIP LOCKED", (tenant, SKU))
            self.assertEqual(len(self.cursor.fetchall()), 1, "prendeu o artigo antes da encomenda")
        finally:
            outra.rollback()
        self.exigir_publicado(tenant, "order.paid", "com:pagamentos")
        self.assertEqual(self._fotografia(tenant, encomenda)["stock"], (STOCK - QTY, 0))

    def test_a_paragem_a_meio_nao_deixa_a_reserva_libertada_com_a_encomenda_por_expirar(self) -> None:
        """KAM-289, criterio 2: a libertacao e a transicao na mesma transaccao, contra a base.

        Um *trigger* de ensaio recusa a passagem desta encomenda a `expirada`, que
        e o passo **depois** da libertacao. A transaccao do consumo reverte inteira:
        a reserva continua activa e o stock no sitio. Tirado o *trigger*, a escada
        de retentativas do consumidor aplica o evento.
        """
        tenant, contacto = self._loja()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._referencia(tenant, encomenda, "000000290")
        antes = self._fotografia(tenant, encomenda)

        admin = ligacao.ligar("admin")
        admin.autocommit = True
        nome = f"kam289_paragem_{encomenda.replace('-', '')[:12]}"
        cursor = admin.cursor()
        cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN RAISE EXCEPTION 'paragem a meio (ensaio do KAM-289)'; END $$"
        )
        cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE UPDATE ON platform.orders_mirror FOR EACH ROW "
            f"WHEN (NEW.id = '{encomenda}'::uuid AND NEW.estado = 'expirada') "
            f"EXECUTE FUNCTION platform.{nome}()"
        )
        try:
            self._emitir(tenant, encomenda, "payment.expired", {
                "provider": "proxypay", "referencia": "000000290",
                "expira_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
            })
            self.assertTrue(
                esperar_por(lambda: self._nao_publicados(tenant) == 0, PUBLICACAO),
                f"o payment.expired nao saiu{self._registos()}",
            )
            # A primeira tentativa e a de 1 s: as duas primeiras ja falharam aqui.
            time.sleep(4)
            meio = self._fotografia(tenant, encomenda)
            self.assertEqual(self._estado(encomenda), "aguarda_pagamento", meio)
            self.assertEqual(meio["reservas"], antes["reservas"], meio)
            self.assertEqual(meio["stock"], antes["stock"], meio)
            self.assertNotIn("order.expired", meio["eventos"], meio)
        finally:
            cursor.execute(f"DROP TRIGGER {nome} ON platform.orders_mirror")
            cursor.execute(f"DROP FUNCTION platform.{nome}()")
            admin.close()

        # A retentativa seguinte (a dos 30 s) aplica-o, e uma so vez.
        self.assertTrue(
            esperar_por(lambda: self._estado(encomenda) == "expirada", 90),
            f"a retentativa nao aplicou: {self._fotografia(tenant, encomenda)}{self._registos()}",
        )
        fim = self._fotografia(tenant, encomenda)
        self.assertEqual(fim["reservas"], [("libertada", QTY, True)], fim)
        self.assertEqual(fim["stock"], (STOCK, 0), fim)
        self.assertEqual(fim["dlq"], 0, fim)

    def test_a_referencia_que_nasce_tarde_nao_perde_o_stock(self) -> None:
        """KAM-289, criterio 4: com o servico de pagamentos parado e depois de pe.

        O servico de pagamentos nao corre nesta suite: a encomenda fica `criada`. O
        varrimento de producao (`varrer_sem_referencia.ts`, o do `CronJob`) corre e
        nao a toca, porque ainda esta no prazo. A referencia chega depois (o servico
        «de pe»), e a encomenda passa a `aguarda_pagamento` com o stock guardado.
        """
        tenant, contacto = self._loja()
        encomenda = self._criar_encomenda(tenant, contacto)
        varrimento = node.lancar(
            "services/com",
            "src/orders/varrer_sem_referencia.ts",
            {
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
                "KAMBA_ENV": "dev",
            },
            "semref",
        )
        try:
            self.assertTrue(esperar_por(lambda: not varrimento.vivo(), ARRANQUE), varrimento.diagnostico())
            self.assertEqual(varrimento.popen.poll(), 0, varrimento.diagnostico())
        finally:
            varrimento.parar()
        depois_do_varrimento = self._fotografia(tenant, encomenda)
        self.assertEqual(self._estado(encomenda), "criada", depois_do_varrimento)
        self.assertEqual(depois_do_varrimento["reservas"], [("ativa", QTY, False)], depois_do_varrimento)
        self.assertEqual(depois_do_varrimento["stock"], (STOCK, QTY), depois_do_varrimento)

        self._referencia(tenant, encomenda, "000000291")
        fim = self._fotografia(tenant, encomenda)
        self.assertEqual(fim["reservas"], [("ativa", QTY, True)], fim)
        self.assertEqual(fim["stock"], (STOCK, QTY), fim)
