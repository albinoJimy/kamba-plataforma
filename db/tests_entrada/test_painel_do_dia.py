"""O painel do dia com o COM de producao (KAM-410): as contagens e a fila, contra a base.

O passo seguinte de cada encomenda decide-se em `services/com/src/dia/accao.ts` e mede-se em
`services/com/tests/dia.test.ts`; aqui, o que so a base diz: que encomendas contam para hoje, quais
entram na fila e por que ordem, quem falta a um pagamento, e que a loja ao lado nao aparece.

As encomendas semeiam-se ja no estado, com os gatilhos delas parados: o caminho ate la mede-se em
`test_preparacao.py` e em `tests_encomendas`. As cobrancas, as declaracoes e as confirmacoes vao
pelas funcoes da base, como em producao.
"""

from __future__ import annotations

import datetime
import json
import unittest
import uuid

from tests import factories
from tests_entrada.encomendas import SEGREDO, TECTO, EncomendasDoCom

LUANDA = datetime.timezone(datetime.timedelta(hours=1))
TOTAL = 1_250_000


class TestPainelDoDia(EncomendasDoCom):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._gatilhos(False)
        cls.addClassCleanup(cls._gatilhos, True)
        cls.sem_preparacao = cls.lancar_com({"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "COM_PREPARACAO": "0"})
        cls.desligado = cls.lancar_com({"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "COM_PAINEL_DO_DIA": "0"})

    @classmethod
    def _gatilhos(cls, ligados: bool) -> None:
        cursor = cls.admin.cursor()
        if ligados:
            for tabela, nome, sempre in cls.gatilhos:
                cursor.execute(f"ALTER TABLE {tabela} ENABLE {'ALWAYS ' if sempre else ''}TRIGGER {nome}")
            return
        cursor.execute("SELECT tgrelid::regclass::text, tgname, tgenabled = 'A' FROM pg_trigger WHERE NOT tgisinternal "
                       "AND tgrelid IN ('platform.orders_mirror'::regclass, 'platform.order_preparations'::regclass, "
                       "'platform.order_deliveries'::regclass)")
        cls.gatilhos = cursor.fetchall()
        for tabela in {t for t, _, _ in cls.gatilhos}:
            cursor.execute(f"ALTER TABLE {tabela} DISABLE TRIGGER USER")

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "COM_PAINEL_DO_DIA": "1", "COM_PREPARACAO": "1", "COM_SAIDA_E_ENTREGA": "1", "KAMBA_DEFINICOES_DA_LOJA": "ligada", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.limites()
        factories.confianca(self.cursor, self.tenant)
        self.conta = self.escrever(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo', 'Transfira para a conta 999.') RETURNING id", (self.tenant,))
        self.dono, self.segunda = (self.confirmador(p, p != "dono") for p in ("dono", "funcionario"))

    def setUp(self) -> None:
        super().setUp()
        self.agora = datetime.datetime.now(datetime.timezone.utc)
        self.meia_noite = self.agora.astimezone(LUANDA).replace(hour=0, minute=0, second=0, microsecond=0)

    # ------------------------------------------------------------- sementes

    def escrever(self, sql: str, valores: tuple) -> str:
        self.cursor.execute(sql, valores)
        return str(self.cursor.fetchone()[0])

    def limites(self, **mais: int) -> None:
        self.cursor.execute("DELETE FROM platform.entitlements WHERE tenant_id = %s", (self.tenant,))
        factories.entitlement(self.cursor, self.tenant, modulo="pagamentos", limites={
            "manual_max_minor": TECTO, "manual_dupla_acima_minor": TECTO, "manual_daily_max_minor": TECTO,
            "manual_max_por_contacto_24h": 10, **mais})

    def confirmador(self, papel: str, segunda: bool) -> str:
        contacto = factories.contacto(self.cursor, self.tenant)
        self.cursor.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo) "
            "VALUES (%s, %s, %s, %s, true)", (self.tenant, contacto, papel, segunda))
        return contacto

    def encomenda(self, estado: str = "paga", ha: float = 1, *, preparacao: str | None = None, contacto: str | None = None,
                  criada: datetime.datetime | None = None, paga: datetime.datetime | None = None, meio: str | None = None,
                  cobranca: str | None = None, modo: str = "levantamento") -> str:
        """Uma encomenda de ha `ha` horas, no estado, com a preparacao e a cobranca que se pedir."""
        criada = criada or self.agora - datetime.timedelta(hours=ha)
        encomenda = self.escrever(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, estado, "
            " criado_at, paga_at, paga_via, meio_pagamento, entrega_modo) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s) "
            "RETURNING id",
            (self.tenant, contacto or self.contacto, f"i-{uuid.uuid4().hex}", TOTAL, json.dumps([]), estado, criada,
             (paga or criada) if estado == "paga" else None, "manual_auditado" if estado == "paga" else None, meio, modo))
        if preparacao is not None:
            self.cursor.execute(
                "INSERT INTO platform.order_preparations (tenant_id, order_id, estado, version, prazo_at, causa, actor_kind, actor_id) "
                "VALUES (%s, %s, %s, 2, %s, 'loja', 'dono', 'ensaio')",
                (self.tenant, encomenda, preparacao, self.agora + datetime.timedelta(hours=1)))
        if cobranca is not None:
            charge = self.escrever(
                "INSERT INTO platform.payment_charges (tenant_id, account_id, provider, metodo, referencia, amount_minor, "
                " valid_until, order_id) VALUES (%s, %s, 'manual', %s, %s, %s, now() + interval '1 day', %s) RETURNING id",
                (self.tenant, self.conta, cobranca, uuid.uuid4().hex, TOTAL, encomenda))
            self.na_base(
                "SELECT platform.append_payment_event(p_charge_id => %s::uuid, p_tipo_evento => 'referencia_emitida', "
                " p_account_id => %s::uuid, p_valor_minor => %s, p_authn_method => 'sistema', p_authn_ok => true, "
                " p_decisao => 'informativo', p_motivo => NULL, p_actor_kind => 'sistema', p_actor_id => NULL, "
                " p_payload => '{}'::jsonb)", charge, self.conta, TOTAL)
        return encomenda

    def entrega(self, encomenda: str, estado: str, prazo: float = 1) -> str:
        """Onde vai a entrega de uma encomenda, com o prazo da loja daqui a `prazo` horas."""
        self.cursor.execute(
            "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, version, saiu_at, prazo_at, falhas, motivo_falha, "
            " recebido_por, entregue_at, actor_kind, actor_id) VALUES (%s, %s, %s, 2, now(), %s, %s, %s, %s, %s, 'dono', 'ensaio')",
            (self.tenant, encomenda, estado, self.agora + datetime.timedelta(hours=prazo), 1 if estado == "falhada" else 0,
             "cliente_ausente" if estado == "falhada" else None, "cliente" if estado == "entregue" else None,
             self.agora if estado == "entregue" else None))
        return encomenda

    def na_base(self, sql: str, *valores) -> None:
        """Uma funcao da base, no contexto da loja."""
        self.cursor.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant,))
        self.cursor.execute(sql, valores)

    def paguei(self, encomenda: str) -> None:
        self.na_base("SELECT platform.manual_declarar(c.id, %s::uuid, %s, NULL) FROM platform.payment_charges c WHERE c.order_id = %s",
                     self.contacto, f"wamid.{uuid.uuid4().hex}", encomenda)

    def recebi(self, encomenda: str, quem: str, valor: int = TOTAL) -> None:
        self.na_base("SELECT platform.pagamento_manual_receber(c.id, %s::uuid, %s, %s) FROM platform.payment_charges c "
                     "WHERE c.order_id = %s", quem, f"wamid.{uuid.uuid4().hex}", valor, encomenda)

    # ------------------------------------------------------------- leituras

    def painel(self, com=None) -> dict:
        codigo, r = self.chamar("day-board", {}, com, actor="dono")
        self.assertEqual(codigo, 200, f"{r}{(com or self.com).diagnostico()}")
        return r["valor"]

    def fila(self, com=None) -> list[tuple[str, str]]:
        return [(e["orderId"], e["accao"]) for e in self.painel(com)["fila"]]

    def accao(self, encomenda: str) -> str | None:
        return dict(self.fila()).get(encomenda)

    # ------------------------------------------------------------- contagens

    def test_o_dia_comeca_a_meia_noite_de_luanda(self) -> None:
        um_segundo = datetime.timedelta(seconds=1)
        ontem, hoje = self.meia_noite - um_segundo, self.meia_noite
        self.encomenda("aguarda_pagamento", criada=ontem)
        self.encomenda("aguarda_pagamento", criada=hoje)
        self.encomenda("cancelada", criada=hoje)
        self.encomenda("paga", criada=ontem, paga=ontem, preparacao="em_preparacao")
        self.encomenda("paga", criada=ontem, paga=hoje, preparacao="em_conferencia")
        self.encomenda("paga", criada=ontem, paga=hoje, preparacao="pronta")
        painel = self.painel()
        self.assertEqual(painel["dia"], self.meia_noite.date().isoformat())
        # As duas do meio contam por agora: o que ontem ficou por pagar continua por pagar.
        self.assertEqual(painel["contagens"], {"encomendas": 2, "pagas": 2, "porPagar": 2, "emPreparacao": 2})

    # ------------------------------------------------------------------ fila

    def test_a_fila_vem_da_mais_antiga_para_a_mais_nova(self) -> None:
        pronta = self.encomenda(ha=30, preparacao="pronta")
        por_confirmar = self.encomenda("aguarda_pagamento", 5, cobranca="manual")
        self.paguei(por_confirmar)
        conferir = self.encomenda(ha=48, preparacao="em_preparacao")
        comecar = self.encomenda(ha=1)
        dar_por_pronta = self.encomenda(ha=3, preparacao="em_conferencia")
        self.encomenda("aguarda_pagamento", 10, cobranca="manual")  # ninguem disse que pagou
        self.encomenda("expirada", 2, preparacao="em_preparacao")
        entregue = self.encomenda("paga", 2, preparacao="pronta")
        self.na_base("UPDATE platform.orders_mirror SET estado = 'entregue', entregue_at = now(), "
                     "entrega_confirmada_por = 'cliente' WHERE id = %s", entregue)
        self.assertEqual(self.fila(), [
            (conferir, "conferir"), (pronta, "entregar"), (por_confirmar, "confirmar_pagamento"),
            (dar_por_pronta, "dar_por_pronta"), (comecar, "comecar")])
        [e] = [e for e in self.painel()["fila"] if e["orderId"] == por_confirmar]
        self.assertEqual((e["estado"], e["totalMinor"], e["aConfirmar"], e["preparacao"]),
                         ("aguarda_pagamento", str(TOTAL), True, None))

    def test_duas_semanas_depois_sai_o_que_nao_comecou_e_o_que_ficou_pronto(self) -> None:
        self.encomenda(ha=24 * 15)
        self.encomenda(ha=24 * 15, preparacao="pronta")
        a_meio = self.encomenda(ha=24 * 15, preparacao="em_preparacao")
        self.assertEqual(self.fila(), [(a_meio, "conferir")])

    def test_se_nao_cabem_todas_ficam_de_fora_as_prontas(self) -> None:
        for i in range(101):
            self.encomenda(ha=100 + i, preparacao="pronta")
        nova = self.encomenda(ha=1)
        painel = self.painel()
        self.assertEqual((len(painel["fila"]), painel["haMais"], painel["fila"][-1]["orderId"]), (100, True, nova))

    def test_em_dinheiro_na_loja_prepara_se_e_so_depois_se_recebe(self) -> None:
        loja = self.encomenda("aguarda_pagamento", 2, cobranca="cod", meio="numerario_loja")
        self.assertEqual(self.accao(loja), "comecar")
        pronta = self.encomenda("aguarda_pagamento", 2, cobranca="cod", meio="numerario_loja", preparacao="pronta")
        self.assertEqual(self.accao(pronta), "confirmar_pagamento")
        entrega = self.encomenda("aguarda_pagamento", 2, cobranca="cod", meio="numerario_entrega", preparacao="pronta", modo="entrega")
        self.assertEqual(self.accao(entrega), "entregar")

    def test_o_que_saiu_fica_ate_a_loja_dizer_como_correu(self) -> None:
        """KAM-408: a caminho e falhada ficam sem prazo, e uma entregue por pagar ate o dinheiro se confirmar."""
        velha = 24 * 20
        dinheiro = {"meio": "numerario_entrega", "cobranca": "cod", "preparacao": "pronta", "modo": "entrega"}
        na_rua = self.entrega(self.encomenda("em_entrega", velha + 5, preparacao="pronta", modo="entrega"), "em_transito")
        na_rua_por_pagar = self.entrega(self.encomenda("aguarda_pagamento", velha + 4, **dinheiro), "em_transito")
        falhou = self.entrega(self.encomenda("entrega_falhada", velha + 3, preparacao="pronta", modo="entrega"), "falhada")
        por_receber = self.entrega(self.encomenda("aguarda_pagamento", velha + 2, **dinheiro), "entregue")
        por_fechar = self.entrega(self.encomenda("paga", velha + 1, preparacao="pronta", modo="entrega"), "entregue")
        fechada = self.entrega(self.encomenda("paga", 3, preparacao="pronta", modo="entrega"), "entregue")
        self.na_base("UPDATE platform.orders_mirror SET estado = 'entregue', entregue_at = now(), "
                     "entrega_confirmada_por = 'cliente' WHERE id = %s", fechada)
        # O cliente deixou de pagar em dinheiro: espera-se por ele, ate dizer que pagou.
        mudou = self.entrega(self.encomenda("aguarda_pagamento", 2, meio="transferencia", cobranca="manual",
                                            preparacao="pronta", modo="entrega"), "falhada")
        esperado = [(na_rua, "dizer_como_correu"), (na_rua_por_pagar, "dizer_como_correu"), (falhou, "voltar_a_entregar"),
                    (por_receber, "confirmar_pagamento"), (por_fechar, "fechar_entrega")]
        self.assertEqual(self.fila(), esperado)
        [e] = [e for e in self.painel()["fila"] if e["orderId"] == falhou]
        self.assertEqual((e["entrega"]["estado"], e["entrega"]["version"], e["entrega"]["motivo"], e["prepara"]),
                         ("falhada", 2, "cliente_ausente", False))
        self.paguei(mudou)
        self.assertEqual(self.fila(), [*esperado, (mudou, "confirmar_pagamento")])
        # Sem a entrega, volta-se ao de antes: as que ainda se preparam, e nenhuma das que sairam.
        self.assertNotIn(na_rua, dict(self.fila(self.sem_preparacao)))

    def test_se_nao_cabem_todas_a_falhada_e_a_atrasada_ficam(self) -> None:
        falhou = self.entrega(self.encomenda("entrega_falhada", 1, preparacao="pronta", modo="entrega"), "falhada")
        atrasada = self.entrega(self.encomenda("em_entrega", 2, preparacao="pronta", modo="entrega"), "em_transito", prazo=-1)
        a_tempo = self.entrega(self.encomenda("em_entrega", 3, preparacao="pronta", modo="entrega"), "em_transito")
        for i in range(100):
            self.encomenda(ha=100 + i, preparacao="pronta")
        fila = dict(self.fila())
        self.assertEqual((len(fila), falhou in fila, atrasada in fila, a_tempo in fila), (100, True, True, False))

    def test_com_o_cancelamento_por_responder_nao_se_manda_entregar(self) -> None:
        encomenda = self.encomenda(preparacao="pronta", modo="entrega")
        self.assertEqual(self.accao(encomenda), "entregar")
        self.cursor.execute("INSERT INTO platform.order_cancel_requests (tenant_id, order_id) VALUES (%s, %s)",
                            (self.tenant, encomenda))
        self.assertEqual(self.accao(encomenda), "responder_cancelamento")

    def test_uma_falta_por_resolver_vem_antes_do_passo(self) -> None:
        encomenda = self.encomenda(preparacao="em_preparacao")
        self.cursor.execute(
            "INSERT INTO platform.order_missing_items (tenant_id, order_id, linhas, valor_minor, actor_kind, actor_id) "
            "VALUES (%s, %s, '[{\"sku\": \"a\"}]'::jsonb, 1, 'dono', 'ensaio')", (self.tenant, encomenda))
        self.assertEqual(self.accao(encomenda), "resolver_falta")
        self.cursor.execute("UPDATE platform.order_missing_items SET resolucao = 'loja_resolveu', resolvida_at = now(), "
                            "resolvida_por = 'ensaio' WHERE order_id = %s", (encomenda,))
        self.assertEqual(self.accao(encomenda), "conferir")

    # ------------------------------------------------------------ pagamentos

    def test_quem_falta_a_um_pagamento(self) -> None:
        self.limites(manual_dupla_acima_minor=TOTAL - 1)
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        self.assertEqual(self.accao(encomenda), "confirmar_pagamento")
        self.recebi(encomenda, self.dono)
        self.assertEqual(self.accao(encomenda), "esperar_segunda_pessoa")
        self.recebi(encomenda, self.segunda)
        self.assertIsNone(self.accao(encomenda), "a cobranca esta paga, e a encomenda espera so pelo COM")

    def test_diz_a_parte_que_a_loja_ja_confirmou(self) -> None:
        """KAM-510. No painel e na pagina da encomenda, e so enquanto falta o resto."""
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")

        def recebido() -> tuple:
            [na_fila] = [e for e in self.painel()["fila"] if e["orderId"] == encomenda]
            codigo, r = self.chamar("get-order", {"order_id": encomenda}, actor="dono")
            self.assertEqual(codigo, 200, r)
            return na_fila["recebidoMinor"], r["valor"].get("recebidoMinor")

        self.paguei(encomenda)
        self.assertEqual(recebido(), (None, None))
        for _ in range(2):  # o mesmo valor outra vez e que o regista
            self.recebi(encomenda, self.dono, TOTAL // 4)
        self.paguei(encomenda)
        self.assertEqual(recebido(), (str(TOTAL // 4),) * 2)
        self.recebi(encomenda, self.dono, TOTAL - TOTAL // 4)
        self.assertIsNone(self.accao(encomenda))

    def test_com_a_cobranca_expirada_nao_pede_o_resto(self) -> None:
        """KAM-510. Entre a cobranca expirar e a encomenda expirar, a base ja recusa a confirmacao do resto."""
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        for _ in range(2):
            self.recebi(encomenda, self.dono, TOTAL // 4)
        ver = lambda: self.chamar("get-order", {"order_id": encomenda}, actor="dono")[1]["valor"]  # noqa: E731
        self.assertEqual(ver()["recebidoMinor"], str(TOTAL // 4))
        self.na_base("UPDATE platform.payment_charges SET estado = 'expirada' WHERE order_id = %s", encomenda)
        self.assertNotIn("recebidoMinor", ver())

    def test_a_recusa_fecha_a_ronda_e_a_declaracao_nova_abre_outra(self) -> None:
        self.limites(manual_dupla_acima_minor=TOTAL - 1)
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        self.recebi(encomenda, self.dono)
        self.na_base("SELECT platform.pagamento_manual_recusar(c.id, %s::uuid, 'wamid.nao') FROM platform.payment_charges c "
                     "WHERE c.order_id = %s", self.dono, encomenda)
        self.assertIsNone(self.accao(encomenda))
        self.paguei(encomenda)
        self.assertEqual(self.accao(encomenda), "confirmar_pagamento")

    def test_uma_declaracao_nova_do_cliente_pede_outra_vez_a_confirmacao(self) -> None:
        self.limites(manual_dupla_acima_minor=TOTAL - 1)
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        self.recebi(encomenda, self.dono)
        self.assertEqual(self.accao(encomenda), "esperar_segunda_pessoa")
        # Sem os pagamentos incompletos, um valor errado da segunda pessoa devolve a palavra ao cliente.
        self.na_base("SELECT platform.manual_confirmar(c.id, %s::uuid, 'wamid.errado', %s) FROM platform.payment_charges c "
                     "WHERE c.order_id = %s", self.segunda, TOTAL - 1, encomenda)
        self.paguei(encomenda)
        self.assertEqual(self.accao(encomenda), "confirmar_pagamento")

    def test_retido_por_um_limite_espera_pela_kamba_e_em_dinheiro_pelo_dono(self) -> None:
        self.limites(manual_daily_max_minor=TOTAL - 1)
        transferencia = self.encomenda("aguarda_pagamento", cobranca="manual")
        dinheiro = self.encomenda("aguarda_pagamento", cobranca="cod")
        for encomenda in (transferencia, dinheiro):
            self.paguei(encomenda)
            self.recebi(encomenda, self.dono)
        self.assertEqual(self.accao(transferencia), "esperar_verificacao")
        self.assertEqual(self.accao(dinheiro), "confirmar_pagamento")

    def test_em_dinheiro_o_limite_que_para_a_segunda_pessoa_nao_volta_ao_dono(self) -> None:
        self.limites(manual_dupla_acima_minor=TOTAL - 1)
        encomenda = self.encomenda("aguarda_pagamento", cobranca="cod", meio="numerario_loja", preparacao="pronta")
        self.recebi(encomenda, self.dono)
        self.limites(manual_dupla_acima_minor=TOTAL - 1, manual_daily_max_minor=TOTAL - 1)
        self.recebi(encomenda, self.segunda)
        self.cursor.execute("SELECT m.decisao FROM platform.manual_confirmations m JOIN platform.payment_charges c ON c.id = m.charge_id "
                            "WHERE c.order_id = %s ORDER BY m.criado_at DESC LIMIT 1", (encomenda,))
        self.assertEqual(self.cursor.fetchone()[0], "retem")
        self.assertEqual(self.accao(encomenda), "esperar_segunda_pessoa")

    def test_o_silencio_da_loja_nao_tira_o_pagamento_da_fila(self) -> None:
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        self.cursor.execute("UPDATE platform.manual_confirmations SET criado_at = now() - interval '30 hours' WHERE tenant_id = %s", (self.tenant,))
        self.na_base("SELECT platform.confirmacao_manual_sem_resposta(c.id) FROM platform.payment_charges c WHERE c.order_id = %s", encomenda)
        self.cursor.execute("SELECT estado FROM platform.payment_charges WHERE order_id = %s", (encomenda,))
        self.assertEqual(self.cursor.fetchone()[0], "emitida")
        self.assertEqual(self.accao(encomenda), "confirmar_pagamento")

    # -------------------------------------------------------------- a venda

    def test_diz_que_um_colega_tem_a_conversa_do_cliente(self) -> None:
        self.encomenda()
        self.assertIs(self.painel()["fila"][0]["comUmColega"], False)
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode) VALUES (%s, %s, %s, 'humano')",
            (self.tenant, self.contacto, factories.canal(self.cursor, self.tenant)))
        self.assertIs(self.painel()["fila"][0]["comUmColega"], True)

    def test_um_estado_da_venda_que_o_painel_nao_conhece_nao_o_parte(self) -> None:
        """KAM-445: o painel le a funcao, e um valor novo dela nao pede codigo aqui."""
        self.encomenda()
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode) VALUES (%s, %s, %s, 'bot')",
            (self.tenant, self.contacto, factories.canal(self.cursor, self.tenant)))
        antes = self.painel()
        self.cursor.execute("SELECT pg_get_functiondef('platform.estado_da_venda(uuid)'::regprocedure)")
        [original] = self.cursor.fetchone()
        self.addCleanup(self.cursor.execute, original)
        for estado, colega in (("'um_estado_por_inventar'", False), ("NULL", False), ("'atendimento_humano'", True)):
            with self.subTest(estado):
                self.cursor.execute(
                    "CREATE OR REPLACE FUNCTION platform.estado_da_venda(p_conversation_id uuid) RETURNS text "
                    f"LANGUAGE sql STABLE SET search_path = pg_catalog, platform AS $$ SELECT {estado}::text $$")
                painel = self.painel()
                self.assertIs(painel["fila"][0]["comUmColega"], colega)
                self.assertEqual(painel["contagens"], antes["contagens"])

    # ------------------------------------------------------ quem ve, e a flag

    def test_a_loja_ao_lado_nao_conta_nem_aparece(self) -> None:
        self.encomenda(preparacao="em_preparacao")
        self.paguei(self.encomenda("aguarda_pagamento", cobranca="manual"))
        self.assertEqual(len(self.fila()), 2)
        self.nova_loja()
        painel = self.painel()
        self.assertEqual(painel["contagens"], {"encomendas": 0, "pagas": 0, "porPagar": 0, "emPreparacao": 0})
        self.assertEqual(painel["fila"], [])

    def test_so_a_loja_e_a_operacao_leem(self) -> None:
        for actor, esperado in (("dono", 200), ("ops", 200), ("agente", 400), ("sistema", 400)):
            self.assertEqual(self.chamar("day-board", {}, actor=actor)[0], esperado, actor)

    def test_sem_a_preparacao_a_fila_e_so_a_dos_pagamentos(self) -> None:
        self.encomenda(preparacao="em_preparacao")
        encomenda = self.encomenda("aguarda_pagamento", cobranca="manual")
        self.paguei(encomenda)
        self.assertEqual(self.fila(self.sem_preparacao), [(encomenda, "confirmar_pagamento")])
        self.assertIsNone(self.painel(self.sem_preparacao)["contagens"]["emPreparacao"])

    def test_sem_a_flag_a_rota_nao_existe(self) -> None:
        self.assertEqual(self.chamar("day-board", {}, self.desligado, actor="dono")[0], 501)


if __name__ == "__main__":
    unittest.main()
