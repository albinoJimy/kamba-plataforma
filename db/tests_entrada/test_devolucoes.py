"""As devolucoes e o extracto do banco com os processos de producao (KAM-404).

As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada, com a base, a
fila, o COM (`server.ts`) e os dois consumidores (`consumidor.ts` nos modos `pagamentos`
e `reembolsos`, este com o papel do PAY). Nada le a resposta de um duplo:

    payment.confirmed / payment.manual_confirmed no outbox -> fila -> consumidor do COM
        -> `order.refund_requested` -> fila -> consumidor do PAY -> caso aberto
    POST /internal/resolve-refund -> decisao, encomenda e `order.refund_resolved`
        -> fila -> consumidor do PAY -> caso fechado

Quem emite os dois `payment.*` e o ensaio, pela razao do `test_circuito_da_paga`.
"""

from __future__ import annotations

import base64
import concurrent.futures
import datetime
import json
import os
import socket
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import PRECO, SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por
from tests_entrada.test_produtor import PUBLICACAO, ComConsumidorDePagamentos

CONSUMER_DOS_REEMBOLSOS = "ensaio_reembolsos"
TIPOS = ("order.refund_requested", "order.refund_resolved")


class TestDevolucoes(ComConsumidorDePagamentos):
    # Os pedidos ao COM sao os das suites das encomendas; aqui muda quem mais esta de pe.
    lancar_com = classmethod(EncomendasDoCom.lancar_com.__func__)
    nova_loja = EncomendasDoCom.nova_loja
    chamar = EncomendasDoCom.chamar
    confirmacao = EncomendasDoCom.confirmacao
    criar = EncomendasDoCom.criar

    @classmethod
    def _arrancar_processos(cls) -> None:
        cursor = cls._admin.cursor()
        for tipo in TIPOS:
            cursor.execute(
                "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, activo, exige_ordem) "
                "VALUES (%s, %s, 1, 'transacao', true, false) ON CONFLICT DO NOTHING",
                (CONSUMER_DOS_REEMBOLSOS, tipo),
            )
        super()._arrancar_processos()
        cls.com = cls.lancar_com({"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "COM_REEMBOLSOS_DO_DONO": "1"})
        cls._lancar_reembolsos()

    @classmethod
    def _apagar_subscricao(cls) -> None:
        super()._apagar_subscricao()
        admin = ligacao.ligar("admin")
        try:
            admin.cursor().execute(
                "DELETE FROM platform.evt_subscricoes WHERE consumer = %s", (CONSUMER_DOS_REEMBOLSOS,))
            admin.commit()
        finally:
            admin.close()

    @classmethod
    def _lancar_reembolsos(cls, interruptor: str = "ligada") -> None:
        cls.reembolsos = cls._lancar(
            "services/com", "src/payments/consumidor.ts", "reembolsos", "COM_PAGAMENTOS_PORT",
            {
                "COM_PAGAMENTOS_MODO": "reembolsos",
                "KAMBA_REEMBOLSOS": interruptor,
                "KAMBA_COM_PAGAMENTOS_CONSUMER": CONSUMER_DOS_REEMBOLSOS,
                "KAMBA_PAY_DB_URL": node.url_da_base("pay"),
                "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
            },
        )

    def setUp(self) -> None:
        super().setUp()
        self.nova_loja()
        self.cursor.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 10 WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))

    # ------------------------------------------------------------- passos

    def emitir(self, encomenda: str, tipo: str, metodo: str, valor: int = PRECO) -> None:
        provider = {} if tipo == "payment.manual_confirmed" else {"provider": "proxypay", "referencia": "000000404"}
        factories.pagamento_confirmado(self.cursor, self.tenant, encomenda, metodo)
        self.cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, p_produtor => 'ensaio')",
            (tipo, self.tenant, encomenda, json.dumps({
                "order_id": encomenda, "valor_minor": valor, "currency": "AOA", **provider,
                "autenticacao": {"authn_method": metodo, "authn_ok": True},
            })),
        )

    def da_cobranca(self, encomenda: str, tipo: str, **campos) -> None:
        fim = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
        self.cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, p_produtor => 'ensaio')",
            (tipo, self.tenant, encomenda, json.dumps({
                "order_id": encomenda, "provider": "proxypay", "referencia": "000000404",
                "expira_at": fim.strftime("%Y-%m-%dT%H:%M:%SZ"), **campos,
            })),
        )

    def a_espera(self) -> str:
        """Uma encomenda a espera do pagamento."""
        encomenda = str(self.criar(self.confirmacao())["orderId"])
        self.da_cobranca(encomenda, "payment.reference_issued", valor_minor=PRECO, currency="AOA")
        self.espera(lambda: self.estado(encomenda) == "aguarda_pagamento", "a referencia nao foi aplicada")
        return encomenda

    def paga(self) -> tuple[str, str]:
        """Uma encomenda paga pelo caminho verdadeiro: (`id`, `numero_publico`)."""
        encomenda = self.a_espera()
        self.emitir(encomenda, "payment.confirmed", "hmac")
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        self.cursor.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return encomenda, str(self.cursor.fetchone()[0])

    def paga_duas_vezes(self, tipo: str = "payment.manual_confirmed", metodo: str = "manual") -> tuple[str, str, str]:
        encomenda, numero = self.paga()
        self.emitir(encomenda, tipo, metodo)
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o segundo pagamento nao abriu um caso")
        return encomenda, numero, self.casos(encomenda)[0][0]

    def espera(self, condicao, mensagem: str, prazo: float = PUBLICACAO) -> None:
        self.assertTrue(esperar_por(condicao, prazo), f"{mensagem}{self._registos()}")

    def valor(self, rota: str, corpo: dict | None = None):
        codigo, resposta = self.chamar(rota, corpo or {}, actor="dono")
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]

    def resolver(self, caso: str, desfecho: str, **campos) -> dict:
        return self.valor("resolve-refund", {"refund_case_id": caso, "desfecho": desfecho, **campos})

    def extracto(self, *linhas: str) -> dict:
        ficheiro = "\n".join(("data;valor_kz;referencia", *linhas)).encode()
        return self.valor("import-bank-statement", {"conteudo_base64": base64.b64encode(ficheiro).decode()})

    def associar(self, entrada: dict, destino: str, numero: str | None = None, mesmo: bool | None = None) -> dict:
        return self.valor("settle-bank-entry", {
            "bank_entry_id": entrada["id"], "versao": entrada["versao"], "destino": destino, "numero_publico": numero,
            "mesmo_dinheiro": mesmo})

    def entradas(self) -> list[dict]:
        return self.valor("bank-entries")["entradas"]

    # ------------------------------------------------------------- leituras

    def estado(self, encomenda: str) -> str:
        self.cursor.execute("SELECT estado FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return str(self.cursor.fetchone()[0])

    def casos(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT id::text, motivo, valor_minor, estado FROM platform.refund_cases "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY criado_at", (self.tenant, encomenda))
        return [tuple(x) for x in self.cursor.fetchall()]

    def estado_do_caso(self, caso: str) -> str:
        self.cursor.execute("SELECT estado FROM platform.refund_cases WHERE id = %s", (caso,))
        return str(self.cursor.fetchone()[0])

    def contar_eventos(self, tipo: str) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = %s", (self.tenant, tipo))
        return int(self.cursor.fetchone()[0])

    def accoes(self, accao: str) -> list[str]:
        self.cursor.execute(
            "SELECT actor_id FROM platform.audit_log WHERE tenant_id = %s AND action = %s", (self.tenant, accao))
        return [str(x[0]) for x in self.cursor.fetchall()]

    def hoje(self) -> str:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=1))).strftime("%d/%m/%Y")

    # ------------------------------------------------------------- 1. feliz

    def test_feliz_o_duplicado_manual_ou_electronico_abre_um_caso_que_o_dono_resolve(self) -> None:
        for tipo, metodo, desfecho, prova in (
            ("payment.manual_confirmed", "manual", "reembolsado", "TRF-1"),
            ("payment.confirmed", "hmac", "credito", None),
        ):
            with self.subTest(tipo=tipo):
                encomenda, _, caso = self.paga_duas_vezes(tipo, metodo)
                self.assertEqual(self.casos(encomenda), [(caso, "pagamento_duplicado", PRECO, "aberto")])
                resposta = self.resolver(caso, desfecho, **({} if prova is None else {"prova_ref": prova}))
                self.assertEqual((resposta["feito"], resposta["caso"]["desfecho"], resposta["caso"]["provaRef"]),
                                 (True, desfecho, prova))
                self.espera(lambda: self.estado_do_caso(caso) != "aberto", "o PAY nao fechou o caso")
                # O primeiro pagamento continua a pagar a encomenda.
                self.assertEqual(self.estado(encomenda), "paga")
        self.assertEqual(self.accoes("refund.decide"), ["agr-ensaio"] * 2)

    def test_feliz_devolver_o_pagamento_da_encomenda_deixa_a_reembolsada(self) -> None:
        encomenda, _ = self.paga()
        self.cursor.execute("SELECT version FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        self.valor("transition", {"order_id": encomenda, "para": "reembolso_pendente",
                                  "expected_version": int(self.cursor.fetchone()[0]), "causa": "pedido_do_cliente"})
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o pedido de reembolso nao abriu um caso")
        caso, motivo, *_ = self.casos(encomenda)[0]
        self.assertEqual(motivo, "disputa")
        self.assertEqual(self.resolver(caso, "credito"), {"feito": False, "motivo": "sem_credito"})
        self.assertTrue(self.resolver(caso, "reembolsado", prova_ref="TRF-2")["feito"])
        self.assertEqual(self.estado(encomenda), "reembolsada")
        self.espera(lambda: self.estado_do_caso(caso) != "aberto", "o PAY nao fechou o caso")

    # --------------------------------------------------------- 2. validacao

    def _diz_que_nao_recebeu(self, encomenda: str) -> None:
        """A encomenda entregue ha uma hora, com a queixa do cliente. Os passos da entrega medem-se no `test_entrega`."""
        tabelas = ("orders_mirror", "order_preparations", "order_deliveries")
        for tabela in tabelas:
            self.cursor.execute(f"ALTER TABLE platform.{tabela} DISABLE TRIGGER USER")
        try:
            self.cursor.execute(
                "UPDATE platform.orders_mirror SET estado = 'entregue', entregue_at = now() - interval '1 hour', "
                "  entrega_confirmada_por = 'dono' WHERE id = %s", (encomenda,))
            self.cursor.execute(
                "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
                "VALUES (%s, %s, now(), 'loja', 'dono', 'dono-1')", (self.tenant, encomenda))
            self.cursor.execute(
                "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, recebido_por, entregue_at, prazo_at, actor_kind, "
                "  actor_id, recebeu, respondeu_at) "
                "VALUES (%s, %s, 'entregue', 'cliente', now() - interval '1 hour', now(), 'dono', 'dono-1', false, now())",
                (self.tenant, encomenda))
        finally:
            for tabela in tabelas:
                self.cursor.execute(f"ALTER TABLE platform.{tabela} ENABLE TRIGGER USER")

    def _preso(self) -> int:
        # Cada instrucao confirma-se sozinha, e um `SET LOCAL` nao chegava a seguinte.
        self.cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
        try:
            self.cursor.execute("SELECT preso_minor FROM platform.por_entregar(NULL)")
            return int(self.cursor.fetchone()[0])
        finally:
            self.cursor.execute("SELECT set_config('app.tenant_id', '', false)")

    def test_devolver_tudo_a_quem_nao_recebeu_so_liberta_quando_se_devolve(self) -> None:
        """KAM-676: um toque do dono abre o caso do valor inteiro, e o dinheiro so deixa de contar com ele devolvido."""
        encomenda, numero = self.paga()
        self.assertEqual(self.valor("refund-undelivered", {"order_id": encomenda}), {"feito": False, "motivo": "nao_se_queixou"})
        self._diz_que_nao_recebeu(encomenda)
        # O agente fala com o cliente; quem devolve e o dono.
        self.assertEqual(self.chamar("refund-undelivered", {"order_id": encomenda})[0], 400)
        self.assertEqual([(n["numeroPublico"], n["valorMinor"]) for n in self.valor("refund-cases")["naoRecebidas"]], [(numero, str(PRECO))])
        self.assertEqual(self.valor("refund-undelivered", {"order_id": encomenda}), {"feito": True})
        self.assertEqual(self.valor("refund-undelivered", {"order_id": encomenda}), {"feito": False, "motivo": "ja_a_devolver"})
        self.assertEqual(self.estado(encomenda), "reembolso_pendente")
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o pedido de devolucao nao abriu um caso")
        [(caso, _, valor, _)] = self.casos(encomenda)
        self.assertEqual((valor, self._preso()), (PRECO, PRECO))
        self.assertEqual(self.valor("refund-cases")["naoRecebidas"], [])
        self.assertTrue(self.resolver(caso, "reembolsado", prova_ref="TRF-676")["feito"])
        self.assertEqual((self.estado(encomenda), self._preso()), ("reembolsada", 0))

    def test_o_limite_recusa_a_compra_mas_nunca_o_dinheiro_que_ja_entrou(self) -> None:
        """KAM-676: com a loja no limite nao nasce outra encomenda, e a que ja esperava o pagamento paga-se na mesma."""
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = %s WHERE tenant_id = %s", (PRECO - 1, self.tenant))
        codigo, resposta = self.chamar("create-order", self.confirmacao())
        self.assertEqual((codigo, resposta.get("erro")), (429, "LIMIT_EXCEEDED"), resposta)
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = %s WHERE tenant_id = %s", (PRECO, self.tenant))
        encomenda = self.a_espera()
        outra = self.confirmacao()
        self.cursor.execute(
            "UPDATE platform.trust_level SET tecto_pedido_minor = %s, por_entregar_max_minor = %s WHERE tenant_id = %s",
            (PRECO, PRECO, self.tenant))
        # Ja nem se propoe; e quem ja tinha visto o resumo tambem nao passa.
        self.assertEqual(self.chamar("propose-cart", {k: outra[k] for k in outra if k not in ("cart_id", "total_esperado_minor")})[0], 429)
        codigo, resposta = self.chamar("create-order", outra)
        self.assertEqual((codigo, resposta.get("erro")), (429, "LIMIT_EXCEEDED"), resposta)
        # Baixa o limite com a encomenda a espera: o pagamento entra, e a loja fica acima.
        self.cursor.execute("UPDATE platform.trust_level SET tecto_pedido_minor = 1, por_entregar_max_minor = 1 WHERE tenant_id = %s",
                            (self.tenant,))
        self.emitir(encomenda, "payment.confirmed", "hmac")
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento acima do limite nao foi aplicado")
        self.assertEqual(self._preso(), PRECO)

    def test_validacao_um_extracto_com_colunas_erradas_recusa_se_com_o_motivo(self) -> None:
        ficheiro = base64.b64encode(b"data;descricao;valor_kz\n1;2;3").decode()
        self.assertEqual(self.valor("import-bank-statement", {"conteudo_base64": ficheiro}),
                         {"aceite": False, "motivo": "coluna_desconhecida", "coluna": "descricao"})
        self.assertEqual(self.entradas(), [])

    def test_o_extracto_associa_o_que_nao_deixa_duvida_e_lista_o_resto(self) -> None:
        encomenda, numero = self.paga()
        kz = PRECO // 100
        r = self.extracto(f"{self.hoje()};{kz};TRF1-{numero}", f"{self.hoje()};{kz};TRF1-{numero}", f"{self.hoje()};77;X9")
        self.assertEqual((r["novas"], r["associadas"], r["repetidas"], r["recusadas"]), (3, 1, 0, []))
        # O extracto do mes por cima do da semana nao repete linhas.
        self.assertEqual(self.extracto(f"{self.hoje()};77;X9")["repetidas"], 1)
        lista = {(e["referencia"], e["estado"]): e for e in self.entradas()}
        self.assertEqual(sorted(lista), sorted([
            (f"TRF1-{numero}", "pagamento"), (f"TRF1-{numero}", "por_associar"), ("X9", "por_associar")]))
        # A segunda transferencia igual e o pagamento a mais: abre o caso, e uma vez.
        segunda = lista[(f"TRF1-{numero}", "por_associar")]
        self.assertEqual(self.associar(segunda, "pagamento", numero), {"feito": False, "motivo": "encomenda_ja_tem_entrada"})
        self.assertTrue(self.associar(segunda, "excedente", numero)["feito"])
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o excedente nao abriu um caso")
        self.assertTrue(self.associar(lista[("X9", "por_associar")], "fora")["feito"])
        # Uma associacao sozinha e duas a mao: tres linhas de auditoria.
        self.assertEqual(self.accoes("bank_entry.settle"), ["agr-ensaio"] * 3)
        self.assertEqual(self.valor("bank-entries")["porAssociar"], 0)

    def test_o_extracto_nunca_paga_uma_encomenda(self) -> None:
        criada = self.criar(self.confirmacao())
        self.cursor.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (criada["orderId"],))
        numero = str(self.cursor.fetchone()[0])
        self.assertEqual(self.extracto(f"{self.hoje()};{PRECO // 100};{numero}")["associadas"], 0)
        (entrada,) = self.entradas()
        for destino in ("pagamento", "excedente"):
            self.assertEqual(self.associar(entrada, destino, numero), {"feito": False, "motivo": "encomenda_por_pagar"})
        self.assertEqual(self.estado(criada["orderId"]), "criada")

    def test_o_excedente_confirmado_a_mao_e_o_do_extracto_sao_o_mesmo_caso(self) -> None:
        encomenda, numero, caso = self.paga_duas_vezes()
        self.extracto(f"{self.hoje()};{PRECO // 100};B1")
        (entrada,) = self.entradas()
        r = self.associar(entrada, "excedente", numero)
        self.assertTrue(r["feito"])
        self.assertEqual(self.contar_eventos("order.refund_requested"), 1)
        # Desfazer uma entrada que se juntou ao caso nao o anula.
        self.assertTrue(self.associar(r["entrada"], "por_associar")["feito"])
        self.assertEqual((self.casos(encomenda)[0][3], self.contar_eventos("order.refund_resolved")), ("aberto", 0))
        self.assertEqual(self.casos(encomenda)[0][0], caso)

    def test_desfazer_a_entrada_que_abriu_o_caso_anula_o(self) -> None:
        encomenda, numero = self.paga()
        self.extracto(f"{self.hoje()};50;B1")
        (entrada,) = self.entradas()
        r = self.associar(entrada, "excedente", numero)
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o excedente nao abriu um caso")
        self.assertTrue(self.associar(r["entrada"], "por_associar")["feito"])
        caso = self.casos(encomenda)[0][0]
        self.espera(lambda: self.estado_do_caso(caso) != "aberto", "o PAY nao fechou o caso anulado")
        self.assertEqual(self.resolver(caso, "reembolsado"), {"feito": False, "motivo": "caso_ja_resolvido"})

    # ------------------------------------------ os achados da revisao adversarial

    def test_a_transferencia_maior_paga_a_encomenda_e_so_a_diferenca_se_devolve(self) -> None:
        encomenda, numero = self.paga()
        self.extracto(f"{self.hoje()};{PRECO // 100 + 5};B1")
        (entrada,) = self.entradas()
        r = self.associar(entrada, "pagamento", numero)
        self.assertEqual((r["feito"], r["juntou"], r["entrada"]["estado"]), (True, False, "pagamento"))
        self.espera(lambda: len(self.casos(encomenda)) == 1, "a diferenca nao abriu um caso")
        self.assertEqual(self.casos(encomenda)[0][2], 500)
        self.assertEqual(self.entradas()[0]["caso"], "por_resolver")

    def test_o_mesmo_valor_ja_devolvido_pergunta_antes_de_abrir_outro_caso(self) -> None:
        encomenda, numero, caso = self.paga_duas_vezes()
        self.assertTrue(self.resolver(caso, "reembolsado")["feito"])
        self.extracto(f"{self.hoje()};{PRECO // 100};B1")
        (entrada,) = self.entradas()
        self.assertEqual(self.associar(entrada, "excedente", numero), {"feito": False, "motivo": "caso_ja_decidido"})
        r = self.associar(entrada, "excedente", numero, mesmo=True)
        self.assertEqual((r["feito"], r["juntou"], r["entrada"]["caso"]), (True, True, "resolvido"))
        solta = self.associar(r["entrada"], "por_associar")["entrada"]
        r = self.associar(solta, "excedente", numero, mesmo=False)
        self.assertEqual((r["feito"], r["juntou"]), (True, False))
        self.espera(lambda: len(self.casos(encomenda)) == 2, "o outro dinheiro nao abriu um caso")
        novo = next(c for c in self.valor("refund-cases")["casos"] if c["id"] != caso)
        self.assertEqual((novo["desfecho"], novo["repetido"]), (None, "tratado"))
        # Era engano: o dono di-lo, o caso fecha sem devolucao, e a entrada solta-se.
        self.assertTrue(self.resolver(novo["id"], "engano")["feito"])
        self.espera(lambda: self.estado_do_caso(novo["id"]) == "recusado", "o PAY nao fechou o engano")
        self.assertTrue(self.associar(r["entrada"], "por_associar")["feito"])
        self.assertEqual(len(self.accoes("refund.decide")), 2)

    def test_com_o_pedido_a_caminho_a_entrada_espera_em_vez_de_pedir_outro(self) -> None:
        encomenda, numero = self.paga()
        self.extracto(f"{self.hoje()};{PRECO // 100};B1")
        (entrada,) = self.entradas()
        type(self).reembolsos.parar()
        try:
            self.emitir(encomenda, "payment.manual_confirmed", "manual")
            self.espera(lambda: self.contar_eventos("order.refund_requested") == 1, "o COM nao pediu o reembolso")
            self.assertEqual(self.associar(entrada, "excedente", numero), {"feito": False, "motivo": "caso_por_abrir"})
        finally:
            self._lancar_reembolsos()
        self.espera(lambda: len(self.casos(encomenda)) == 1, "de volta, o consumidor nao abriu o caso")
        self.assertTrue(self.associar(entrada, "excedente", numero)["juntou"])
        self.assertEqual(self.contar_eventos("order.refund_requested"), 1)

    def test_o_pedido_feito_com_o_consumidor_desligado_trata_se_quando_se_liga(self) -> None:
        """KAM-592: tres dias depois e com a fila perdida, e uma so vez."""
        encomenda, _ = self.paga()
        type(self).reembolsos.parar()
        self._lancar_reembolsos("desligada")
        desligado = type(self).reembolsos
        self.emitir(encomenda, "payment.manual_confirmed", "manual")
        no_arquivo = (
            "SELECT event_id::text FROM platform.events_log WHERE tenant_id = %s AND tipo = 'order.refund_requested'")

        def publicado() -> bool:
            self.cursor.execute(no_arquivo, (self.tenant,))
            return self.cursor.fetchone() is not None

        self.espera(publicado, "o pedido nao chegou ao arquivo")
        self.assertIn("reembolsos_desligados", desligado.texto())
        self.assertEqual(self.casos(encomenda), [])
        self.cursor.execute(
            "UPDATE platform.events_log SET ocorrido_em = ocorrido_em - interval '3 days', "
            "       registado_em = registado_em - interval '3 days' "
            " WHERE tenant_id = %s AND tipo = 'order.refund_requested'", (self.tenant,))
        # Em `prod` a subscricao e da instalacao, mais velha do que o pedido; aqui nasceu com a suite.
        self.cursor.execute("UPDATE platform.evt_subscricoes SET desde = desde - interval '30 days' WHERE consumer = %s",
                            (CONSUMER_DOS_REEMBOLSOS,))
        # E o ultimo que tratou foi antes do pedido: os outros ensaios acabaram de tratar os deles.
        self.cursor.execute("UPDATE platform.events_consumed SET processado_at = processado_at - interval '4 days' "
                            " WHERE consumer = %s", (CONSUMER_DOS_REEMBOLSOS,))
        perder = "local k = redis.call('KEYS', ARGV[1]) for _, c in ipairs(k) do redis.call('DEL', c) end return #k"
        with socket.create_connection((os.environ["KAMBA_FILA_HOST"], int(os.environ["KAMBA_FILA_PORT"])), 5) as fila:
            fila.sendall(f'EVAL "{perder}" 0 *evt.{CONSUMER_DOS_REEMBOLSOS}*\r\n'.encode())
            perdidas = fila.recv(64).decode().strip()
        self.assertRegex(perdidas, "^:[1-9]", "a fila nao tinha o pedido")

        desligado.parar()
        self._lancar_reembolsos()
        self.espera(lambda: len(self.casos(encomenda)) == 1, "ligado, o consumidor nao abriu o caso")
        # Outro arranque nao o trata outra vez.
        type(self).reembolsos.parar()
        self._lancar_reembolsos()
        self.assertNotIn("reembolsos_por_ler_repostos", type(self).reembolsos.texto())
        self.assertEqual(len(self.casos(encomenda)), 1)

    def test_o_dinheiro_de_uma_encomenda_expirada_vai_a_devolucao(self) -> None:
        encomenda = self.a_espera()
        self.da_cobranca(encomenda, "payment.expired")
        self.espera(lambda: self.estado(encomenda) == "expirada", "a cobranca expirada nao foi aplicada")
        self.cursor.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        numero = str(self.cursor.fetchone()[0])
        self.extracto(f"{self.hoje()};{PRECO // 100};{numero}")
        (entrada,) = self.entradas()
        self.assertTrue(self.associar(entrada, "excedente", numero)["feito"])
        self.espera(lambda: len(self.casos(encomenda)) == 1, "o dinheiro tardio nao abriu um caso")
        self.assertEqual(self.casos(encomenda)[0][1], "pagamento_apos_cancelamento")

    def test_duas_transferencias_iguais_escritas_a_mao_sao_duas_se_o_dono_o_disser(self) -> None:
        escrita = {"data": self.hoje(), "valor_kz": "77", "referencia": ""}
        novas = [self.valor("import-bank-statement", {**escrita, **outra})["novas"]
                 for outra in ({}, {}, {"outra": True}, {"outra": True})]
        self.assertEqual((novas, len(self.entradas())), ([1, 0, 1, 1], 3))

    # ----------------------------------------------------------- 3. timeout

    def test_timeout_passado_o_prazo_o_dono_e_avisado_e_nada_se_move(self) -> None:
        encomenda, _, caso = self.paga_duas_vezes()
        self.assertFalse(self.valor("refund-cases")["casos"][0]["atrasado"])
        self.cursor.execute(
            "UPDATE platform.refund_cases SET criado_at = now() - interval '4 days' WHERE id = %s", (caso,))
        lista = self.valor("refund-cases")
        self.assertEqual((lista["prazoDias"], lista["casos"][0]["atrasado"], lista["casos"][0]["desfecho"]), (3, True, None))
        self.assertEqual((self.estado(encomenda), self.estado_do_caso(caso)), ("paga", "aberto"))
        self.assertEqual(self.contar_eventos("order.refund_resolved"), 0)

    # ------------------------------------------------------- 4. transitoria

    def test_timeout_a_decisao_que_esgota_a_espera_pela_base_repete_se_e_conta_uma_vez(self) -> None:
        """KAM-539: a auditoria presa, que e das ultimas escritas, desfaz tudo o que a decisao ja tinha gravado."""
        _, _, caso = self.paga_duas_vezes()
        presa = ligacao.ligar("admin")
        self.addCleanup(presa.close)
        presa.cursor().execute("LOCK TABLE platform.audit_log IN SHARE MODE")
        codigo, resposta = self.chamar("resolve-refund", {"refund_case_id": caso, "desfecho": "reembolsado"}, actor="dono")
        self.assertEqual((codigo, resposta.get("erro")), (503, "UPSTREAM_DOWN"), self.com.diagnostico())
        self.assertEqual((self.estado_do_caso(caso), self.contar_eventos("order.refund_resolved")), ("aberto", 0))
        presa.rollback()
        self.assertTrue(self.resolver(caso, "reembolsado")["feito"])
        self.espera(lambda: self.estado_do_caso(caso) != "aberto", "o PAY nao fechou o caso")
        self.assertEqual((len(self.accoes("refund.decide")), self.contar_eventos("order.refund_resolved")), (1, 1))

    def test_transitoria_com_o_consumidor_em_baixo_a_fila_guarda_e_retoma(self) -> None:
        encomenda, _ = self.paga()
        type(self).reembolsos.parar()
        try:
            self.emitir(encomenda, "payment.manual_confirmed", "manual")
            self.espera(lambda: self.contar_eventos("order.refund_requested") == 1, "o COM nao pediu o reembolso")
            self.espera(self._pedido_publicado, "o pedido nao chegou a fila")
            self.assertEqual(self.casos(encomenda), [])
        finally:
            self._lancar_reembolsos()
        self.espera(lambda: len(self.casos(encomenda)) == 1, "de volta, o consumidor nao abriu o caso")

    def _pedido_publicado(self) -> bool:
        self.cursor.execute(
            "SELECT bool_and(publicado_at IS NOT NULL) FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = ANY(%s)", (self.tenant, list(TIPOS)))
        return bool(self.cursor.fetchone()[0])

    # -------------------------------------------------------- 5. permanente

    def test_permanente_a_devolucao_recusada_deixa_o_caso_aberto_com_o_motivo(self) -> None:
        _, _, caso = self.paga_duas_vezes()
        for motivo in ("conta_errada", "recusado_pelo_banco"):
            r = self.resolver(caso, "falhou", motivo_da_falha=motivo)
            self.assertEqual((r["feito"], r["caso"]["desfecho"], r["caso"]["falha"]["motivo"]), (True, None, motivo))
        self.assertEqual((self.estado_do_caso(caso), self.contar_eventos("order.refund_resolved")), ("aberto", 0))
        self.assertTrue(self.resolver(caso, "reembolsado")["feito"])

    # ----------------------------------------------------------- 6. parcial

    def test_parcial_a_decisao_fica_e_o_fecho_do_caso_repete_se_sem_duplicar(self) -> None:
        _, _, caso = self.paga_duas_vezes()
        nome = f"kam404_{uuid.uuid4().hex[:12]}"
        # A sequencia nao volta atras com a transaccao: conta as tentativas que falharam.
        self.cursor.execute(f"CREATE SEQUENCE platform.{nome}_n")
        self.cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS "
            f"$$ BEGIN PERFORM nextval('platform.{nome}_n'); "
            "RAISE EXCEPTION 'paragem a meio (ensaio do KAM-404)'; END $$")
        self.cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE UPDATE ON platform.refund_cases FOR EACH ROW "
            f"WHEN (NEW.id = '{caso}'::uuid) EXECUTE FUNCTION platform.{nome}()")

        def tentou() -> bool:
            self.cursor.execute(f"SELECT is_called FROM platform.{nome}_n")
            return bool(self.cursor.fetchone()[0])

        try:
            self.assertTrue(self.resolver(caso, "reembolsado")["feito"])
            self.espera(tentou, "o consumidor nao tentou")
            self.assertEqual(self.estado_do_caso(caso), "aberto")
            # O dono ja ve a decisao dele, sem esperar pela fila.
            self.assertEqual(self.valor("refund-cases")["casos"][0]["desfecho"], "reembolsado")
        finally:
            self.cursor.execute(f"DROP TRIGGER {nome} ON platform.refund_cases")
            self.cursor.execute(f"DROP FUNCTION platform.{nome}()")
            self.cursor.execute(f"DROP SEQUENCE platform.{nome}_n")
        self.espera(lambda: self.estado_do_caso(caso) != "aberto", "a retentativa nao fechou o caso", 90)
        # A mesma decisao outra vez, com a resposta perdida: nem outra linha nem outro evento.
        self.assertTrue(self.resolver(caso, "reembolsado")["feito"])
        self.assertEqual((len(self.accoes("refund.decide")), self.contar_eventos("order.refund_resolved")), (1, 1))

    # -------------------------------------------------------- 7. concorrente

    def test_concorrente_a_mesma_entrada_associa_se_uma_vez(self) -> None:
        numeros = [self.paga()[1] for _ in range(2)]
        self.extracto(f"{self.hoje()};{PRECO // 100};B1")
        (entrada,) = self.entradas()
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            respostas = list(fios.map(lambda n: self.associar(entrada, "pagamento", n), numeros))
        self.assertEqual(sorted(str(r.get("motivo")) for r in respostas), ["None", "entrada_mudou"])
        self.assertEqual(len(self.accoes("bank_entry.settle")), 1)

    def test_concorrente_duas_entradas_nao_pagam_a_mesma_encomenda(self) -> None:
        _, numero = self.paga()
        self.extracto(f"{self.hoje()};{PRECO // 100};B1", f"{self.hoje()};{PRECO // 100};B2")
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            respostas = list(fios.map(lambda e: self.associar(e, "pagamento", numero), self.entradas()))
        self.assertEqual(sorted(str(r.get("motivo")) for r in respostas), ["None", "encomenda_ja_tem_entrada"])

    def test_concorrente_duas_decisoes_dao_uma(self) -> None:
        _, _, caso = self.paga_duas_vezes()
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            respostas = list(fios.map(lambda d: self.resolver(caso, d), ("reembolsado", "credito")))
        self.assertEqual(sorted(str(r.get("motivo")) for r in respostas), ["None", "caso_ja_resolvido"])
        self.assertEqual(self.contar_eventos("order.refund_resolved"), 1)
