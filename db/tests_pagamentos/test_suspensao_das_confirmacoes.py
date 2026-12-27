"""Parar as confirmacoes de uma loja, ou de uma pessoa: a revisao `0139` e a `db/confirmacoes.py` (KAM-495).

Para-se e retoma-se pela consola do portao do acesso de excepcao, que e como a operacao o faz (KAM-484).

| Propriedade | O que se mede |
|---|---|
| ninguem confirma | as tres portas, a loja e a pessoa, o «nao recebi» e a libertacao de um retido |
| nada se perde | a cobranca nao se mexe, nao expira nem volta a por pagar enquanto durar |
| nada a contorna | o lote, um dono novo, uma segunda pessoa nova, a mesma pessoa com outra ficha |
| ao mesmo tempo | uma confirmacao entra inteira antes, ou e recusada |
| voltar atras | duas pessoas da KAMBA, cada uma com a prova |
| ninguem mais | a app nao para, nao levanta, e nao le a razao |

**O nome conta**: deixa linhas na `audit_log`, que as descidas dos ensaios desta suite recusam. Tem de
correr depois do ultimo deles.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import threading
import time
import uuid
from pathlib import Path
from unittest import mock

import confirmacoes
import ligacao
from tests import factories
from tests.base import alembic, alembic_ok
from tests.portao import na_base, na_consola
from tests_pagamentos.base import VALOR
from tests_pagamentos.test_incompletos import ComIncompletos

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_parar_confirmacoes.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
PARADA = ("rejeita", "confirmacoes_suspensas")


class ComParadas(ComIncompletos):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.dono,))
        self.declarar(self.cobranca, self.cliente, f"d:{uuid.uuid4().hex}")
        self.confirmar(self.cursor, self.tenant)

    def correr(self, *argumentos: str, ambiente: str | None = "staging") -> tuple[int, str]:
        self.confirmar(self.cursor, self.tenant)
        dito = io.StringIO()
        limpo = {n: v for n, v in os.environ.items() if n != "KAMBA_ENV"}
        with (
            mock.patch.dict(os.environ, limpo | ({} if ambiente is None else {"KAMBA_ENV": ambiente}), clear=True),
            contextlib.redirect_stdout(dito),
            contextlib.redirect_stderr(dito),
        ):
            codigo = confirmacoes.main(list(argumentos))
        self.confirmar(self.cursor, self.tenant)
        return codigo, dito.getvalue()

    def na_consola(self, quem: str, *linhas: str) -> tuple[int, str]:
        self.confirmar(self.cursor, self.tenant)
        codigo, texto = na_consola(quem, *linhas)
        self.confirmar(self.cursor, self.tenant)
        return codigo, texto

    def parar(self, pessoa: str | None = None, motivo: str = "o dono ligou, roubaram-lhe o telefone", loja: str | None = None):
        return self.na_consola("ana", f"parar {loja or self.tenant} {pessoa or ''}", motivo)

    def viva(self) -> str:
        self.semente.execute(
            "SELECT id::text FROM platform.payment_confirmation_suspensions WHERE tenant_id = %s AND levantado_at IS NULL",
            (self.tenant,))
        [(suspensao,)] = self.semente.fetchall()
        return suspensao

    def levantar(self, quem: str, suspensao: str | None = None, motivo: str = "veio ao balcao com o cartao novo") -> int:
        return self.na_consola(quem, f"retomar {suspensao or self.viva()}", "presencial", motivo)[0]

    def retomar(self) -> None:
        suspensao = self.viva()
        self.assertEqual([self.levantar("ana", suspensao), self.levantar("rui", suspensao)], [1, 0])

    def pela(self, porta: str, cobranca: str, actor: str, msg: str | None = None, valor: int = VALOR, cursor=None) -> tuple:
        cursor = cursor or self.cursor
        cursor.execute(
            f"SELECT decisao, motivo FROM platform.{porta}(%s, %s, %s, %s)",
            (cobranca, actor, msg or f"p:{uuid.uuid4().hex}", valor))
        return tuple(cursor.fetchone())

    def estado(self, cobranca: str) -> str:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (cobranca,))
        return self.semente.fetchone()[0]

    def suspensas(self, contacto: str | None = None) -> bool:
        self.cursor.execute("SELECT platform.confirmacoes_suspensas(%s::uuid)", (contacto,))
        return self.cursor.fetchone()[0]

    def fundir(self, de: str, para: str) -> None:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.contacts SET merged_into = %s, merged_at = now() WHERE contact_id = %s", (para, de))
        self.addCleanup(
            self.semente.execute, "UPDATE platform.contacts SET merged_into = NULL, merged_at = NULL WHERE contact_id = %s", (de,))


class TestNinguemConfirma(ComParadas):
    """Criterio 1. Um ensaio por porta: a mutacao de cada leitura e apanhada pelo dela."""

    def a_porta_recusa(self, porta: str, cobranca: str, estado: str) -> None:
        # A segunda pessoa sozinha: o dono continua a poder.
        self.assertEqual(self.parar(self.segundo)[0], 0)
        self.assertEqual(self.pela(porta, cobranca, self.segundo), PARADA)
        self.retomar()
        self.assertEqual(self.parar()[0], 0)
        for quem in (self.dono, self.segundo):
            self.assertEqual(self.pela(porta, cobranca, quem), PARADA)
        self.assertEqual(self.estado(cobranca), estado)
        self.assertEqual([f[0] for f in self.fases(cobranca) if f[0] != "declaracao_cliente"], [], "nenhuma fase se escreve")
        self.semente.execute(
            "SELECT count(*), bool_or(authn_ok) FROM platform.payment_events WHERE charge_id = %s "
            "AND tipo_evento = 'confirmacao_manual_registada' AND motivo = 'confirmacoes_suspensas' AND decisao = 'rejeitada'",
            (cobranca,))
        self.assertEqual(tuple(self.semente.fetchone()), (3, False), "cada tentativa fica no ledger")
        self.retomar()
        self.assertEqual(self.pela(porta, cobranca, self.dono), ("confirma", None))
        self.assertEqual(self.estado(cobranca), "paga")

    def test_por_transferencia(self) -> None:
        self.a_porta_recusa("manual_confirmar", self.cobranca, "pendente_confirmacao")

    def test_em_numerario(self) -> None:
        self.a_porta_recusa("numerario_receber", self.numerario, "emitida")

    def test_com_os_pagamentos_incompletos(self) -> None:
        self.a_porta_recusa("pagamento_manual_receber", self.cobranca, "pendente_confirmacao")

    def test_a_que_expirou_tambem_nao_se_confirma(self) -> None:
        self.expirar_a_cobranca(self.numerario)
        self.parar()
        self.assertEqual(self.pela("pagamento_manual_receber", self.numerario, self.dono), PARADA)
        self.assertEqual(self.estado(self.numerario), "expirada")

    def test_como_segunda_pessoa(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono)[0], "exige_segunda")
        self.parar(self.segundo)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.segundo), PARADA)
        self.assertEqual(self.estado(self.cobranca), "pendente_confirmacao")
        self.retomar()
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.segundo)[0], "confirma")
        self.assertEqual(self.estado(self.cobranca), "paga")

    def como_dono(self) -> None:
        """Desde o KAM-497 so a da quem esta como dono na `payment_confirmers`; aqui interessa quem foi parado depois."""
        self.semente.execute(
            "UPDATE platform.payment_confirmers SET papel = 'dono' WHERE contact_id = %s", (self.segundo,))

    def test_a_primeira_de_quem_foi_parado_deixa_de_contar(self) -> None:
        self.como_dono()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        outra = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, outra, papel="funcionario", segunda=True)
        portas = (("manual_confirmar", self.cobranca), ("numerario_receber", self.numerario))
        for porta, cobranca in portas:
            self.assertEqual(self.pela(porta, cobranca, self.segundo)[0], "exige_segunda")
        self.parar(self.segundo)
        # Levantada, tambem nao volta a contar.
        self.retomar()
        for porta, cobranca in portas:
            self.assertEqual(self.pela(porta, cobranca, self.dono)[0], "exige_segunda")
            self.assertEqual(self.pela(porta, cobranca, outra)[0], "confirma")

    def test_nem_com_os_pagamentos_incompletos(self) -> None:
        self.como_dono()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.assertEqual(self.pela("pagamento_manual_receber", self.cobranca, self.segundo)[0], "exige_segunda")
        self.parar(self.segundo)
        self.assertEqual(self.pela("pagamento_manual_receber", self.cobranca, self.dono)[0], "exige_segunda")

    def test_a_mensagem_recusada_nao_paga_depois(self) -> None:
        self.parar()
        for _ in range(2):
            self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono, "wamid.ladrao"), PARADA)
        self.assertEqual(self.estado(self.cobranca), "pendente_confirmacao")
        self.semente.execute(
            "SELECT payload::text FROM platform.payment_events WHERE charge_id = %s AND motivo = 'confirmacoes_suspensas'",
            (self.cobranca,))
        [(guardado,)] = self.semente.fetchall()
        self.assertNotIn("wamid", guardado, "o id do WhatsApp traz o telefone")
        self.retomar()
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono, "wamid.ladrao"), PARADA)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono, "wamid.nova")[0], "confirma")

    def test_a_mensagem_ja_decidida_ouve_o_que_ficou(self) -> None:
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono, "m1")[0], "confirma")
        self.parar()
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono, "m1")[0], "confirma")

    def test_nem_dizer_que_nao_recebeu(self) -> None:
        self.parar()
        self.assertEqual(self.recusar(self.cobranca, self.dono), (False, False))
        self.assertEqual((self.estado(self.cobranca), self.avisos()), ("pendente_confirmacao", []))
        self.retomar()
        self.assertEqual(self.recusar(self.cobranca, self.dono), (True, False))

    def test_um_retido_nao_se_liberta_e_ainda_se_recusa(self) -> None:
        self.dar_limites(self.tenant, manual_daily_max_minor=VALOR - 1)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono)[0], "retem")
        self.parar()
        self.semente.execute(
            "SELECT id::text FROM platform.manual_confirmations WHERE charge_id = %s AND decisao = 'retem'", (self.cobranca,))
        (retida,) = self.semente.fetchone()
        for quem in ("ana", "rui"):
            codigo, texto = self.na_consola(quem, f"libertar {retida}", "visto no extracto")
            self.assertEqual((codigo, "paradas" in texto), (1, True))
        self.assertEqual(self.estado(self.cobranca), "pendente_confirmacao")
        self.semente.execute("SELECT count(*) FROM platform.retained_payment_reviews WHERE confirmacao_id = %s", (retida,))
        self.assertEqual(self.semente.fetchone()[0], 0, "a aprovacao nao fica a espera do fim da suspensao")
        self.assertEqual(self.na_consola("ana", f"recusar {retida}", "nao entrou nada")[0], 0)


class TestNadaSePerde(ComParadas):
    """Criterio 2. Quem pergunta e o `pay`, com o papel dele."""

    def o_pay(self, funcao: str, cobranca: str) -> bool:
        self.confirmar(self.cursor, self.tenant)
        cursor = self.cursor_papel("pay_encomendas", self.tenant)
        cursor.execute(f"SELECT platform.{funcao}(%s)", (cobranca,))
        devolvido = cursor.fetchone()[0]
        self.confirmar(cursor, self.tenant)
        return devolvido

    def em_conversa(self, cobranca: str) -> bool:
        return self.o_pay("cobranca_manual_em_conversa", cobranca)

    def por_responder(self) -> bool:
        return self.o_pay("confirmacao_manual_por_responder", self.cobranca)

    def passar(self, horas: int) -> None:
        """O relogio da base nao se mexe: a suspensao e que recua."""
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.payment_confirmation_suspensions SET levantado_at = levantado_at - make_interval(hours => %s) "
            "WHERE tenant_id = %s", (horas, self.tenant))

    def test_uma_cobranca_vencida_nao_expira_enquanto_dura_nem_nas_24_horas_seguintes(self) -> None:
        self.assertFalse(self.em_conversa(self.numerario))
        self.parar(self.segundo)
        self.assertFalse(self.em_conversa(self.numerario), "com o dono a confirmar, o prazo corre")
        self.retomar()
        self.parar()
        self.assertTrue(self.em_conversa(self.numerario))
        self.retomar()
        self.assertTrue(self.em_conversa(self.numerario))
        self.passar(25)
        self.assertFalse(self.em_conversa(self.numerario))

    def test_a_loja_da_mais_tempo_e_a_cobranca_nao_expira_ate_la(self) -> None:
        """KAM-411: o prazo da cobranca nao se muda; o da encomenda passa a contar, e so por pagar."""
        def passar_a(de: str, para: str) -> None:
            self.confirmar(self.cursor, self.tenant)
            self.semente.execute(
                "WITH mudada AS (UPDATE platform.orders_mirror o SET estado = %s, version = o.version + 1 "
                "                  FROM platform.payment_charges c WHERE c.id = %s AND o.id = c.order_id "
                "                RETURNING o.tenant_id, o.id, o.version) "
                "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind, actor_id) "
                "SELECT tenant_id, id, %s, %s, version, 'ensaio', 'sistema', 'com' FROM mudada",
                (para, self.numerario, de, para))

        def prolongar(ate: str) -> bool:
            self.confirmar(self.cursor, self.tenant)
            self.semente.execute(
                f"UPDATE platform.orders_mirror o SET prolongada_ate = {ate} FROM platform.payment_charges c "
                " WHERE c.id = %s AND o.id = c.order_id", (self.numerario,))
            return self.em_conversa(self.numerario)

        passar_a("criada", "aguarda_pagamento")
        self.assertFalse(self.em_conversa(self.numerario))
        self.assertTrue(prolongar("now() + interval '6 hours'"))
        self.assertFalse(prolongar("now() - interval '1 minute'"))
        prolongar("now() + interval '6 hours'")
        passar_a("aguarda_pagamento", "cancelada")
        self.assertFalse(self.em_conversa(self.numerario), "uma cancelada nao se prolonga")
        prolongar("NULL")  # senao a descida da revisao recusa nos outros ensaios desta suite

    def test_quem_ja_disse_que_pagou_nao_ouve_que_a_loja_nao_respondeu(self) -> None:
        self.envelhecer(self.cobranca, 30)
        self.assertTrue(self.por_responder())
        self.parar()
        self.assertFalse(self.por_responder())
        self.assertFalse(self.o_pay("confirmacao_manual_sem_resposta", self.cobranca))
        self.assertEqual(self.expirar(self.cobranca), [], "nem pela porta da 0032")
        self.assertEqual((self.estado(self.cobranca), self.avisos()), ("pendente_confirmacao", []))
        self.retomar()
        self.assertFalse(self.por_responder(), "a loja tem 23 h para responder")
        self.passar(24)
        self.assertTrue(self.por_responder())


class TestNadaAContorna(ComParadas):
    """Criterio 3."""

    def lote(self, sql: str, *valores: object) -> object:
        self.confirmar(self.cursor, self.tenant)
        conexao = ligacao.ligar("batch")
        try:
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            cursor.execute(sql, valores)
            devolvido = cursor.fetchone()[0]
            conexao.commit()
            return devolvido
        finally:
            conexao.close()

    def painel(self, sql: str, *valores: object) -> object:
        self.confirmar(self.cursor, self.tenant)
        cursor = self.cursor_papel("identity", self.tenant)
        cursor.execute(sql, valores)
        devolvido = cursor.fetchone()[0]
        self.confirmar(cursor, self.tenant)
        return devolvido

    def test_o_lote_e_um_dono_novo(self) -> None:
        self.parar()
        novo = self.criar_contacto(self.tenant)
        self.semente.execute("UPDATE platform.contacts SET papel = 'cliente' WHERE contact_id = %s", (self.dono,))
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (novo,))
        self.lote("SELECT platform.confirmador_do_dono()")
        self.semente.execute("SELECT ativo FROM platform.payment_confirmers WHERE contact_id = %s", (novo,))
        self.assertTrue(self.semente.fetchone()[0], "o lote escreve-o, e a leitura e que o para")
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, novo), PARADA)

    def test_a_pessoa_parada_que_passa_a_dono_para_a_loja(self) -> None:
        self.parar(self.segundo)
        self.assertFalse(self.suspensas())
        self.semente.execute("UPDATE platform.contacts SET papel = 'cliente' WHERE contact_id = %s", (self.dono,))
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (self.segundo,))
        self.assertTrue(self.suspensas(), "o painel, a venda e os prazos leem daqui")
        self.envelhecer(self.cobranca, 30)
        pay = self.cursor_papel("pay_encomendas", self.tenant)
        pay.execute(
            "SELECT platform.cobranca_manual_em_conversa(%s), platform.confirmacao_manual_por_responder(%s)",
            (self.numerario, self.cobranca))
        self.assertEqual(list(pay.fetchone()), [True, False])
        self.confirmar(pay, self.tenant)

    def test_o_dono_sozinho_para_a_loja_toda(self) -> None:
        codigo, texto = self.parar(self.dono)
        self.assertEqual((codigo, "ninguem confirma" in texto), (0, True))
        self.assertTrue(self.suspensas())
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.segundo), PARADA)

    def test_registar_uma_segunda_pessoa(self) -> None:
        pedir, resumo = "SELECT platform.confirmador_pedir(%s)", uuid.uuid4().hex * 2
        self.assertTrue(self.painel(pedir, resumo))
        nova = self.criar_contacto(self.tenant)
        self.cursor.execute("SELECT platform.confirmador_provar(%s, %s)", (resumo, nova))
        self.assertEqual(self.cursor.fetchone()[0], "provado")
        self.parar()
        self.semente.execute(
            "SELECT id::text, estado FROM platform.payment_confirmer_requests WHERE tenant_id = %s", (self.tenant,))
        pedido, estado = self.semente.fetchone()
        self.assertEqual(estado, "cancelado", "o aviso dele foi para um WhatsApp que pode estar roubado")
        self.assertFalse(self.painel(pedir, uuid.uuid4().hex * 2))
        # Um que estivesse vencido, escrito a mao, tambem nao se regista.
        self.semente.execute(
            "UPDATE platform.payment_confirmer_requests SET estado = 'em_espera', prazo = now() - interval '1 hour' WHERE id = %s", (pedido,))
        self.assertIsNone(self.lote("SELECT platform.confirmador_registar(%s)", pedido))
        self.semente.execute("SELECT count(*) FROM platform.payment_confirmers WHERE contact_id = %s", (nova,))
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_a_pessoa_parada_nao_se_regista_outra_vez_e_outra_pode(self) -> None:
        self.parar(self.segundo)
        self.assertTrue(self.painel("SELECT platform.confirmador_pedir(%s)", uuid.uuid4().hex * 2))
        self.semente.execute(
            "UPDATE platform.payment_confirmer_requests SET estado = 'em_espera', contact_id = %s, "
            "prazo = now() - interval '1 hour' WHERE tenant_id = %s RETURNING id::text", (self.segundo, self.tenant))
        (pedido,) = self.semente.fetchone()
        # Com o aviso ao dono ja saido: sem a leitura, voltava a ficar activa.
        canal = factories.canal(self.semente, self.tenant)
        try:
            self.semente.execute(
                "WITH v AS (INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) "
                "  VALUES (%s, %s, %s) RETURNING tenant_id, contact_id, channel_id, id) "
                "INSERT INTO platform.outbound_messages "
                "  (tenant_id, contact_id, channel_id, conversation_id, idempotency_key, kind, state) "
                "SELECT v.tenant_id, v.contact_id, v.channel_id, v.id, %s, 'service', 'sent' FROM v",
                (self.tenant, self.dono, canal, f"segunda_pessoa:{pedido}:aviso_ao_dono:2026-12-24"))
            self.assertEqual(self.lote("SELECT platform.confirmador_registar(%s)", pedido), "cancelado")
        finally:
            for tabela in ("outbound_messages", "conversations", "tenant_channels"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    def test_a_mesma_pessoa_com_outra_ficha(self) -> None:
        outra = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, outra, papel="funcionario", segunda=True)
        self.parar(self.segundo)
        self.assertFalse(self.suspensas(outra))
        self.fundir(self.segundo, outra)
        self.assertTrue(self.suspensas(outra))
        self.assertFalse(self.suspensas(self.dono))

    def test_retirar_nao_conta_a_pessoa_parada_como_a_outra(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        outra = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, outra, papel="funcionario", segunda=True)
        self.parar(outra)
        retirar = "SELECT platform.confirmador_retirar(%s, 'dono')"
        self.assertEqual(self.painel(retirar, self.segundo), "com_pagamentos")
        self.retomar()
        self.assertEqual(self.painel(retirar, self.segundo), "retirado")


class TestAoMesmoTempo(ComParadas):
    def suspender(self, conexao) -> None:
        """Pela funcao, para ficar com a transaccao aberta."""
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        cursor.execute("SELECT platform.confirmacoes_suspender(NULL, 'roubaram o telefone', 'ana')")

    def test_a_suspensao_espera_pela_confirmacao_a_meio_e_a_seguinte_e_recusada(self) -> None:
        self.assertEqual(self.pela("numerario_receber", self.numerario, self.dono)[0], "confirma")
        feito: list[str] = []

        def fio() -> None:
            conexao = ligacao.ligar("breakglass")
            try:
                self.suspender(conexao)
                feito.append("suspensa")
                conexao.commit()
            finally:
                conexao.close()

        parar = threading.Thread(target=fio)
        parar.start()
        time.sleep(1)
        self.assertEqual(feito, [], "a confirmacao entrou antes: a suspensao espera por ela")
        self.confirmar(self.cursor, self.tenant)
        parar.join(20)
        self.assertEqual((feito, self.estado(self.numerario)), (["suspensa"], "paga"))
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono), PARADA)

    def test_a_confirmacao_espera_pela_suspensao_a_meio_e_le_a(self) -> None:
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        self.suspender(conexao)
        lido: list[tuple] = []
        outro = self.cursor_papel("app", self.tenant)

        def fio() -> None:
            lido.append(self.pela("numerario_receber", self.numerario, self.dono, cursor=outro))

        confirmar = threading.Thread(target=fio)
        confirmar.start()
        time.sleep(1)
        self.assertEqual(lido, [])
        conexao.commit()
        confirmar.join(20)
        self.assertEqual(lido, [PARADA])
        self.confirmar(outro, self.tenant)


class TestOComando(ComParadas):
    """Criterios 7 e 8, e o que o comando recusa."""

    def test_parar_outra_vez_nao_muda_nada_e_di_lo(self) -> None:
        self.assertEqual(self.parar()[0], 0)
        primeira = self.viva()
        codigo, texto = self.parar(motivo="outra razao qualquer")
        self.assertEqual((codigo, "ja estava parada" in texto, self.viva()), (0, True, primeira))
        self.assertIn("roubaram-lhe o telefone", self.correr("ver")[1])

    def test_sem_motivo_loja_ou_pessoa_nao_para_nada(self) -> None:
        for motivo in ("ok", "x" * 301, "liguei ao 923 456 789"):
            self.assertEqual(self.parar(motivo=motivo)[0], 64, motivo[:20])
        self.assertEqual(self.parar(loja=str(uuid.uuid4()))[0], 1)
        self.assertEqual(self.parar(self.cliente)[0], 1, "um cliente nao confirma")
        self.assertEqual(self.parar(str(uuid.uuid4()))[0], 1)
        self.assertEqual(self.correr("ver", self.tenant)[1].splitlines()[0], "nada parado.")
        self.assertIn(self.segundo, self.correr("ver", self.tenant)[1])

    def test_ver_mostra_os_pagamentos_por_confirmar_sem_o_valor(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.semente.execute(
            "SELECT o.numero_publico FROM platform.orders_mirror o JOIN platform.payment_charges c ON c.order_id = o.id "
            "WHERE c.id = %s", (self.cobranca,))
        (numero,) = self.semente.fetchone()
        self.assertNotIn("primeira confirmacao", self.correr("ver", self.tenant)[1])
        self.pela("manual_confirmar", self.cobranca, self.dono)
        dito = self.correr("ver", self.tenant)[1].split("por confirmar:")[1]
        self.assertRegex(dito, rf"{numero}  ha .*  ja teve uma primeira confirmacao")
        self.assertNotIn(str(VALOR // 100), dito)

    def test_parar_outra_vez_anula_a_aprovacao_de_levantar(self) -> None:
        self.parar()
        self.assertEqual(self.levantar("ana"), 1)
        codigo, texto = self.parar(motivo="roubaram outra vez")
        self.assertEqual((codigo, "deixou de contar" in texto), (0, True))
        self.assertIn("nada mudou", self.parar()[1])
        self.assertEqual(self.levantar("eva"), 1, "uma so nao levanta")
        self.assertTrue(self.suspensas())
        self.semente.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity_id LIKE '%%:aprovacao_anulada'", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], 1)

    def test_levantar_pede_duas_pessoas_e_a_prova_de_cada_uma(self) -> None:
        self.parar()
        suspensao = self.viva()
        self.assertEqual([self.levantar("ana"), self.levantar("ana")], [1, 1])
        self.assertTrue(self.suspensas())
        self.assertIn("ana (presencial, veio ao balcao", self.correr("ver")[1])
        levantar = "SELECT platform.confirmacoes_levantar(%s, 'disse que sim', %s, %s)"
        self.assertEqual(na_base(self.tenant, levantar, suspensao, "chamada", " ANA "), "falta_outra_pessoa")
        self.assertEqual(self.na_consola("rui", f"retomar {suspensao}", "whatsapp", "disse que sim")[0], 64)
        for prova in ("whatsapp", None):
            with self.assertRaisesRegex(Exception, "payment_confirmation_suspensions_levantado_prova_ck"):
                na_base(self.tenant, levantar, suspensao, prova, "rui")
        self.assertEqual(self.levantar("rui"), 0)
        self.assertFalse(self.suspensas())
        self.assertEqual(self.levantar("eva", suspensao), 1, "ja levantada")
        self.assertEqual(self.levantar("eva", str(uuid.uuid4())), 1)

    def test_a_auditoria_diz_quem_e_quando(self) -> None:
        self.parar()
        suspensao = self.viva()
        self.retomar()
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id, payload_hash IS NOT NULL FROM platform.audit_log "
            "WHERE tenant_id = %s AND entity = 'payment_confirmation_suspensions' ORDER BY id", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [
            ("staff", quem, "settings.update", f"{suspensao}:{passo}", True)
            for quem, passo in (("ana", "suspensa"), ("ana", "levantar_aprovado"), ("rui", "levantada"))])
        self.semente.execute(
            "SELECT motivo, aprovado_motivo, levantado_motivo FROM platform.payment_confirmation_suspensions WHERE id = %s", (suspensao,))
        self.assertTrue(all(self.semente.fetchone()), "e porque")

    def test_so_corre_em_dev_e_staging(self) -> None:
        for ambiente in ("prod", None, "producao"):
            with self.subTest(ambiente=ambiente):
                codigo, texto = self.correr("ver", ambiente=ambiente)
                self.assertEqual((codigo, "acesso de excepcao" in texto), (1, True))

    def test_procurar_a_loja(self) -> None:
        self.semente.execute("SELECT nome FROM platform.tenants WHERE id = %s", (self.tenant,))
        self.assertIn(self.tenant, self.correr("lojas", self.semente.fetchone()[0].upper())[1])

    def test_a_app_e_o_painel_so_sabem_se_esta_parada(self) -> None:
        self.parar()
        for papel in ("app", "identity"):
            cursor = self.cursor_papel(papel, self.tenant)
            cursor.execute("SELECT platform.confirmacoes_suspensas(NULL)")
            self.assertTrue(cursor.fetchone()[0])
            for sql in (
                "SELECT motivo FROM platform.payment_confirmation_suspensions",
                "SELECT platform.confirmacoes_suspender(NULL, 'motivo qualquer', 'ana')",
                f"SELECT platform.confirmacoes_levantar('{self.viva()}', 'motivo qualquer', 'chamada', 'ana')",
                "SELECT platform.confirmacoes_suspensas_trancar(NULL)",
                f"SELECT platform.confirmacao_parada('{self.cobranca}', '{self.dono}', 1, 'm')",
            ):
                cursor.execute("SAVEPOINT s")
                with self.subTest(papel=papel, sql=sql[:60]), self.assertRaisesRegex(Exception, "42501"):
                    cursor.execute(sql)
                cursor.execute("ROLLBACK TO SAVEPOINT s")

    def test_outra_loja_nao_para(self) -> None:
        outra = self.criar_tenant()
        self.parar()
        cursor = self.cursor_papel("app", outra)
        cursor.execute("SELECT platform.confirmacoes_suspensas(%s::uuid)", (self.dono,))
        self.assertFalse(cursor.fetchone()[0])


class TestADescida(ComParadas):
    def test_recusa_com_uma_loja_parada_e_repoe_os_corpos(self) -> None:
        corpos = (
            "SELECT string_agg(md5(pg_get_functiondef(p.oid)), ',' ORDER BY p.oid::regprocedure::text) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'platform' AND p.prokind = 'f'")
        self.parar()
        self.assertNotEqual(alembic("downgrade", ANTES).returncode, 0)
        alembic_ok("upgrade", "head")  # as de cima desceram antes de esta recusar
        self.assertTrue(self.suspensas())
        self.addCleanup(alembic_ok, "upgrade", "head")
        # A recusada ja desceu as revisoes que vieram depois da `0139`.
        alembic_ok("upgrade", "head")
        self.retomar()
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(corpos)
        antes = self.semente.fetchone()[0]
        alembic_ok("downgrade", ANTES)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono)[0], "confirma")
        self.confirmar(self.cursor, self.tenant)
        alembic_ok("upgrade", "head")
        self.semente.execute(corpos)
        self.assertEqual(self.semente.fetchone()[0], antes)

