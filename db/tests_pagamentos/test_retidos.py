"""Os pagamentos retidos por um limite: a revisao `0129` e a `db/retidos.py` (KAM-433).

Decide-se pela consola do portao do acesso de excepcao, que e como a operacao o faz (KAM-484). A lista e a da
`db/retidos.py`.

| Propriedade | O que se mede |
|---|---|
| duas pessoas | a primeira regista e nao paga; a mesma, escrita de outra forma, nao conta |
| o caminho de sempre | a fase, o G8, o ledger e o evento sao os da confirmacao da loja |
| os limites nao mudam | acima do limiar, falta a segunda pessoa da loja; a seguinte volta a reter |
| recusar da saida | transferencia e numerario voltam a poder ser confirmados |
| o que mudou entretanto | quem saiu da loja, o que a loja ja resolveu, duas decisoes ao mesmo tempo |
| o que falta | uma parte ja recebida, o que chega a mais, a que expirou, e o cliente avisado (KAM-403) |
| ninguem mais | nem a app escreve, nem a lista mostra o que nao esta retido |
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import threading
import uuid
from pathlib import Path
from unittest import mock

import ligacao
import retidos
from tests.portao import na_base, na_consola
from tests.base import ComBase, alembic_ok
from tests_pagamentos.base import VALOR
from tests_pagamentos.test_incompletos import ComIncompletos
from tests_pagamentos.test_numerario import ComNumerario

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_pagamentos_retidos.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)


class ComRetido(ComNumerario):
    """Uma transferencia confirmada pelo dono e retida pelo limite diario."""

    limites = {"manual_daily_max_minor": VALOR - 1}

    def setUp(self) -> None:
        super().setUp()
        self.dar_limites(self.tenant, **self.limites)
        self.declarar(self.cobranca, self.cliente, f"d:{uuid.uuid4().hex}")
        self.retida = self.reter(self.dono)

    def reter(self, actor: str) -> str:
        self.assertEqual(
            tuple(self.confirmar_manual(self.cobranca, actor, f"c:{uuid.uuid4().hex}", VALOR)[3:5]), ("retem", "limite_diario")
        )
        return self.ultima(self.cobranca)

    def ultima(self, cobranca: str) -> str:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            # So as retidas: a declaracao do cliente, na mesma transaccao, tem a mesma hora.
            "SELECT id::text FROM platform.manual_confirmations WHERE charge_id = %s AND decisao = 'retem' "
            "ORDER BY criado_at DESC LIMIT 1", (cobranca,))
        return self.semente.fetchone()[0]

    def listar(self, ambiente: str = "staging") -> tuple[int, str]:
        self.confirmar(self.cursor, self.tenant)
        dito = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"KAMBA_ENV": ambiente}),
            contextlib.redirect_stdout(dito),
            contextlib.redirect_stderr(dito),
        ):
            return retidos.main(["listar"]), dito.getvalue()

    def decidir(self, comando: str, quem: str, retida: str | None = None, motivo: str = "valor visto no extracto") -> int:
        # O que a app tem aberto confirma-se antes; e a hora da fase seguinte e a do principio da transaccao:
        # outra, depois da decisao.
        self.confirmar(self.cursor, self.tenant)
        codigo, _ = na_consola(quem, f"{comando} {retida or self.retida}", motivo)
        self.confirmar(self.cursor, self.tenant)
        return codigo

    def pela_base(self, decisao: str, quem: str, motivo: str = "valor visto no extracto") -> str:
        self.confirmar(self.cursor, self.tenant)
        return na_base(
            self.tenant, "SELECT platform.retido_decidir(%s, %s, %s, %s)", self.retida, decisao, motivo, quem)

    def libertar(self, retida: str | None = None) -> tuple[int, int]:
        return self.decidir("libertar", "ana", retida), self.decidir("libertar", "rui", retida)

    def estado(self, cobranca: str | None = None) -> str:
        self.semente.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (cobranca or self.cobranca,))
        return self.semente.fetchone()[0]

    def na_lista(self, retida: str | None = None) -> bool:
        return (retida or self.retida) in self.listar()[1]


class TestLibertar(ComRetido):
    def test_duas_pessoas_e_o_caminho_da_confirmacao_de_sempre(self) -> None:
        self.assertTrue(self.na_lista())
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        # A mesma pessoa outra vez, ou escrita de outra forma, continua a ser uma.
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        self.assertEqual(self.pela_base("liberta", "  ANA "), "falta_outra_pessoa")
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertIn("ana (valor visto no extracto)", self.listar()[1])
        self.assertEqual(self.decidir("libertar", "rui"), 0)
        self.assertEqual(self.estado(), "paga")
        self.assertEqual(self.fases(self.cobranca)[-1], ("confirmacao", True, "libertado_pela_kamba", VALOR))
        self.assertEqual(self.eventos(self.cobranca)[-1], "pagamento_confirmado")
        self.semente.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tipo = 'payment.manual_confirmed' AND tenant_id = %s", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], 1)
        # Quem confirma continua a ser a pessoa da loja.
        self.semente.execute(
            "SELECT actor_id::text FROM platform.payment_events WHERE charge_id = %s AND tipo_evento = 'pagamento_confirmado'", (self.cobranca,))
        self.assertEqual(self.semente.fetchone()[0], self.dono)
        self.assertFalse(self.na_lista())
        self.assertEqual(self.decidir("libertar", "eva"), 1, "ja decidida")

    def test_quem_ja_nao_confirma_na_loja_nao_paga_por_esta_via(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_confirmers SET ativo = false WHERE tenant_id = %s AND contact_id = %s", (self.tenant, self.dono))
        self.assertEqual(self.libertar(), (1, 1))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.decidir("recusar", "ana"), 0)

    def test_o_que_a_loja_resolveu_entretanto_ja_nao_se_decide(self) -> None:
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        self.dar_limites(self.tenant)
        self.assertEqual(self.confirmar_manual(self.cobranca, self.dono, "amanha", VALOR)[3], "confirma")
        self.assertEqual(self.decidir("libertar", "rui"), 1)
        self.assertEqual(self.eventos(self.cobranca).count("pagamento_confirmado"), 1)

    def test_repetir_a_mesma_confirmacao_nao_recomeca_a_conta_nem_perde_a_aprovacao(self) -> None:
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = criado_at - interval '5 hours' WHERE charge_id = %s", (self.cobranca,))
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        self.reter(self.dono)
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        cursor = lote.cursor()
        cursor.execute(
            "SELECT confirmacao_id::text, now() - retido_at > interval '4 hours' FROM platform.pagamentos_retidos() "
            "WHERE charge_id = %s", (self.cobranca,))
        self.assertEqual([tuple(x) for x in cursor.fetchall()], [(self.retida, True)])
        self.assertEqual(self.decidir("libertar", "rui"), 0)
        self.assertEqual(self.estado(), "paga")

    def test_um_valor_errado_que_a_devolveu_nao_volta_a_lista_quando_expira(self) -> None:
        self.assertEqual(self.confirmar_manual(self.cobranca, self.dono, "errado", VALOR - 1)[3], "rejeita")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.estado(), "emitida")
        self.semente.execute(
            "UPDATE platform.payment_charges SET valid_until = now() - interval '1 hour' WHERE id = %s", (self.cobranca,))
        self.cursor.execute(
            "SELECT estado_novo FROM platform.append_payment_event(p_charge_id => %s, p_tipo_evento => 'cobranca_expirada', "
            "p_account_id => %s, p_valor_minor => 1, p_authn_method => 'sistema', p_authn_ok => true, "
            "p_decisao => 'informativo', p_motivo => NULL, p_actor_kind => 'sistema')", (self.cobranca, self.conta))
        self.assertEqual(self.cursor.fetchone()[0], "expirada")
        self.assertFalse(self.na_lista())
        self.assertEqual(self.decidir("libertar", "ana"), 1)

    def test_duas_libertacoes_ao_mesmo_tempo_dao_um_pagamento(self) -> None:
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        partida, codigos = threading.Barrier(2), []

        def fio(quem: str) -> None:
            partida.wait()
            codigos.append(na_consola(quem, f"libertar {self.retida}", "visto no extracto")[0])

        fios = [threading.Thread(target=fio, args=(q,)) for q in ("rui", "eva")]
        for f in fios:
            f.start()
        for f in fios:
            f.join()
        self.assertEqual(sorted(codigos), [0, 1])
        self.assertEqual(self.eventos(self.cobranca).count("pagamento_confirmado"), 1)

    def test_em_numerario_tambem_e_o_valor_errado_nao_a_tira_da_lista(self) -> None:
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[1], "retem")
        retida = self.ultima(self.numerario)
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR - 1)[1], "rejeita")
        self.assertTrue(self.na_lista(retida))
        self.assertEqual(self.libertar(retida), (1, 0))
        self.assertEqual(self.estado(self.numerario), "paga")


class TestQuemComprouComOutraFicha(ComRetido):
    """A ficha com que se comprou fundiu-se na de quem confirma: e a mesma pessoa (M-1)."""

    def fundir(self, de: str, para: str) -> None:
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "UPDATE platform.contacts SET merged_into = %s, merged_at = now() WHERE contact_id = %s", (para, de))
        # Os contactos apagam-se no fim, e a `contacts_merged_fk` nao os larga fundidos.
        self.addCleanup(
            self.semente.execute, "UPDATE platform.contacts SET merged_into = NULL, merged_at = NULL WHERE contact_id = %s", (de,))

    def test_a_retida_dela_so_se_recusa(self) -> None:
        self.fundir(self.cliente, self.dono)
        self.assertEqual(self.libertar(), (1, 1))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.decidir("recusar", "ana"), 0)

    def test_a_ficha_de_quem_confirmou_ja_fundida_so_se_recusa(self) -> None:
        self.fundir(self.dono, self.cliente)
        self.assertEqual(self.libertar(), (1, 1))
        self.assertEqual(self.decidir("recusar", "ana"), 0)

    def test_nenhuma_das_tres_portas_a_deixa_confirmar(self) -> None:
        self.dar_limites(self.tenant)
        self.fundir(self.cliente, self.segundo)
        self.semente.execute(
            "SELECT o.contact_id::text FROM platform.orders_mirror o JOIN platform.payment_charges c ON c.order_id = o.id "
            "WHERE c.id = %s", (self.numerario,))
        self.fundir(self.semente.fetchone()[0], self.segundo)
        self.assertEqual(
            tuple(self.confirmar_manual(self.cobranca, self.segundo, "propria", VALOR)[3:5]), ("rejeita", "cliente_nao_confirma"))
        self.assertEqual(self.receber(self.numerario, self.segundo, VALOR)[1:3], ("rejeita", "cliente_nao_confirma"))
        self.cursor.execute(
            "SELECT decisao, motivo FROM platform.pagamento_manual_receber(%s, %s, %s, %s)", (self.cobranca, self.segundo, "outra", VALOR))
        self.assertEqual(tuple(self.cursor.fetchone()), ("rejeita", "cliente_nao_confirma"))
        # E o dono, que e outra pessoa, continua a poder.
        self.declarar(self.cobranca, self.cliente, "outra vez")
        self.assertEqual(self.confirmar_manual(self.cobranca, self.dono, "do dono", VALOR)[3], "confirma")
        self.confirmar(self.cursor, self.tenant)


class TestAcimaDoLimiar(ComRetido):
    """Libertar levanta o limite diario, e nao a regra das duas pessoas da loja."""

    limites = {"manual_daily_max_minor": VALOR - 1, "manual_dupla_acima_minor": VALOR - 1}

    def test_falta_a_segunda_pessoa_e_a_dela_tambem_se_retem_e_liberta(self) -> None:
        self.assertEqual(self.libertar(), (1, 0))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.semente.execute(
            "SELECT decisao FROM platform.manual_confirmations WHERE charge_id = %s ORDER BY criado_at DESC LIMIT 1", (self.cobranca,))
        self.assertEqual(self.semente.fetchone()[0], "exige_segunda")
        self.assertFalse(self.na_lista())
        # O limite continua la: a segunda tambem fica retida, e so entao se paga.
        self.retida = self.reter(self.segundo)
        self.assertEqual(self.libertar(), (1, 0))
        self.assertEqual((self.estado(), self.fases(self.cobranca)[-1][0]), ("paga", "segunda_aprovacao"))

    def test_quem_perdeu_a_segunda_aprovacao_nao_paga(self) -> None:
        self.libertar()
        self.retida = self.reter(self.segundo)
        self.semente.execute(
            "UPDATE platform.payment_confirmers SET pode_segunda_aprovacao = false WHERE tenant_id = %s AND contact_id = %s",
            (self.tenant, self.segundo))
        self.assertEqual(self.libertar(), (1, 1))
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_em_numerario_a_recusa_fecha_a_ronda_e_o_dono_volta_a_poder(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[1], "exige_segunda")
        self.dar_limites(self.tenant, **self.limites)
        self.assertEqual(self.receber(self.numerario, self.segundo, VALOR)[1], "retem")
        self.assertEqual(self.decidir("recusar", "ana", self.ultima(self.numerario)), 0)
        self.assertEqual(self.estado(self.numerario), "emitida")
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.assertEqual(self.receber(self.numerario, self.dono, VALOR)[1], "exige_segunda")
        self.assertEqual(self.receber(self.numerario, self.segundo, VALOR)[0], "paga")
        # Concluida, para nao prender a descida das revisoes (ver o `test_numerario`).
        self.confirmar(self.cursor, self.tenant)


class TestRecusar(ComRetido):
    def test_uma_pessoa_chega_e_o_cliente_pode_dizer_outra_vez_que_pagou(self) -> None:
        self.assertEqual(self.decidir("libertar", "ana"), 1)
        self.assertEqual(self.decidir("recusar", "ana"), 0, "quem aprovou pode mudar de ideias")
        self.assertEqual(self.estado(), "emitida")
        self.assertEqual(self.fases(self.cobranca)[-1], ("rejeicao", True, "recusado_pela_kamba", VALOR))
        self.assertEqual(self.eventos(self.cobranca)[-1], "confirmacao_manual_rejeitada")
        self.assertFalse(self.na_lista())
        self.assertEqual(self.decidir("libertar", "rui"), 1, "a aprovacao antiga nao paga o que se recusou")
        self.dar_limites(self.tenant)
        self.declarar(self.cobranca, self.cliente, "outra-vez")
        self.assertEqual(self.confirmar_manual(self.cobranca, self.dono, "c2", VALOR)[3], "confirma")


class TestOPagamentoPorConcluir(ComRetido, ComIncompletos):
    """Com o KAM-403: retem a `pagamento_manual_receber`, sobre o que falta pagar."""

    limites = {}

    def reter(self, actor: str) -> str:
        return ""  # cada ensaio retem o seu

    def retem(self, valor: int, cobranca: str | None = None, vezes: int = 1, **limites: int) -> str:
        cobranca = cobranca or self.cobranca
        self.dar_limites(self.tenant, **{"manual_daily_max_minor": VALOR - 1, **limites})
        for _ in range(vezes):
            decisao = self.receber(cobranca, self.dono, valor)[1]
            self.confirmar(self.cursor, self.tenant)
        self.assertEqual(decisao, "retem")
        return self.ultima(cobranca)

    def test_o_que_falta_depois_de_uma_parte_paga(self) -> None:
        self.assertEqual(self.duas_vezes(self.cobranca, self.dono, VALOR // 4)[1], "parcial")
        self.assertEqual(self.libertar(self.retem(VALOR - VALOR // 4)), (1, 0))
        self.assertEqual((self.estado(), self.avisos("order.refund_requested")), ("paga", []))

    def test_o_que_chegou_a_mais_pede_a_devolucao_so_da_sobra(self) -> None:
        self.assertEqual(self.libertar(self.retem(VALOR + 700, vezes=2)), (1, 0))
        self.assertEqual(self.estado(), "paga")
        self.assertEqual([a["valor_minor"] for a in self.avisos("order.refund_requested")], [700])

    def test_quem_corrigiu_a_primeira_nao_paga_sozinho(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self.receber(self.cobranca, self.dono, VALOR + 700)
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.receber(self.cobranca, self.dono, VALOR + 700)[1], "exige_segunda")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual(self.libertar(self.retem(VALOR, manual_dupla_acima_minor=VALOR - 1)), (1, 0))
        self.assertEqual((self.estado(), self.fases(self.cobranca)[-1][0]), ("pendente_confirmacao", "confirmacao"))

    def test_a_recusa_avisa_o_cliente_e_a_situacao_diz_o_mesmo(self) -> None:
        self.assertEqual(self.decidir("recusar", "ana", self.retem(VALOR)), 0)
        self.assertEqual(self.situacao(self.cobranca), ("recusado", 0, VALOR))
        self.assertEqual(self.avisos(), [{"order_id": self.encomenda, "desfecho": "recusado"}])

    def test_a_que_expirou_liberta_se_no_prazo(self) -> None:
        self.expirar_a_cobranca(self.numerario)
        retida = self.retem(VALOR, self.numerario)
        self.assertTrue(self.na_lista(retida))
        self.assertEqual(self.libertar(retida), (1, 0))
        self.assertEqual(self.estado(self.numerario), "paga")

    def test_recusar_a_que_expirou_nao_a_reabre_nem_escreve_ao_cliente(self) -> None:
        self.expirar_a_cobranca(self.numerario)
        codigo, dito = na_consola("ana", f"recusar {self.retem(VALOR, self.numerario)}", "nao entrou nada")
        self.confirmar(self.cursor, self.tenant)
        self.assertEqual((codigo, "fica fechado" in dito), (0, True))
        self.assertEqual(self.estado(self.numerario), "expirada")
        self.assertEqual(self.avisos(), [], "o pedido ja fechou: nao ha o que tentar outra vez")

    def test_a_que_expirou_acima_do_limiar_so_se_recusa(self) -> None:
        self.expirar_a_cobranca(self.numerario)
        retida = self.retem(VALOR, self.numerario, manual_dupla_acima_minor=VALOR - 1)
        self.assertEqual(self.libertar(retida), (1, 1))
        self.assertEqual(self.estado(self.numerario), "expirada")
        self.assertEqual(self.decidir("recusar", "rui", retida), 0)


class TestAsPortas(ComRetido):
    def test_o_motivo_o_nome_e_o_id(self) -> None:
        for motivo in ("ok", "x" * 301, "liguei ao 923 456 789", "liguei ao 923-456-789", "IBAN 0040.0000.1234"):
            with self.subTest(motivo=motivo[:30]):
                self.assertEqual(self.decidir("recusar", "ana", motivo=motivo), 64)
                with self.assertRaisesRegex(Exception, "retained_payment_reviews_motivo_ck"):
                    self.pela_base("recusa", "ana", motivo)
        with self.assertRaisesRegex(Exception, "retained_payment_reviews_operador_ck"):
            self.pela_base("recusa", "  ")
        self.assertEqual(self.decidir("recusar", "ana", str(uuid.uuid4())), 1)
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_a_app_nao_decide_nem_ve(self) -> None:
        for sql in (
            f"SELECT platform.retido_decidir('{self.retida}', 'recusa', 'motivo', 'ana')",
            "SELECT * FROM platform.pagamentos_retidos()",
            "SELECT * FROM platform.retained_payment_reviews",
        ):
            with self.subTest(sql=sql[:40]):
                self.cursor.execute("SAVEPOINT p")
                with self.assertRaisesRegex(Exception, "42501"):
                    self.cursor.execute(sql)
                self.cursor.execute("ROLLBACK TO SAVEPOINT p")
        lote = self.ligar("batch").cursor()
        for sql in (
            "INSERT INTO platform.retained_payment_reviews (tenant_id, confirmacao_id, decisao, operador, motivo) "
            f"VALUES ('{self.tenant}', '{self.retida}', 'liberta', 'ana', 'motivo')",
            # Quem tem a credencial do lote escolhia o nome (KAM-484).
            f"SELECT platform.retido_decidir('{self.retida}', 'recusa', 'motivo', 'ana')",
        ):
            with self.subTest(sql=sql[:40]), self.assertRaisesRegex(Exception, "42501"):
                lote.execute(sql)
            lote.connection.rollback()

    def test_noutra_loja_nao_se_decide(self) -> None:
        self.assertEqual(
            na_base(self.criar_tenant(), "SELECT platform.retido_decidir(%s, 'recusa', 'motivo', 'ana')", self.retida),
            "nao_retido")

    def test_a_lista_so_se_le_em_dev_e_staging(self) -> None:
        codigo, texto = self.listar("prod")
        self.assertEqual((codigo, self.retida in texto, "acesso de excepcao" in texto), (1, False, True))


class TestADescida(ComBase):
    """Sem sementes: uma transaccao aberta sobre as tabelas prendia o `DROP`."""

    def test_desce_e_volta_com_as_funcoes_de_antes_como_estavam(self) -> None:
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        conexao.autocommit = True
        cursor = conexao.cursor()

        def corpos() -> list[str]:
            cursor.execute(
                "SELECT pg_get_functiondef(f) FROM unnest(ARRAY["
                "'platform.numerario_receber(uuid, uuid, text, bigint)'::regprocedure, "
                "'platform.cobranca_situacao(uuid)'::regprocedure]) f")
            return [linha[0] for linha in cursor.fetchall()]

        com_a_recusa = corpos()
        self.assertEqual([c.count("recusado_pela_kamba") for c in com_a_recusa], [1, 2])
        alembic_ok("downgrade", ANTES)
        try:
            self.assertEqual([c.count("recusado_pela_kamba") for c in corpos()], [0, 0])
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(corpos(), com_a_recusa)
