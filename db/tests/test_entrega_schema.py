"""A revisao da saida e da entrega contra a base (KAM-408), e a resposta do cliente (KAM-675).

O que so uma base prova: os passos que se dao, a encomenda que se entrega, o registo de cada passo
com quem o deu, o que fica preso enquanto a entrega esta em curso, o isolamento entre lojas e a
descida. O percurso com os processos esta em `db/tests_entrada/test_entrega.py`.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

ENTREGAS, REGISTO = "platform.order_deliveries", "platform.order_delivery_log"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_saida_e_entrega.py")
[DA_RESPOSTA] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_o_cliente_recebeu.py")
[ANTES_DA_RESPOSTA] = re.findall(r'^down_revision = "(\d+)"$', DA_RESPOSTA.read_text(encoding="utf-8"), re.M)
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
SAIR = (
    f"INSERT INTO {ENTREGAS} (tenant_id, order_id, estado, prazo_at, actor_kind, actor_id) "
    "VALUES (%s, %s, 'em_transito', now() + interval '1 hour', 'dono', 'dono-1')"
)
LEVANTAR = (
    f"INSERT INTO {ENTREGAS} (tenant_id, order_id, estado, recebido_por, actor_kind, actor_id) "
    "VALUES (%s, %s, 'entregue', 'cliente', 'dono', 'dono-1')"
)
PASSOS = {
    "entregue": "estado = 'entregue', recebido_por = 'outra_pessoa', motivo_falha = NULL",
    "falhada": "estado = 'falhada', motivo_falha = 'cliente_ausente'",
    "em_transito": (
        "estado = 'em_transito', motivo_falha = NULL, nova_data = NULL, novo_periodo = NULL, "
        "prazo_at = now() + interval '1 hour'"
    ),
    "reagendada": "nova_data = current_date + 1, novo_periodo = 'manha', actor_kind = 'agente'",
}


def passo(nome: str, mais: int = 1) -> str:
    return f"UPDATE {ENTREGAS} SET {PASSOS[nome]}, version = version + {mais} WHERE order_id = %s"


def encomenda(cursor, tenant: str, meio: str | None = "numerario_entrega", modo: str = "entrega", pronta: bool = True) -> str:
    """Uma encomenda a espera do pagamento, com a preparacao acabada."""
    cursor.execute(
        "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
        "  meio_pagamento, entrega_modo) VALUES (%s, %s, %s, 100, '[{\"sku\": \"a\"}]'::jsonb, %s, %s) RETURNING id::text",
        (tenant, factories.contacto(cursor, tenant), uuid.uuid4().hex, meio, modo))
    ident = cursor.fetchone()[0]
    cursor.execute(
        "UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1, "
        "expira_at = now() + interval '1 day' WHERE id = %s", (ident,))
    cursor.execute(
        "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, causa, actor_kind, actor_id, version) "
        "VALUES (%s, %s, 'criada', 'aguarda_pagamento', 'ensaio', 'ops', 'ops-1', 2)", (tenant, ident))
    cursor.execute(
        "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) "
        "VALUES (%s, %s, now(), 'loja', 'dono', 'dono-1')", (tenant, ident))
    if pronta:
        cursor.execute(
            "UPDATE platform.order_preparations SET estado = 'pronta', version = 2 WHERE order_id = %s", (ident,))
    return ident


class TestEntrega(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant, self.outra = factories.tenant(self.admin), factories.tenant(self.admin)

    def nova(self, **como) -> str:
        return encomenda(self.admin, self.tenant, **como)

    def saida(self, *passos: str) -> str:
        ident = self.nova()
        self.admin.execute(SAIR, (self.tenant, ident))
        for nome in passos:
            self.admin.execute(passo(nome), (ident,))
        return ident

    def recusa(self, sql: str, valores: tuple, restricao: str) -> None:
        """Falha pela restricao com este nome: varias dao o mesmo SQLSTATE."""
        self.admin.execute("SAVEPOINT recusa")
        try:
            with self.assertRaises(pg8000.dbapi.DatabaseError) as capturado:
                self.admin.execute(sql, valores)
        finally:
            self.admin.execute("ROLLBACK TO SAVEPOINT recusa")
        self.assertIn(restricao, str(capturado.exception))

    # ------------------------------------------------------------- os passos

    def test_so_se_dao_os_passos_da_entrega(self) -> None:
        for ate, para, mais in (
            ((), "em_transito", 1),
            ((), "reagendada", 1),
            ((), "entregue", 2),
            ((), "entregue", 0),
            (("falhada",), "entregue", 1),
            (("falhada", "reagendada"), "reagendada", 1),
            (("entregue",), "em_transito", 1),
        ):
            with self.subTest(ate=ate, para=para, mais=mais):
                self.recusa(passo(para, mais), (self.saida(*ate),), "order_deliveries_passo_ck")

    def test_uma_entregue_so_se_corrige_por_pagar(self) -> None:
        ident = self.saida("entregue")
        self.admin.execute("SAVEPOINT por_pagar")
        self.admin.execute(passo("falhada").replace("version = ", "recebido_por = NULL, version = ", 1), (ident,))
        self.admin.execute(f"SELECT estado, falhas, entregue_at FROM {ENTREGAS} WHERE order_id = %s", (ident,))
        # Nao foi outra ida a rua: nao conta para as falhas que passam a conversa a um colega.
        self.assertEqual(tuple(self.admin.fetchone()), ("falhada", 0, None))
        self.admin.execute("ROLLBACK TO SAVEPOINT por_pagar")
        self.admin.execute("UPDATE platform.orders_mirror SET estado = 'paga', version = version + 1, paga_at = now(), "
                           "paga_via = 'manual_auditado' WHERE id = %s", (ident,))
        self.recusa(passo("falhada").replace("version = ", "recebido_por = NULL, version = ", 1), (ident,), "order_deliveries_passo_ck")

    def test_uma_entrega_sai_e_um_levantamento_levanta_se(self) -> None:
        self.recusa(LEVANTAR, (self.tenant, self.nova()), "order_deliveries_passo_ck")
        self.recusa(SAIR, (self.tenant, self.nova(meio="numerario_loja", modo="levantamento")), "order_deliveries_passo_ck")

    def test_so_se_entrega_o_que_esta_pronto(self) -> None:
        self.recusa(SAIR, (self.tenant, self.nova(pronta=False)), "order_deliveries_pronta_ck")

    def test_por_pagar_so_sai_em_numerario_na_entrega(self) -> None:
        # Um levantamento por pagar nao se da por levantado.
        self.recusa(LEVANTAR, (self.tenant, self.nova(meio="numerario_loja", modo="levantamento")), "order_deliveries_encomenda_ck")
        # Quem mudou de meio depois de pronta paga antes de ela sair.
        mudou = self.nova()
        self.admin.execute("UPDATE platform.orders_mirror SET meio_pagamento = 'transferencia' WHERE id = %s", (mudou,))
        self.recusa(SAIR, (self.tenant, mudou), "order_deliveries_encomenda_ck")
        expirada = self.nova()
        self.admin.execute(
            "UPDATE platform.orders_mirror SET estado = 'expirada', version = version + 1 WHERE id = %s", (expirada,))
        self.recusa(SAIR, (self.tenant, expirada), "order_deliveries_encomenda_ck")

    def test_cada_estado_diz_se_por_inteiro(self) -> None:
        ident = self.saida()
        for sql in (
            "estado = 'entregue'",
            "estado = 'falhada'",
            "estado = 'falhada', motivo_falha = 'chuva'",
            "estado = 'entregue', recebido_por = 'o vizinho'",
            "estado = 'falhada', motivo_falha = 'outro', recebido_por = 'cliente'",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(
                    VIOLACAO_DE_CHECK, self.admin, f"UPDATE {ENTREGAS} SET {sql}, version = version + 1 WHERE order_id = %s", (ident,))
        self.admin.execute(passo("falhada"), (ident,))
        for sql in ("nova_data = current_date", "nova_data = current_date, novo_periodo = 'madrugada'"):
            with self.subTest(sql=sql):
                self.assertErroSql(
                    VIOLACAO_DE_CHECK, self.admin, f"UPDATE {ENTREGAS} SET {sql}, version = version + 1 WHERE order_id = %s", (ident,))

    def test_as_falhas_contam_se_e_cada_passo_fica_no_registo(self) -> None:
        ident = self.saida("falhada", "reagendada", "em_transito", "falhada", "em_transito", "entregue")
        self.admin.execute(f"SELECT falhas, version, entregue_at IS NOT NULL FROM {ENTREGAS} WHERE order_id = %s", (ident,))
        self.assertEqual(tuple(self.admin.fetchone()), (2, 7, True))
        self.admin.execute(
            f"SELECT version, de, para, motivo_falha, recebido_por, novo_periodo, actor_kind FROM {REGISTO} "
            "WHERE order_id = %s ORDER BY version", (ident,))
        self.assertEqual([tuple(l) for l in self.admin.fetchall()], [
            (1, None, "em_transito", None, None, None, "dono"),
            (2, "em_transito", "falhada", "cliente_ausente", None, None, "dono"),
            (3, "falhada", "falhada", "cliente_ausente", None, "manha", "agente"),
            (4, "falhada", "em_transito", None, None, None, "agente"),
            (5, "em_transito", "falhada", "cliente_ausente", None, None, "agente"),
            (6, "falhada", "em_transito", None, None, None, "agente"),
            (7, "em_transito", "entregue", None, "outra_pessoa", None, "agente"),
        ])

    # ------------------------------------------- o que fica preso a entrega

    def test_a_caminho_a_encomenda_nao_se_cancela_nao_expira_nem_muda_de_meio(self) -> None:
        for ate, presa in (((), True), (("entregue",), True), (("falhada",), False)):
            ident = self.saida(*ate)
            for sql in ("estado = 'cancelada', version = version + 1", "estado = 'expirada', version = version + 1",
                        "meio_pagamento = 'transferencia'"):
                with self.subTest(ate=ate, sql=sql):
                    mudar = f"UPDATE platform.orders_mirror SET {sql} WHERE id = %s"
                    if presa:
                        self.recusa(mudar, (ident,), "orders_mirror_entrega_em_curso_ck")
                    else:
                        self.admin.execute("SAVEPOINT solta")
                        self.admin.execute(mudar, (ident,))
                        self.admin.execute("ROLLBACK TO SAVEPOINT solta")

    def test_a_cobranca_nao_expira_enquanto_a_entrega_esta_em_curso(self) -> None:
        por_pagar, solta = self.saida(), self.nova()
        factories.confianca(self.admin, self.tenant)
        factories.contexto(self.admin, self.tenant)
        for ident, presa in ((solta, False), (por_pagar, True)):
            cobranca = self.cobranca(ident)
            self.admin.execute("SELECT platform.cobranca_manual_em_conversa(%s)", (cobranca,))
            self.assertIs(self.admin.fetchone()[0], presa)
            sql = "UPDATE platform.payment_charges SET estado = 'expirada' WHERE id = %s"
            if presa:
                self.recusa(sql, (cobranca,), "payment_charges_entrega_em_curso_ck")
            else:
                self.admin.execute(sql, (cobranca,))

    def test_uma_falhada_espera_tres_dias_ou_pelo_dia_combinado(self) -> None:
        for ate, dias, data, em_curso in (
            (("falhada",), 2, None, True),
            (("falhada",), 4, None, False),
            (("falhada", "reagendada"), 4, 0, True),
            (("falhada", "reagendada"), 4, -1, False),
            ((), 30, None, True),
            (("entregue",), 30, None, True),
        ):
            with self.subTest(ate=ate, dias=dias, data=data):
                ident = self.saida(*ate)
                self.admin.execute(f"ALTER TABLE {ENTREGAS} DISABLE TRIGGER order_deliveries_guardada")
                self.admin.execute(
                    f"UPDATE {ENTREGAS} SET mudada_at = now() - make_interval(days => %s), "
                    "nova_data = CASE WHEN nova_data IS NULL THEN NULL "
                    "  ELSE (now() AT TIME ZONE 'Africa/Luanda')::date + %s::integer END WHERE order_id = %s",
                    (dias, data or 0, ident))
                self.admin.execute(f"ALTER TABLE {ENTREGAS} ENABLE ALWAYS TRIGGER order_deliveries_guardada")
                self.admin.execute("SELECT platform.entrega_em_curso(%s, %s)", (self.tenant, ident))
                self.assertIs(self.admin.fetchone()[0], em_curso)

    def test_quem_mudou_de_meio_depois_da_falha_ja_nao_segura_a_cobranca(self) -> None:
        ident = self.saida("falhada")
        for meio, em_curso in (("numerario_entrega", True), ("transferencia", False)):
            self.admin.execute("UPDATE platform.orders_mirror SET meio_pagamento = %s WHERE id = %s", (meio, ident))
            self.admin.execute("SELECT platform.entrega_em_curso(%s, %s)", (self.tenant, ident))
            self.assertIs(self.admin.fetchone()[0], em_curso, meio)

    def cobranca(self, encomenda_id: str) -> str:
        # A conta e uma por loja: cada cobranca abre a sua noutra que ja nao recebe.
        self.admin.execute("UPDATE platform.payment_accounts SET estado = 'revogado' WHERE tenant_id = %s", (self.tenant,))
        self.admin.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado) VALUES ('pme', %s, 'manual', gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo') RETURNING id::text", (self.tenant,))
        conta = self.admin.fetchone()[0]
        self.admin.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, provider, account_id, metodo, amount_minor, valid_until) "
            "VALUES (%s, %s, 'manual', %s, 'cod', 100, now()) RETURNING id::text", (self.tenant, encomenda_id, conta))
        return self.admin.fetchone()[0]

    # ----------------------------------------------- a resposta do cliente (KAM-675)

    def escreveu(self, ident: str, ate: str = "1 hour") -> None:
        """O cliente da encomenda escreveu, e a janela de 24 horas acaba daqui a `ate`."""
        self.admin.execute("SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", (ident,))
        contacto = self.admin.fetchone()[0]
        self.admin.execute("SELECT merged_into::text FROM platform.contacts WHERE contact_id = %s", (contacto,))
        contacto = self.admin.fetchone()[0] or contacto
        self.admin.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, now() - interval '1 hour', now() + %s::interval)",
            (self.tenant, contacto, factories.canal(self.admin, self.tenant), ate))

    def resposta(self, ident: str) -> tuple:
        self.admin.execute(
            f"SELECT recebeu, respondeu_at IS NOT NULL, version, estado, actor_kind FROM {ENTREGAS} WHERE order_id = %s", (ident,))
        return tuple(self.admin.fetchone())

    def test_a_resposta_escreve_se_com_a_hora_e_sem_ser_um_passo(self) -> None:
        ident = self.saida("entregue")
        self.assertEqual(self.resposta(ident)[:2], (None, False))
        self.escreveu(ident)
        for recebeu in (False, True):
            self.admin.execute(f"UPDATE {ENTREGAS} SET recebeu = %s WHERE order_id = %s", (recebeu, ident))
            self.assertEqual(self.resposta(ident), (recebeu, True, 2, "entregue", "dono"))
        self.admin.execute(f"SELECT count(*) FROM {REGISTO} WHERE order_id = %s", (ident,))
        self.assertEqual(self.admin.fetchone()[0], 2)

    def test_so_se_responde_a_uma_entrega_feita_e_so_muda_a_resposta(self) -> None:
        for passos in ((), ("falhada",)):
            ident = self.saida(*passos)
            self.escreveu(ident)
            self.recusa(f"UPDATE {ENTREGAS} SET recebeu = true WHERE order_id = %s", (ident,), "order_deliveries_recebeu_ck")
        ident = self.saida("entregue")
        self.escreveu(ident)
        self.recusa(f"UPDATE {ENTREGAS} SET recebeu = true, actor_id = 'x' WHERE order_id = %s", (ident,), "order_deliveries_recebeu_ck")
        self.admin.execute(f"UPDATE {ENTREGAS} SET recebeu = true WHERE order_id = %s", (ident,))
        self.recusa(f"UPDATE {ENTREGAS} SET recebeu = NULL WHERE order_id = %s", (ident,), "order_deliveries_recebeu_ck")
        # A hora e da base, tambem para quem a tenta escrever a parte.
        self.admin.execute(f"UPDATE {ENTREGAS} SET respondeu_at = '2000-01-01' WHERE order_id = %s RETURNING respondeu_at > '2026-01-01'", (ident,))
        self.assertIs(self.admin.fetchone()[0], True)

    def test_sem_a_janela_do_cliente_aberta_ninguem_responde_por_ele(self) -> None:
        sql = f"UPDATE {ENTREGAS} SET recebeu = true WHERE order_id = %s"
        calado, antigo, fundido = (self.saida("entregue") for _ in range(3))
        self.recusa(sql, (calado,), "order_deliveries_janela_ck")
        self.escreveu(antigo, "-1 minute")
        self.recusa(sql, (antigo,), "order_deliveries_janela_ck")
        # O contacto fundiu-se noutro: a conversa e do que ficou.
        self.admin.execute(
            "UPDATE platform.contacts SET merged_into = %s, merged_at = now() WHERE contact_id = (SELECT contact_id FROM platform.orders_mirror WHERE id = %s)",
            (factories.contacto(self.admin, self.tenant), fundido))
        self.escreveu(fundido)
        self.admin.execute(sql, (fundido,))
        self.assertIs(self.resposta(fundido)[0], True)

    def test_a_loja_que_corrige_a_entrega_nao_apaga_o_que_o_cliente_disse(self) -> None:
        ident = self.saida("entregue")
        self.escreveu(ident)
        self.admin.execute(f"UPDATE {ENTREGAS} SET recebeu = false WHERE order_id = %s", (ident,))
        self.admin.execute(f"SELECT respondeu_at FROM {ENTREGAS} WHERE order_id = %s", (ident,))
        [quando] = self.admin.fetchone()
        self.admin.execute(passo("falhada").replace("version = ", "recebido_por = NULL, version = ", 1), (ident,))
        self.assertEqual(self.resposta(ident)[:2], (None, False))
        self.admin.execute(f"SELECT para, recebeu, respondeu_at FROM {REGISTO} WHERE order_id = %s ORDER BY version", (ident,))
        self.assertEqual(
            [tuple(linha) for linha in self.admin.fetchall()],
            [("em_transito", None, None), ("entregue", None, None), ("falhada", False, quando)])

    # ----------------------------------------------------------- o isolamento

    def test_a_loja_do_lado_nao_le_nem_escreve(self) -> None:
        minha, dela = self.saida("falhada"), encomenda(self.admin, self.outra)
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute("SET LOCAL ROLE kamba_app")
        for contexto, quantas in ((self.tenant, (1, 2)), (self.outra, (0, 0)), (None, (0, 0))):
            factories.contexto(self.admin, contexto)
            for tabela, n in zip((ENTREGAS, REGISTO), quantas, strict=True):
                with self.subTest(contexto=contexto, tabela=tabela):
                    self.admin.execute(f"SELECT count(*) FROM {tabela}")
                    self.assertEqual(self.admin.fetchone()[0], n)
        factories.contexto(self.admin, self.outra)
        self.admin.execute("SELECT platform.entrega_em_curso(%s, %s)", (self.tenant, minha))
        self.assertIs(self.admin.fetchone()[0], False)
        factories.contexto(self.admin, self.tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, SAIR, (self.outra, dela))
        # Uma encomenda de outra loja nao sai em nome desta.
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, SAIR, (self.tenant, dela))
        for sql in (
            f"UPDATE {ENTREGAS} SET falhas = 0", f"UPDATE {ENTREGAS} SET respondeu_at = now()", f"UPDATE {ENTREGAS} SET entregue_at = now()", f"UPDATE {REGISTO} SET actor_id = 'x'", f"UPDATE {REGISTO} SET recebeu = true",
            f"DELETE FROM {ENTREGAS}", f"DELETE FROM {REGISTO}",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self.admin.execute("RESET ROLE")


class TestDowngrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    def setUp(self) -> None:
        self.conexao = ligacao.ligar("admin")
        self.addCleanup(self.conexao.close)
        self.c = self.conexao.cursor()

    def estado(self) -> tuple:
        self.c.execute(
            "SELECT to_regclass(%s) IS NOT NULL, to_regclass(%s) IS NOT NULL, "
            "  (SELECT count(*) FROM pg_proc WHERE proname LIKE 'order\\_deliveries\\_%%' OR proname = 'entrega_em_curso'), "
            "  (SELECT count(*) FROM pg_trigger WHERE tgname LIKE '%%entrega\\_em\\_curso'), "
            "  (SELECT prosrc LIKE '%%entrega_em_curso%%' FROM pg_proc WHERE proname = 'cobranca_manual_em_conversa'), "
            "  (SELECT count(*) FROM platform.evt_subscricoes WHERE tipo = 'order.delivery_changed')",
            (ENTREGAS, REGISTO))
        lido = tuple(self.c.fetchone())
        self.conexao.commit()
        return lido

    def test_desce_e_volta(self) -> None:
        em_cima = (True, True, 6, 2, True, 1)
        self.assertEqual(self.estado(), em_cima)
        alembic_ok("downgrade", ANTES)
        try:
            self.assertEqual(self.estado(), (False, False, 0, 0, False, 0))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(), em_cima)

    def corpo(self) -> tuple:
        self.c.execute(
            "SELECT string_agg(prosrc, '' ORDER BY proname), (SELECT count(*) FROM information_schema.columns "
            " WHERE table_schema = 'platform' AND table_name IN ('order_deliveries', 'order_delivery_log')) "
            "FROM pg_proc WHERE proname IN ('order_deliveries_guardar', 'order_deliveries_registar')")
        lido = tuple(self.c.fetchone())
        self.conexao.commit()
        return lido

    def test_a_da_resposta_desce_repoe_a_guarda_e_volta(self) -> None:
        corpo, colunas = em_cima = self.corpo()
        alembic_ok("downgrade", ANTES_DA_RESPOSTA)
        try:
            antes, sem = self.corpo()
            self.assertEqual((sem, "recebeu" in antes), (colunas - 4, False))
            self.assertIn("recebeu", corpo)
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self.corpo(), em_cima)

    def test_recusa_se_ha_entregas(self) -> None:
        self.recusa_com(SAIR, ANTES, "ha 1 entrega(s)")

    def test_a_da_resposta_recusa_se_algum_cliente_respondeu(self) -> None:
        self.recusa_com(None, ANTES_DA_RESPOSTA, "ha 1 resposta(s) de clientes")

    def recusa_com(self, sair: str | None, ate: str, texto: str) -> None:
        tenant = factories.tenant(self.c)
        ident = encomenda(self.c, tenant)
        self.c.execute(
            "SELECT tgname FROM pg_trigger WHERE tgrelid = 'platform.order_state_log'::regclass AND NOT tgisinternal")
        self.do_registo = [linha[0] for linha in self.c.fetchall()]
        self.c.execute(sair or SAIR, (tenant, ident))
        if sair is None:
            self.c.execute(passo("entregue"), (ident,))
            self.c.execute(
                "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) "
                "SELECT tenant_id, contact_id, %s, now(), now() + interval '1 hour' FROM platform.orders_mirror WHERE id = %s",
                (factories.canal(self.c, tenant), ident))
            self.c.execute(f"UPDATE {ENTREGAS} SET recebeu = true WHERE order_id = %s", (ident,))
        self.conexao.commit()
        try:
            corrida = alembic("downgrade", ate)
            self.assertNotEqual(corrida.returncode, 0)
            self.assertIn(texto, corrida.stdout + corrida.stderr)
        finally:
            # Uma encomenda, ou um contacto, deixados aqui paravam as descidas dos outros ensaios da suite.
            self.c.execute("ALTER TABLE platform.order_state_log DISABLE TRIGGER USER")
            for tabela in (REGISTO, ENTREGAS, "platform.order_preparation_log", "platform.order_preparations",
                           "platform.order_state_log"):
                self.c.execute(f"DELETE FROM {tabela} WHERE order_id = %s", (ident,))
            for gatilho in self.do_registo:
                self.c.execute(f"ALTER TABLE platform.order_state_log ENABLE ALWAYS TRIGGER {gatilho}")
            self.c.execute("DELETE FROM platform.orders_mirror WHERE id = %s", (ident,))
            for tabela in ("conversations", "tenant_channels", "contacts"):
                self.c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
            self.conexao.commit()
            # Cada revisao desce na sua transaccao: a recusa de uma deixa as de cima ja descidas.
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
