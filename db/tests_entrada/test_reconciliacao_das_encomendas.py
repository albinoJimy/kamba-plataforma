"""A reconciliacao das encomendas com o stock (KAM-044, criterio 7): o *job* de producao contra a base.

As regras sozinhas estao em `services/com/tests/orders.modulo.test.ts`. Aqui cada divergencia semeia-se como ela apareceria
(uma metade escrita e a outra nao), corre-se o `varrer_reconciliacao.ts` e le-se o que ficou.
"""

from __future__ import annotations

import json
import time

from tests_encomendas.base import CAUSA_PROVIDER, LINHAS, TOTAL
from tests_encomendas.test_reservas import ComReservas
from tests_entrada import node


class TestReconciliacaoDasEncomendas(ComReservas):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()

    # ------------------------------------------------------------- sementes

    def pedido(self, sku: str, estado: str = "aguarda_pagamento", *, stock: int = 10, reservar: int | None = 1, **campos) -> str:
        """Uma encomenda de uma unidade do seu artigo, com o stock guardado como a saga o deixa. `reservar=None` nao guarda."""
        self.criar_oferta(self.tenant, sku, quantidade=stock)
        encomenda = self.criar_encomenda(self.tenant, linhas=[{**LINHAS[0], "sku": sku}], **campos)
        if reservar is not None:
            self.reservar(encomenda, sku, reservar)
        self.levar_a(self.tenant, encomenda, estado)
        return encomenda

    def reservar(self, encomenda: str, sku: str, qty: int, cursor=None) -> None:
        cursor = cursor or self.semente
        cursor.execute("UPDATE platform.offer_terms SET stock_reservada = stock_reservada + %s WHERE tenant_id = %s AND sku = %s",
                       (qty, self.tenant, sku))
        cursor.execute(
            "INSERT INTO platform.stock_reservations (tenant_id, order_id, line_no, sku, qty, expira_at) "
            "VALUES (%s, %s, 0, %s, %s, now() + interval '2 hours')", (self.tenant, encomenda, sku, qty))

    # ------------------------------------------------------------- correr e ler

    def lancar(self, **ambiente: str):
        processo = node.lancar(
            "services/com", "src/orders/varrer_reconciliacao.ts",
            {"KAMBA_ENV": "dev", "KAMBA_RECONCILIACAO_DAS_ENCOMENDAS": "ligada", "KAMBA_COM_DB_URL": node.url_da_base("app"),
             "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"), **ambiente}, "reconciliacao")
        self.addCleanup(lambda: processo.parar() if processo.vivo() else None)
        return processo

    def job(self, **ambiente: str) -> str:
        return self.acabar(self.lancar(**ambiente))

    def acabar(self, processo) -> str:
        self.assertEqual(processo.popen.wait(timeout=90), 0, processo.diagnostico())
        return processo.parar()

    def reservas(self, encomenda: str) -> list[tuple]:
        self.semente.execute("SELECT estado, motivo, qty FROM platform.stock_reservations WHERE order_id = %s ORDER BY criado_at, estado",
                             (encomenda,))
        return [tuple(l) for l in self.semente.fetchall()]

    def divergencias(self, estado: str = "aberta") -> list[tuple[str, str, str | None]]:
        self.semente.execute(
            "SELECT tipo, detalhe->>'sentido', order_id::text FROM platform.order_reconciliation_issues "
            " WHERE tenant_id = %s AND estado = %s ORDER BY 1, 2, 3", (self.tenant, estado))
        return [tuple(l) for l in self.semente.fetchall()]

    def idade(self) -> float:
        """O que o `onboarding-lote` expoe ao alerta, com o papel dele e o codigo dele."""
        guiao = (
            "import pg from 'pg'; const { DIVERGENCIAS_ABERTAS: m } = await import(process.cwd() + '/src/lote/retidos.ts');"
            "const c = new pg.Client({ connectionString: process.env.BASE }); await c.connect();"
            "await m.ler(c, { error: (e) => { throw new Error(JSON.stringify(e)); } });"
            "console.log(m.exposicao()); await c.end();"
        )
        dito = self.acabar(node.lancar("services/onboarding-web", "--input-type=module", {"BASE": node.url_da_base("batch")}, "idade",
                                       argumentos=("-e", guiao)))
        return next(float(l.split()[1]) for l in dito.splitlines() if l.startswith("com_divergencias"))

    # ------------------------------------------------------------- os ensaios

    def test_corrige_o_que_tem_um_lado_certo(self) -> None:
        certa = self.pedido("certa")
        cancelada, expirada = self.pedido("cancelada", "cancelada"), self.pedido("expirada", "expirada")
        paga = self.pedido("paga", "paga")
        sem = self.pedido("sem", reservar=None)
        trocada = self.pedido("trocada", reservar=3)
        self.criar_oferta(self.tenant, "contador", quantidade=9)
        self.semente.execute("UPDATE platform.offer_terms SET stock_reservada = 4 WHERE tenant_id = %s AND sku = 'contador'",
                             (self.tenant,))
        antes = {o: self.estado_de(o) for o in (certa, cancelada, expirada, paga, sem, trocada)}
        # Sem o interruptor, nada se le nem escreve: nem as cadeias da base se pedem.
        self.assertIn("reconciliacao_desligada", self.job(KAMBA_RECONCILIACAO_DAS_ENCOMENDAS="1", KAMBA_COM_DB_URL=""))
        self.assertEqual(self.divergencias(), [])

        self.job()
        self.assertEqual(self.divergencias(), [])
        self.assertEqual(self.divergencias("resolvida"), sorted([
            ("divergencia_de_linhas", "reservas", trocada),
            ("reserva_sem_encomenda", "contador", None),
            ("reserva_sem_encomenda", "estado_sem_reserva", sem),
            *(("reserva_sem_encomenda", "reserva_sem_estado", o) for o in (cancelada, expirada, paga)),
        ], key=lambda d: (d[0], d[1], d[2] or "")))
        self.assertEqual(self.reservas(certa), [("ativa", None, 1)])
        self.assertEqual(self.reservas(cancelada), [("libertada", "cancelada", 1)])
        self.assertEqual(self.reservas(expirada), [("libertada", "expirada", 1)])
        self.assertEqual(self.reservas(paga), [("consumida", None, 1)])
        self.assertEqual(self.reservas(sem), [("ativa", None, 1)])
        self.assertEqual(self.reservas(trocada), [("libertada", "expirada", 3), ("ativa", None, 1)])
        self.assertEqual({s: self.stock_de(self.tenant, s) for s in ("certa", "cancelada", "expirada", "paga", "sem", "trocada", "contador")}, {
            "certa": (10, 1), "cancelada": (10, 0), "expirada": (10, 0), "paga": (9, 0), "sem": (10, 1), "trocada": (10, 1),
            "contador": (9, 0)})
        self.assertEqual({o: self.estado_de(o) for o in antes}, antes)  # nunca mexe no estado
        # A que se refez fica com o prazo da cobranca, confirmado; a que foi trocada, com o que ja tinha.
        self.semente.execute(
            "SELECT o.id::text, r.confirmada_at IS NOT NULL, r.expira_at >= o.expira_at, r.expira_at > now() + interval '119 minutes' "
            "  FROM platform.stock_reservations r JOIN platform.orders_mirror o ON o.id = r.order_id "
            " WHERE r.estado = 'ativa' AND o.id IN (%s, %s)", (sem, trocada))
        lidas = {l[0]: tuple(l[1:]) for l in self.semente.fetchall()}
        self.assertEqual(lidas[sem][:2], (True, True))
        self.assertEqual((lidas[trocada][0], lidas[trocada][2]), (True, True))

        self.job()
        self.assertEqual((len(self.divergencias("resolvida")), self.divergencias()), (6, []))

    def test_o_que_nao_se_corrige_fica_aberto_uma_vez_e_fecha_quando_passa(self) -> None:
        esgotada = self.pedido("esgotada", stock=0, reservar=None)
        total = self.pedido("total", total=TOTAL + 1)
        estado = self.pedido("estado")
        self.semente.execute(
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind, actor_id) "
            "SELECT tenant_id, id, estado, 'cancelada', version + 1, 'ensaio', 'ops', 'x' FROM platform.orders_mirror WHERE id = %s",
            (estado,))
        esperadas = [("divergencia_de_linhas", "total", total), ("estado_divergente", "registo", estado),
                     ("reserva_sem_encomenda", "estado_sem_reserva", esgotada)]
        registo = self.job()
        self.assertEqual(self.divergencias(), esperadas)
        self.assertIn("reconciliacao_reserva_sem_encomenda_por_corrigir", registo)
        self.semente.execute("SELECT id, aberta_at, detalhe FROM platform.order_reconciliation_issues WHERE tenant_id = %s ORDER BY id", (self.tenant,))
        primeiras = [tuple(l) for l in self.semente.fetchall()]
        for (_, _, detalhe) in primeiras:
            detalhe = detalhe if isinstance(detalhe, dict) else json.loads(detalhe)
            self.assertEqual(detalhe["causa"], "reconciliacao")
        self.job()
        # A mesma linha, com a mesma idade: e ela que o alerta le.
        self.semente.execute("SELECT id, aberta_at, detalhe FROM platform.order_reconciliation_issues WHERE tenant_id = %s ORDER BY id", (self.tenant,))
        self.assertEqual([tuple(l) for l in self.semente.fetchall()], primeiras)
        self.assertEqual(self.reservas(esgotada), [])
        # O alerta le a mais antiga, e so das lojas que a volta visita.
        self.semente.execute("UPDATE platform.order_reconciliation_issues SET aberta_at = now() - interval '900 days' WHERE order_id = %s", (total,))
        self.assertGreater(self.idade(), 899 * 86400)
        self.semente.execute("UPDATE platform.tenants SET deleted_at = now() WHERE id = %s", (self.tenant,))
        self.assertLess(self.idade(), 899 * 86400)
        self.semente.execute("UPDATE platform.tenants SET deleted_at = NULL WHERE id = %s", (self.tenant,))

        # Chega stock, e a volta seguinte corrige-a. O total e imutavel: uma pessoa cancela a encomenda, e a volta fecha-a.
        self.semente.execute("UPDATE platform.offer_terms SET stock_quantidade = 2 WHERE tenant_id = %s AND sku = 'esgotada'", (self.tenant,))
        self.transitar(self.tenant, total, "aguarda_pagamento", "cancelada", 2, "cliente_cancela")
        self.job()
        self.assertEqual(self.divergencias(), [esperadas[1]])
        self.assertEqual(self.reservas(esgotada), [("ativa", None, 1)])
        self.assertEqual(self.reservas(total), [("libertada", "cancelada", 1)])

    def _a_espera(self, processo) -> None:
        """Ate a volta estar parada numa tranca."""
        fim = time.monotonic() + 60
        while time.monotonic() < fim:
            self.semente.execute("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                 "   AND application_name = 'com:reconciliacao_de_encomendas'")
            if self.semente.fetchone()[0] > 0:
                return
            time.sleep(0.1)
        self.fail(f"a volta nao esperou pela tranca\n{processo.diagnostico()}")

    def test_quem_resolve_a_encomenda_entretanto_ganha(self) -> None:
        """A fotografia ve a reserva por libertar; quando a volta chega a encomenda, ja se libertou."""
        encomenda = self.pedido("corrida", "cancelada")
        self.ensaio.execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR UPDATE", (encomenda,))
        processo = self.lancar()
        self._a_espera(processo)
        self.ensaio.execute("UPDATE platform.stock_reservations SET estado = 'libertada', motivo = 'cancelada', libertada_at = now(), "
                            " version = version + 1 WHERE order_id = %s", (encomenda,))
        self.ensaio.execute("UPDATE platform.offer_terms SET stock_reservada = stock_reservada - 1 WHERE tenant_id = %s AND sku = 'corrida'",
                            (self.tenant,))
        self._ensaio.commit()
        self.assertIn("reconciliacao_reserva_sem_encomenda_desapareceu", self.acabar(processo))
        self.assertEqual((self.stock_de(self.tenant, "corrida"), self.divergencias()), ((10, 0), []))

    def test_o_pagamento_que_entra_entretanto_consome_em_vez_de_refazer(self) -> None:
        """A foto ve reservas trocadas numa encomenda por pagar. O pagamento entra, e refazer punha a venda o que se pagou."""
        encomenda = self.pedido("paga-entretanto", reservar=2)
        evento = self.registar_consumo(self.tenant, encomenda)
        self.ensaio.execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR UPDATE", (encomenda,))
        processo = self.lancar()
        self._a_espera(processo)
        self.transitar(self.tenant, encomenda, "aguarda_pagamento", "paga", 2, CAUSA_PROVIDER, evento_id=evento, cursor=self.ensaio)
        self._ensaio.commit()
        self.acabar(processo)
        self.assertEqual(self.reservas(encomenda), [("ativa", None, 2)])  # a divergencia que se ia corrigir ja nao e aquela
        self.job()
        self.assertEqual((self.reservas(encomenda), self.divergencias()), ([("consumida", None, 2)], []))

    def test_o_contador_acerta_se_com_a_reserva_que_entrava(self) -> None:
        """Quem reserva tranca a oferta: a soma le-se depois dela, senao perdia a reserva que acabou de entrar."""
        encomenda = self.pedido("contador", reservar=None, estado="criada")
        self.semente.execute("UPDATE platform.offer_terms SET stock_reservada = 5 WHERE tenant_id = %s AND sku = 'contador'", (self.tenant,))
        self.reservar(encomenda, "contador", 1, self.ensaio)
        processo = self.lancar()
        self._a_espera(processo)
        self._ensaio.commit()
        self.acabar(processo)
        self.assertEqual((self.stock_de(self.tenant, "contador"), self.divergencias()), ((10, 1), []))
