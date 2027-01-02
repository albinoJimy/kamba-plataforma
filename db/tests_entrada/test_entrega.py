"""A saida e a entrega de uma encomenda com os processos de producao (KAM-408).

As linhas da «Ramificacao do fluxo» do ticket que a base e o COM decidem, com a base, a fila, o
COM (`server.ts`) e o consumidor de pagamentos (`consumidor.ts`). O que o cliente ouve mede-se na
suite do AGR (`test_entrega_da_encomenda`), e o que so a base recusa em
`db/tests/test_entrega_schema.py`.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import sys
import unittest
import uuid
from typing import Any
from pathlib import Path

import ligacao
from tests import factories
from tests_entrada import test_preparacao as prep
from tests_entrada.encomendas import SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por
from tests_entrada.test_produtor import ComConsumidorDePagamentos

_NUCLEO = str(Path(__file__).resolve().parents[2] / "libs" / "py-core" / "src")
if _NUCLEO not in sys.path:
    sys.path.insert(0, _NUCLEO)

from kamba_core.direitos import consultas as direitos  # noqa: E402
from kamba_core.offboarding import exportacao  # noqa: E402

LIGADA = {**prep.LIGADA, "COM_SAIDA_E_ENTREGA": "1", "COM_PERGUNTA_SE_RECEBEU": "1"}
_P = prep.TestPreparacao
DONO = "agr-ensaio"
LUANDA = datetime.timezone(datetime.timedelta(hours=1))


class TestEntrega(ComConsumidorDePagamentos):
    # Os passos da preparacao servem aqui tal como estao, sem herdar os ensaios dela.
    AMBIENTE_DO_CONSUMIDOR = LIGADA
    lancar_com = classmethod(EncomendasDoCom.lancar_com.__func__)
    nova_loja, chamar = EncomendasDoCom.nova_loja, EncomendasDoCom.chamar
    espera, emitir, a_espera, pagar, paga, valor = _P.espera, _P.emitir, _P.a_espera, _P.pagar, _P.paga, _P.valor
    passo, preparar, estado, eventos, da_loja = _P.passo, _P.pronta, _P.estado, _P.eventos, _P.da_loja
    do_cliente, _alguem_espera = _P.do_cliente, _P._alguem_espera

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.segredos = {
            "KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_DEFINICOES_DA_LOJA": "ligada",
            "COM_DELIVERY_ENABLED": "1", "COM_CANCELAMENTO": "1", **LIGADA}
        cls.com = cls.lancar_com(cls.segredos)

    def setUp(self) -> None:
        super().setUp()
        self.nova_loja()
        self.cursor.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 50 WHERE tenant_id = %s AND sku = %s",
            (self.tenant, SKU))
        factories.confianca(self.cursor, self.tenant)

    # ------------------------------------------------------------- passos

    def pronta(self, modo: str = "entrega") -> str:
        """Uma encomenda paga e pronta. As zonas e a morada sao do KAM-395, e nao mudam nada aqui."""
        encomenda = self.paga()
        self.cursor.execute("UPDATE platform.orders_mirror SET entrega_modo = %s WHERE id = %s", (modo, encomenda))
        self.preparar(encomenda)
        return encomenda

    def por_pagar(self, cobranca: str = "emitida") -> str:
        """Uma pronta em dinheiro na entrega, com a cobranca que o servico de pagamentos abre."""
        encomenda = self.a_espera()
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET entrega_modo = 'entrega', meio_pagamento = 'numerario_entrega' WHERE id = %s",
            (encomenda,))
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])
        self.preparar(encomenda)
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo') RETURNING id", (self.tenant,))
        self.cursor.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, provider, account_id, metodo, amount_minor, valid_until) "
            "VALUES (%s, %s, 'manual', %s, 'cod', %s, now()) RETURNING id",
            (self.tenant, encomenda, self.cursor.fetchone()[0], self.total))
        self.cobranca = self.cursor.fetchone()[0]
        for estado in ("emitida", *([] if cobranca == "emitida" else [cobranca])):
            self.cursor.execute("UPDATE platform.payment_charges SET estado = %s WHERE id = %s", (estado, self.cobranca))
        return encomenda

    def marcar(self, encomenda: str, entrega: str, version: int, actor: str = "dono", **resto) -> tuple[int, dict]:
        return self.chamar(
            "transition", {"order_id": encomenda, "entrega": entrega, "expected_version": version, **resto}, actor=actor)

    def feito(self, encomenda: str, entrega: str, version: int, **resto) -> None:
        codigo, r = self.marcar(encomenda, entrega, version, **resto)
        self.assertEqual((codigo, r.get("valor", {}).get("feito")), (200, True), f"{r}{self.com.diagnostico()}")
        self.assertEqual((r["valor"]["entrega"]["estado"], r["valor"]["entrega"]["version"]), (entrega, version + 1))

    def recusa(self, encomenda: str, entrega: str, version: int, **resto) -> str:
        codigo, r = self.marcar(encomenda, entrega, version, **resto)
        self.assertEqual((codigo, r["valor"].get("feito")), (200, False), r)
        return r["valor"]["motivo"]

    def falhada(self, encomenda: str, motivo: str = "cliente_ausente", version: int = 0) -> str:
        self.feito(encomenda, "em_transito", version)
        self.feito(encomenda, "falhada", version + 1, motivo=motivo)
        return encomenda

    def periodos(self, *quais: str) -> None:
        for p in quais:
            self.valor("update-store-setting", {"chave": f"entregas.periodo_{p}", "valor": True, "versao": 0})

    def reagendar(self, encomenda: str, opcao: dict, contacto: str | None = None) -> tuple[int, dict]:
        return self.chamar("reschedule-delivery", {
            "order_id": encomenda, "contact_id": contacto or self.contacto, **opcao}, actor="agente")

    # ------------------------------------------------------------- leituras

    def registo(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT de, para, actor_kind, actor_id FROM platform.order_delivery_log "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY version", (self.tenant, encomenda))
        return [tuple(x) for x in self.cursor.fetchall()]

    def historia(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT para, causa, actor_kind FROM platform.order_state_log "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY version", (self.tenant, encomenda))
        return [tuple(x) for x in self.cursor.fetchall()]

    def avisos(self) -> list[tuple]:
        return [(e["entrega"], e["entrega_version"]) for e in self.eventos("order.delivery_changed")]

    def venda(self, encomenda: str) -> tuple:
        self.cursor.execute(
            "SELECT estado, entrega_confirmada_por, entregue_at IS NOT NULL FROM platform.orders_mirror WHERE id = %s",
            (encomenda,))
        return tuple(self.cursor.fetchone())

    # ------------------------------------------------------------- 1. feliz

    def test_feliz_sai_e_entrega_se_com_quem_marcou_e_quem_recebeu(self) -> None:
        encomenda = self.pronta()
        self.assertIsNone(self.da_loja(encomenda)["entrega"])
        self.assertNotIn("saida", self.do_cliente(encomenda))
        self.feito(encomenda, "em_transito", 0)
        self.assertEqual(self.estado(encomenda), "em_entrega")
        vista = self.da_loja(encomenda)["entrega"]
        self.assertEqual((vista["estado"], vista["atrasada"], vista["falhas"]), ("em_transito", False, 0))
        self.assertEqual(self.do_cliente(encomenda)["saida"]["estado"], "em_transito")
        self.feito(encomenda, "entregue", 1, recebido_por="outra_pessoa")
        self.assertEqual(self.venda(encomenda), ("entregue", "dono", True))
        self.assertEqual(self.registo(encomenda), [
            (None, "em_transito", "dono", DONO), ("em_transito", "entregue", "dono", DONO)])
        self.assertEqual(self.historia(encomenda)[-2:], [
            ("em_entrega", "saiu_para_entrega", "dono"), ("entregue", "entregue_pela_loja", "dono")])
        self.assertEqual(self.avisos(), [("em_transito", 1), ("entregue", 2)])
        self.assertEqual(len(self.eventos("order.delivered")), 1)
        # Fechada, sai da lista da loja.
        self.assertEqual(self.valor("preparations")["encomendas"], [])

    def test_levantamento_fecha_se_num_passo_e_nao_pede_a_flag_da_entrega(self) -> None:
        encomenda = self.pronta("levantamento")
        self.assertEqual(self.recusa(encomenda, "em_transito", 0), "passo_errado")
        so_levanta = self.lancar_com({**self.segredos, "COM_DELIVERY_ENABLED": "0"})
        codigo, r = self.chamar(
            "transition", {"order_id": encomenda, "entrega": "entregue", "expected_version": 0, "recebido_por": "cliente"},
            com=so_levanta, actor="dono")
        self.assertEqual((codigo, r["valor"]["feito"]), (200, True), r)
        self.assertEqual(self.venda(encomenda), ("entregue", "dono", True))
        self.assertEqual(self.avisos(), [("entregue", 1)])
        outra = self.pronta()
        _, r = self.chamar(
            "transition", {"order_id": outra, "entrega": "em_transito", "expected_version": 0}, com=so_levanta, actor="dono")
        self.assertEqual(r["valor"], {"feito": False, "motivo": "entrega_desligada"})

    # --------------------------------------------------------- 2. validacao

    def test_validacao_so_se_entrega_o_que_esta_pronto_e_saiu(self) -> None:
        encomenda = self.paga()
        self.cursor.execute("UPDATE platform.orders_mirror SET entrega_modo = 'entrega' WHERE id = %s", (encomenda,))
        self.assertEqual(self.recusa(encomenda, "entregue", 0, recebido_por="cliente"), "ainda_nao_pronta")
        self.assertEqual(self.recusa(encomenda, "em_transito", 0), "ainda_nao_pronta")
        self.preparar(encomenda)
        self.assertEqual(self.recusa(encomenda, "entregue", 0, recebido_por="cliente"), "sem_entrega")
        self.assertEqual(self.recusa(encomenda, "falhada", 0, motivo="outro"), "sem_entrega")
        self.assertEqual(self.recusa(encomenda, "em_transito", 3), "sem_entrega")
        self.assertEqual(self.marcar(encomenda, "em_transito", 0, actor="agente")[0], 400)
        self.assertEqual(self.marcar(str(uuid.uuid4()), "em_transito", 0)[0], 404)
        self.assertEqual((self.registo(encomenda), self.avisos(), self.estado(encomenda)), ([], [], "paga"))
        self.feito(encomenda, "em_transito", 0)
        self.assertEqual(self.recusa(encomenda, "em_transito", 1), "passo_errado")
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        for entrega, resto in (("em_transito", {}), ("falhada", {"motivo": "outro"}), ("entregue", {"recebido_por": "cliente"})):
            self.assertEqual(self.recusa(encomenda, entrega, 2, **resto), "passo_errado")

    def test_por_pagar_fora_do_numerario_na_entrega_nao_sai(self) -> None:
        encomenda = self.a_espera(meio="numerario_loja")
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])
        self.preparar(encomenda)
        self.assertEqual(self.recusa(encomenda, "entregue", 0, recebido_por="cliente"), "por_pagar")
        self.assertEqual(self.avisos(), [])

    def test_com_a_cobranca_fechada_nao_sai(self) -> None:
        """Sairia sem o dono a poder confirmar quando recebesse o dinheiro."""
        encomenda = self.por_pagar(cobranca="expirada")
        self.assertEqual(self.recusa(encomenda, "em_transito", 0), "cobranca_fechada")
        self.assertEqual(self.registo(encomenda), [])

    # ----------------------------------------------------------- 3. timeout

    def test_timeout_passado_o_prazo_o_painel_avisa_e_nada_muda(self) -> None:
        self.valor("update-store-setting", {"chave": "entregas.transito_prazo_h", "valor": 2, "versao": 0})
        encomenda = self.pronta()
        self.feito(encomenda, "em_transito", 0)
        vista = self.da_loja(encomenda)["entrega"]
        horas = (datetime.datetime.fromisoformat(vista["prazoAt"]) - datetime.datetime.fromisoformat(vista["saiuAt"])).total_seconds() / 3600
        self.assertAlmostEqual(horas, 2, places=2)
        self.cursor.execute("ALTER TABLE platform.order_deliveries DISABLE TRIGGER order_deliveries_guardada")
        try:
            self.cursor.execute(
                "UPDATE platform.order_deliveries SET prazo_at = now() - interval '1 minute' WHERE order_id = %s", (encomenda,))
        finally:
            self.cursor.execute("ALTER TABLE platform.order_deliveries ENABLE ALWAYS TRIGGER order_deliveries_guardada")
        # A atrasada passa a frente de uma pronta mais nova.
        nova = self.pronta()
        self.assertEqual([(e["orderId"], (e["entrega"] or {}).get("atrasada")) for e in self.valor("preparations")["encomendas"]],
                         [(encomenda, True), (nova, None)])
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")

    # ------------------------------------- 4. falhada, novo dia e segunda falha

    def test_falha_o_cliente_escolhe_o_dia_e_volta_a_sair(self) -> None:
        self.periodos("manha", "tarde")
        encomenda = self.falhada(self.pronta())
        self.assertEqual(self.estado(encomenda), "entrega_falhada")
        saida = self.do_cliente(encomenda)["saida"]
        self.assertEqual((saida["motivo"], saida["escolha"], len(saida["opcoes"])), ("cliente_ausente", None, 6))
        amanha = (datetime.datetime.now(LUANDA).date() + datetime.timedelta(days=1)).isoformat()
        opcao = {"dia": amanha, "periodo": "tarde"}
        self.assertIn(opcao, saida["opcoes"])
        for mau in ({"dia": amanha, "periodo": "noite"}, {"dia": "2020-01-01", "periodo": "tarde"}):
            self.assertEqual(self.reagendar(encomenda, mau)[1]["valor"]["motivo"], "periodo_indisponivel")
        self.assertEqual(self.reagendar(encomenda, opcao, contacto=factories.contacto(self.cursor, self.tenant))[0], 404)
        # Dois toques: a mesma resposta, e um so registo.
        for _ in range(2):
            r = self.reagendar(encomenda, opcao)[1]["valor"]
            self.assertEqual((r["feito"], r["escolha"]), (True, opcao))
        outro = self.reagendar(encomenda, {**opcao, "periodo": "manha"})[1]["valor"]
        self.assertEqual((outro["feito"], outro["motivo"], outro["escolha"]), (False, "ja_reagendada", opcao))
        saida = self.do_cliente(encomenda)["saida"]
        self.assertEqual((saida["escolha"], saida["opcoes"]), (opcao, []))
        self.assertEqual(self.da_loja(encomenda)["entrega"]["novoDia"], opcao)
        self.assertEqual(self.registo(encomenda)[-1], ("falhada", "falhada", "agente", DONO))
        # A versao que o operador tinha a frente ja nao serve: ve o dia antes de mandar sair.
        codigo, r = self.marcar(encomenda, "em_transito", 2)
        self.assertEqual((codigo, r["valor"]["version"]), (409, 3))
        self.feito(encomenda, "em_transito", 3)
        self.assertEqual(self.reagendar(encomenda, opcao)[1]["valor"]["motivo"], "ja_nao_se_reagenda")
        self.assertIsNone(self.da_loja(encomenda)["entrega"]["novoDia"])
        self.feito(encomenda, "entregue", 4, recebido_por="cliente")
        self.assertEqual(self.venda(encomenda)[0], "entregue")
        self.assertEqual([a for a, _ in self.avisos()], ["em_transito", "falhada", "em_transito", "entregue"])

    def test_a_segunda_falha_vai_para_a_loja_que_pode_devolver(self) -> None:
        self.periodos("manha")
        encomenda = self.falhada(self.falhada(self.pronta()), version=2)
        saida = self.do_cliente(encomenda)["saida"]
        self.assertEqual((saida["estado"], saida["opcoes"]), ("falhada", []))
        self.assertEqual(self.da_loja(encomenda)["entrega"]["falhas"], 2)
        amanha = (datetime.datetime.now(LUANDA).date() + datetime.timedelta(days=1)).isoformat()
        r = self.reagendar(encomenda, {"dia": amanha, "periodo": "manha"})[1]["valor"]
        self.assertEqual(r["motivo"], "ja_nao_se_reagenda")
        # A loja devolve o dinheiro, pela transicao que ja existia.
        lida = self.valor("get-order", {"order_id": encomenda})
        self.assertEqual(lida["entregaEstado"], "falhada")
        codigo, r = self.chamar("transition", {
            "order_id": encomenda, "para": "reembolso_pendente", "expected_version": lida["version"],
            "causa": "entrega_falhada"}, actor="dono")
        self.assertEqual((codigo, self.estado(encomenda)), (200, "reembolso_pendente"), f"{r}{self.com.diagnostico()}")
        self.assertEqual(self.recusa(encomenda, "em_transito", 4), "encomenda_nao_sai")
        # Em reembolso ja nao ha outra entrega a dizer ao cliente.
        self.assertNotIn("saida", self.do_cliente(encomenda))

    def test_sem_periodos_ou_sem_o_cliente_poder_resolver_nao_ha_dias_para_dar(self) -> None:
        encomenda = self.falhada(self.pronta())
        self.assertEqual(self.do_cliente(encomenda)["saida"]["opcoes"], [])
        self.periodos("manha")
        self.assertEqual(len(self.do_cliente(encomenda)["saida"]["opcoes"]), 3)
        # Outro dia nao resolve uma recusa, nem uma morada que o estafeta nao encontra: vai a um colega.
        for motivo in ("cliente_recusou", "morada_nao_encontrada"):
            self.assertEqual(self.do_cliente(self.falhada(self.pronta(), motivo=motivo))["saida"]["opcoes"], [], motivo)

    # ---------------------------------------------- 5. dinheiro na entrega

    def test_numerario_sai_por_pagar_e_o_dinheiro_a_porta_fecha_a_venda(self) -> None:
        encomenda = self.por_pagar()
        self.feito(encomenda, "em_transito", 0)
        self.assertEqual((self.estado(encomenda), self.do_cliente(encomenda)["saida"]["estado"]), ("aguarda_pagamento", "em_transito"))
        # O prazo da cobranca ja passou, e com o estafeta a caminho ela nao fecha.
        with self.assertRaisesRegex(Exception, "payment_charges_entrega_em_curso_ck"):
            self.cursor.execute("UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s", (self.cobranca,))
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")
        # Entregue e por pagar: a loja continua a ve-la, ate o dinheiro ser confirmado.
        self.assertEqual(self.da_loja(encomenda)["entrega"]["estado"], "entregue")
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "entregue", "a encomenda nao fechou com o pagamento")
        self.assertEqual(self.venda(encomenda), ("entregue", "dono", True))
        self.assertEqual(self.historia(encomenda)[-2:], [
            ("paga", "payment.manual_confirmed", "sistema"), ("entregue", "entregue_pela_loja", "dono")])
        self.assertEqual(self.valor("preparations")["encomendas"], [])

    def test_por_pagar_uma_entregue_corrige_se_sem_dizer_ao_cliente_e_volta_a_sair(self) -> None:
        encomenda = self.por_pagar()
        self.feito(encomenda, "em_transito", 0)
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        self.assertEqual(self.recusa(encomenda, "em_transito", 2), "passo_errado")
        avisos = self.avisos()
        self.feito(encomenda, "falhada", 2, motivo="outro")
        self.assertEqual((self.avisos(), self.estado(encomenda)), (avisos, "aguarda_pagamento"))
        self.assertEqual([tuple(l)[:2] for l in self.registo(encomenda)][-1:], [("entregue", "falhada")])
        # Ja nao esta entregue: pode expirar ou cancelar-se, ou voltar a sair.
        self.feito(encomenda, "em_transito", 3)
        self.assertEqual(len(self.avisos()), len(avisos) + 1)

    def test_o_contacto_ve_se_ate_entregar_e_volta_com_a_correccao(self) -> None:
        """KAM-401: em dinheiro ve-se antes de paga. Depois de entregue ja nao faz falta."""
        encomenda = self.por_pagar()
        ve = lambda: self.chamar("get-order", {"order_id": encomenda}, actor="dono")[1]["valor"].get("contactoAntesDePaga", False)  # noqa: E731
        vistos = [ve()]
        for entrega, resto in (("em_transito", {}), ("entregue", {"recebido_por": "cliente"}), ("falhada", {"motivo": "outro"})):
            self.feito(encomenda, entrega, len(vistos) - 1, **resto)
            vistos.append(ve())
        self.assertEqual(vistos, [True, True, False, True])

    def test_numerario_pago_a_caminho_passa_a_em_entrega_e_segue(self) -> None:
        encomenda = self.por_pagar()
        self.feito(encomenda, "em_transito", 0)
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "em_entrega", "a encomenda nao acompanhou a entrega")
        self.assertEqual(self.historia(encomenda)[-1], ("em_entrega", "saiu_para_entrega", "sistema"))
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        self.assertEqual(self.venda(encomenda), ("entregue", "dono", True))

    def test_numerario_que_falhou_e_se_pagou_fica_paga_e_volta_a_sair(self) -> None:
        encomenda = self.falhada(self.por_pagar())
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        self.feito(encomenda, "em_transito", 2)
        self.assertEqual(self.estado(encomenda), "em_entrega")

    def test_o_pagamento_fica_mesmo_que_a_encomenda_nao_acompanhe_a_entrega(self) -> None:
        encomenda = self.por_pagar()
        self.feito(encomenda, "em_transito", 0)
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        nome = f"kam408_{uuid.uuid4().hex[:12]}"
        self.cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'paragem a meio (ensaio do KAM-408)'; END $$")
        self.cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE UPDATE ON platform.orders_mirror FOR EACH ROW "
            f"WHEN (NEW.tenant_id = '{self.tenant}'::uuid AND NEW.estado = 'entregue') EXECUTE FUNCTION platform.{nome}()")
        try:
            self.pagar(encomenda)
            self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento perdeu-se com a entrega")
        finally:
            self.cursor.execute(f"DROP TRIGGER {nome} ON platform.orders_mirror")
            self.cursor.execute(f"DROP FUNCTION platform.{nome}()")
        # A loja ve-a, e fecha-a a mao sem dar outro passo.
        self.assertEqual(self.da_loja(encomenda)["entrega"]["estado"], "entregue")
        codigo, r = self.marcar(encomenda, "entregue", 2, recebido_por="cliente")
        self.assertEqual((codigo, r["valor"]["feito"], r["valor"]["entrega"]["version"]), (200, True, 2))
        self.assertEqual((self.venda(encomenda)[0], len(self.registo(encomenda))), ("entregue", 2))

    # ------------------------------------------------------- 6. concorrente

    def test_concorrente_o_cancelamento_em_transito_recusa_se(self) -> None:
        for encomenda in (self.pronta(), self.por_pagar()):
            with self.subTest(estado=self.estado(encomenda)):
                self.feito(encomenda, "em_transito", 0)
                antes = self.estado(encomenda)
                r = self.valor("cancel-order", {"order_id": encomenda, "contact_id": self.contacto}, actor="agente")
                self.assertEqual((r["feito"], r["motivo"], self.estado(encomenda)), (False, "em_entrega", antes))
                self.assertNotIn("cancelamento", self.valor("get-order", {"order_id": encomenda}, actor="agente"))
                self.feito(encomenda, "entregue", 1, recebido_por="cliente")
                r = self.valor("cancel-order", {"order_id": encomenda, "contact_id": self.contacto}, actor="agente")
                self.assertEqual((r["feito"], r["motivo"]), (False, "entregue"))

    def test_concorrente_um_cancelamento_pedido_trava_a_saida(self) -> None:
        encomenda = self.pronta()
        r = self.valor("cancel-order", {"order_id": encomenda, "contact_id": self.contacto}, actor="agente")
        self.assertEqual(r["desfecho"], "pedido")
        self.assertEqual(self.recusa(encomenda, "em_transito", 0), "cancelamento_pedido")
        self.assertEqual(self.registo(encomenda), [])

    def test_concorrente_a_cobranca_que_expira_a_meio_trava_a_saida(self) -> None:
        """A saida espera pela expiracao que ja ia a meio, e depois da espera le a cobranca como ficou."""
        encomenda = self.por_pagar()
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        cursor = outra.cursor()
        factories.contexto(cursor, self.tenant)
        cursor.execute("UPDATE platform.payment_charges SET estado = 'expirada' WHERE order_id = %s", (encomenda,))
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            sai = fios.submit(self.marcar, encomenda, "em_transito", 0)
            self.espera(lambda: self._alguem_espera("%orders_mirror%"), "a saida nao esperou pela expiracao")
            outra.commit()
            self.assertEqual(sai.result(30)[1]["valor"].get("motivo"), "cobranca_fechada")
        self.assertEqual(self.registo(encomenda), [])

    def test_concorrente_a_saida_e_o_cancelamento_ao_mesmo_tempo_ganha_um(self) -> None:
        for _ in range(4):
            encomenda = self.por_pagar()
            with concurrent.futures.ThreadPoolExecutor(2) as fios:
                sai = fios.submit(self.marcar, encomenda, "em_transito", 0)
                cancela = fios.submit(self.valor, "cancel-order", {"order_id": encomenda, "contact_id": self.contacto}, "agente")
                saiu, cancelou = sai.result(30)[1]["valor"]["feito"], cancela.result(30)["feito"]
            self.assertNotEqual(saiu, cancelou)
            self.assertEqual((self.estado(encomenda), len(self.registo(encomenda))),
                             ("aguarda_pagamento", 1) if saiu else ("cancelada", 0))
            self.cursor.execute("UPDATE platform.payment_accounts SET estado = 'revogado' WHERE tenant_id = %s", (self.tenant,))

    def test_concorrente_dois_operadores_o_segundo_recebe_o_estado_novo(self) -> None:
        encomenda = self.pronta()
        with concurrent.futures.ThreadPoolExecutor(3) as fios:
            respostas = list(fios.map(lambda _: self.marcar(encomenda, "em_transito", 0), range(3)))
        self.assertEqual(sorted(c for c, _ in respostas), [200, 409, 409])
        self.assertEqual({(r["valor"]["estado"], r["valor"]["version"]) for c, r in respostas if c == 409}, {("em_transito", 1)})
        self.assertEqual(self.avisos(), [("em_transito", 1)])

    def test_concorrente_o_pagamento_espera_pela_saida_a_meio(self) -> None:
        """Com a saida a meio, o pagamento espera pela encomenda e encontra a entrega ja em curso."""
        encomenda = self.por_pagar()
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        outra.cursor().execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR SHARE", (encomenda,))
        self.pagar(encomenda)
        self.espera(lambda: self._alguem_espera("%orders_mirror%"), "o pagamento nao pediu a tranca da encomenda")
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            sai = fios.submit(self.marcar, encomenda, "em_transito", 0)
            esperar_por(lambda: False, 1)
            outra.rollback()
            self.assertTrue(sai.result(30)[1]["valor"]["feito"])
        self.espera(lambda: self.estado(encomenda) == "em_entrega", "as duas nao se encontraram")

    # ------------------------------------------------------- 7. parcial

    def test_parcial_sem_o_evento_nem_a_entrega_nem_a_encomenda_mudam(self) -> None:
        encomenda = self.pronta()
        nome = f"kam408_{uuid.uuid4().hex[:12]}"
        self.cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'paragem a meio (ensaio do KAM-408)'; END $$")
        self.cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE INSERT ON platform.events_outbox FOR EACH ROW "
            f"WHEN (NEW.tenant_id = '{self.tenant}'::uuid) EXECUTE FUNCTION platform.{nome}()")
        try:
            self.assertGreaterEqual(self.marcar(encomenda, "em_transito", 0)[0], 500)
        finally:
            self.cursor.execute(f"DROP TRIGGER {nome} ON platform.events_outbox")
            self.cursor.execute(f"DROP FUNCTION platform.{nome}()")
        self.assertEqual((self.registo(encomenda), self.estado(encomenda)), ([], "paga"))
        self.feito(encomenda, "em_transito", 0)

    # ------------------------------------------------------- a flag

    def test_sem_a_flag_as_rotas_dizem_no(self) -> None:
        encomenda = self.pronta()
        sem = self.lancar_com({**self.segredos, "COM_SAIDA_E_ENTREGA": "0"})
        for rota, corpo in (("transition", {"order_id": encomenda, "entrega": "em_transito", "expected_version": 0}),
                            ("reschedule-delivery", {"order_id": encomenda, "contact_id": self.contacto, "dia": "2026-12-26", "periodo": "manha"})):
            self.assertEqual(self.chamar(rota, corpo, com=sem, actor="dono")[0], 501)
        self.assertEqual(self.registo(encomenda), [])

    # ------------------------------------------------------- KAM-675: recebeu?

    def conversa(self, ate: str = "20 hours") -> None:
        """O cliente escreveu: sem isto a base nao aceita a resposta dele."""
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, now() - interval '1 hour', now() + %s::interval) RETURNING id",
            (self.tenant, self.contacto, factories.canal(self.cursor, self.tenant), ate))

    def respondeu(self, encomenda: str, recebeu: object, contacto: str | None = None, com=None, actor: str = "agente") -> tuple[int, dict]:
        mais = {} if com is None else {"com": com}
        return self.chamar(
            "confirm-receipt", {"order_id": encomenda, "contact_id": contacto or self.contacto, "recebeu": recebeu}, actor=actor, **mais)

    def resposta(self, encomenda: str) -> tuple:
        self.cursor.execute(
            "SELECT recebeu, respondeu_at FROM platform.order_deliveries WHERE order_id = %s", (encomenda,))
        return tuple(self.cursor.fetchone())

    def por_confirmar(self, encomenda: str, com: Any = None) -> bool:
        mais = {} if com is None else {"com": com}
        _, r = self.chamar("list-orders", {"contact_id": self.contacto}, actor="agente", **mais)
        [linha] = [e for e in r["valor"]["itens"] if e["orderId"] == encomenda]
        return linha.get("recepcaoPorConfirmar") is True

    def test_recebeu_a_ultima_resposta_vale_e_a_encomenda_nao_muda(self) -> None:
        self.conversa()
        encomenda = self.pronta()
        self.feito(encomenda, "em_transito", 0)
        codigo, r = self.respondeu(encomenda, True)
        self.assertEqual((codigo, r["valor"]["feito"], r["valor"]["motivo"]), (200, False, "ainda_nao_entregue"), r)
        self.feito(encomenda, "entregue", 1, recebido_por="cliente")
        lida = self.do_cliente(encomenda)["saida"]
        self.assertEqual((lida["estado"], lida["version"], "recebeu" in lida, lida.get("recebeu")), ("entregue", 2, True, None))
        antes = self.venda(encomenda), self.registo(encomenda), self.avisos()
        self.assertTrue(self.por_confirmar(encomenda))
        horas = []
        for disse in (False, False, True):
            codigo, r = self.respondeu(encomenda, disse)
            self.assertEqual((codigo, r["valor"]["feito"], r["valor"]["recebeu"]), (200, True, disse), r)
            guardada, quando = self.resposta(encomenda)
            self.assertIs(guardada, disse)
            horas.append(quando)
            self.assertIs(self.por_confirmar(encomenda), not disse)
        self.assertEqual(horas[0], horas[1], "repetir nao muda a hora")
        self.assertGreater(horas[2], horas[1])
        self.assertIs(self.do_cliente(encomenda)["saida"]["recebeu"], True)
        # Nem o estado, nem o registo da loja, nem outro aviso ao cliente.
        self.assertEqual((self.venda(encomenda), self.registo(encomenda), self.avisos()), antes)
        # Vai com os dados da loja que sai, e com os da pessoa que os pede.
        self.cursor.execute(exportacao.COLECCOES["respostas_da_entrega"], (self.tenant,))
        [linha] = self.cursor.fetchall()
        self.assertEqual(tuple(linha)[1:], (True, horas[2]))
        self.cursor.execute(direitos.SQL_EXPORTAR_ENCOMENDAS, (self.contacto,))
        coluna = [c[0] for c in self.cursor.description].index("disse_se_recebeu")
        self.assertEqual([x[coluna]["recebeu"] for x in self.cursor.fetchall() if x[coluna]], [True])

    def test_recebeu_so_responde_o_cliente_da_encomenda_e_com_a_conversa_aberta(self) -> None:
        encomenda = self.pronta("levantamento")
        self.feito(encomenda, "entregue", 0, recebido_por="cliente")
        self.assertGreaterEqual(self.respondeu(encomenda, True)[0], 400)  # nunca escreveu
        self.conversa()
        self.assertEqual(self.respondeu(encomenda, True, contacto=str(uuid.uuid4()))[1].get("erro"), "NOT_FOUND")
        self.assertEqual(self.respondeu(encomenda, True, actor="dono")[1].get("erro"), "VALIDATION_ERROR")
        self.assertEqual(self.respondeu(encomenda, "sim")[0], 400)
        self.assertEqual(self.resposta(encomenda), (None, None))
        self.assertEqual(self.respondeu(encomenda, True)[1]["valor"]["feito"], True)

    def test_recebeu_sem_a_flag_nao_se_pergunta_nem_se_responde(self) -> None:
        self.conversa()
        encomenda = self.pronta("levantamento")
        self.feito(encomenda, "entregue", 0, recebido_por="cliente")
        sem = self.lancar_com({**self.segredos, "COM_PERGUNTA_SE_RECEBEU": "0"})
        self.assertEqual(self.respondeu(encomenda, True, com=sem)[0], 501)
        _, r = self.chamar("order-payment-reference", {"order_id": encomenda}, com=sem, actor="agente")
        self.assertNotIn("recebeu", r["valor"]["saida"])
        self.assertTrue(self.por_confirmar(encomenda))
        self.assertFalse(self.por_confirmar(encomenda, com=sem))


del _P

if __name__ == "__main__":
    unittest.main()
