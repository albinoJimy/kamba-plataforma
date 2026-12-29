"""Quem decide pagamentos e a chave com que entrou, e nao o nome que escreve (KAM-484, revisao `0142`).

O que cada decisao faz mede-se no `test_retidos.py` e no `test_suspensao_das_confirmacoes.py`. Aqui mede-se
quem a pode tomar, o rasto que deixa, e o descarte de um `payment.*` da fila de mortos.

| Propriedade | O que se mede |
|---|---|
| quem e | vem da linha da chave; sem ela a sessao nao abre; nenhum comando a recebe |
| duas pessoas | duas chaves da mesma pessoa contam uma vez, tambem com as duas ao mesmo tempo |
| um so caminho | a credencial do lote nao executa, nao aprova e nao descarta |
| o rasto | `breakglass.action` antes de correr, e sem ela nao corre; a decisao na cadeia da loja |
| o que se le | de todas as lojas, pela funcao; as tabelas continuam fechadas |

**O nome conta**: deixa linhas na `audit_log`, que as descidas dos ensaios desta suite recusam. Tem de
correr depois do ultimo deles.
"""

from __future__ import annotations

import io
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import dlq
import ligacao
from tests.base import alembic_ok
from tests.portao import base_do_ensaio, bg, na_base, na_consola
from tests_pagamentos.base import VALOR
from tests_pagamentos.test_suspensao_das_confirmacoes import ComParadas

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_quem_decide_pagamentos.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

#: Duas chaves publicas descartaveis, e a impressao que o `ssh-keygen -lf` lhes deu: as do `test_breakglass.py`.
CHAVE_1 = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMEzBWUe09ym3vyLX3dhSWmeb6eE8UtgunLtsIrgmF9y"
IMPRESSAO_1 = "SHA256:OmmXHchDo5AU/LdJfYTu56Ywd0O16y/MvtNjs3qrHvA"
CHAVE_2 = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGg7OWYiMRPBxgQ/68OUk8/Xfhw4Q5CLE/jVfKevuWhA"
IMPRESSAO_2 = "SHA256:0K4CaFDug4O/H/mZWA9YfzAlYZizK4YgMMktrNU8FrM"

DESCARTAR = "SELECT platform.dlq_descartar_pagamento(%s, %s, %s)"
MOTIVO = "o banco devolveu o valor"


class ComPortao(ComParadas):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.semente.execute, "DELETE FROM platform.events_dlq WHERE consumer LIKE 'um-so-portao-%%'")
        self.addCleanup(
            self.semente.execute,
            "DELETE FROM platform.evt_dlq_aprovacoes a USING platform.events_dlq d "
            "WHERE a.dlq_id = d.id AND d.consumer LIKE 'um-so-portao-%%'")

    def reter(self) -> str:
        self.dar_limites(self.tenant, manual_daily_max_minor=VALOR - 1)
        self.assertEqual(self.pela("manual_confirmar", self.cobranca, self.dono)[0], "retem")
        self.confirmar(self.cursor, self.tenant)
        self.semente.execute(
            "SELECT id::text FROM platform.manual_confirmations WHERE charge_id = %s AND decisao = 'retem'", (self.cobranca,))
        return self.semente.fetchone()[0]

    def morto(self, tipo: str = "payment.confirmed") -> int:
        self.semente.execute(
            "INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas) "
            "VALUES (%s, %s, %s, 1, %s, '{}', 'ilegivel', 6) RETURNING id",
            (f"um-so-portao-{uuid.uuid4().hex[:8]}", str(uuid.uuid4()), tipo, self.tenant))
        return int(self.semente.fetchone()[0])

    def linha(self, dlq_id: int) -> tuple:
        self.semente.execute("SELECT estado, resolvido_por FROM platform.events_dlq WHERE id = %s", (dlq_id,))
        return tuple(self.semente.fetchone())

    def rasto(self, entidade: str) -> list[tuple]:
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log "
            "WHERE tenant_id = %s AND entity = %s ORDER BY id", (self.tenant, entidade))
        return [tuple(linha) for linha in self.semente.fetchall()]


class TestQuemE(ComPortao):
    def test_a_pessoa_vem_da_linha_da_chave(self) -> None:
        # Duas chaves da mesma pessoa levam o mesmo codigo.
        perfis = f"pagamentos:ana {CHAVE_1} portatil\npagamentos:ana {CHAVE_2} reserva\n"
        for impressao in (IMPRESSAO_1, IMPRESSAO_2):
            self.assertEqual(bg.perfil_da_chave(perfis, impressao), ("pagamentos", "ana"))
        for nome, texto in {
            "vazia": f"pagamentos: {CHAVE_1}\n",
            "duas pessoas na mesma chave": f"pagamentos:ana {CHAVE_1}\npagamentos:rui {CHAVE_1}\n",
            "dois perfis na mesma chave": f"pagamentos:ana {CHAVE_1}\noperacao {CHAVE_1}\n",
        }.items():
            with self.subTest(caso=nome), self.assertRaises(bg.PedidoInvalido):
                bg.perfil_da_chave(texto, IMPRESSAO_1)

    def test_sem_saber_quem_e_a_sessao_nao_abre_nem_escreve(self) -> None:
        for perfil, pessoa, abre in (
            ("pagamentos", "ana", True), ("pagamentos", "", False), ("pagamentos", "Ana", False),
            ("pagamentos", "ana, rui", False), ("operacao", "ana", False), ("operacao", "", True),
        ):
            escritas: list = []
            pedido = bg.Pedido(
                actor=IMPRESSAO_1, ambiente="prod", host="h", razao="retido de uma loja",
                prazo=datetime.now(timezone.utc) + timedelta(hours=1), sessao=uuid.uuid4().hex, perfil=perfil, pessoa=pessoa)
            with self.subTest(perfil=perfil, pessoa=pessoa):
                codigo = bg.sessao(pedido, lambda *linha: escritas.append(linha), lambda _s: 0)
                self.assertEqual((codigo, len(escritas)), (0, 2) if abre else (bg.SAIDA_PEDIDO_INVALIDO, 0))

    def test_nenhum_comando_recebe_o_nome(self) -> None:
        retida = self.reter()
        for linha in (f"libertar {retida} rui", f"libertar {retida} --operador rui", "libertar", "libertar rui",
                      f"parar {self.tenant} {self.segundo} rui", "descartar 1 rui", "contentor postgres"):
            with self.subTest(linha=linha):
                self.assertEqual(na_consola("ana", linha, MOTIVO)[0], bg.SAIDA_PEDIDO_INVALIDO)
        # Nem o motivo de uma passa por a aprovacao de outra.
        self.assertEqual(na_consola("ana", f"libertar {retida}", "aprovado, rui")[0], 1)
        self.assertEqual(na_consola("ana", f"libertar {retida}", "rui")[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.semente.execute("SELECT operador FROM platform.retained_payment_reviews WHERE confirmacao_id = %s", (retida,))
        self.assertEqual([x[0] for x in self.semente.fetchall()], ["ana"])

    def test_os_perfis_nao_se_misturam(self) -> None:
        self.assertEqual(set(bg.ACCOES_DO_PERFIL["pagamentos"]) & set(bg.ACCOES_DA_SESSAO), set())
        prazo = datetime.now(timezone.utc) + timedelta(hours=1)
        for perfil, pessoa, pedido in (
            ("operacao", "", bg.PedidoDeAccao("libertar")), ("revisao", "", bg.PedidoDeAccao("retidos")),
            ("pagamentos", "ana", bg.PedidoDeAccao("contentor", "postgres")), ("pagamentos", "ana", bg.PedidoDeAccao("logs", "gwy")),
        ):
            with self.subTest(perfil=perfil, accao=pedido.accao), self.assertRaisesRegex(bg.PedidoInvalido, "nao e do perfil"):
                bg.validar_accao(
                    bg.Sessao(uuid.uuid4().hex, IMPRESSAO_1, perfil, "staging", "h", prazo, pessoa), pedido,
                    bg.Listas(operacao=("gwy",), contentor=("postgres",)), datetime.now(timezone.utc))


class TestDuasPessoas(ComPortao):
    def test_duas_chaves_da_mesma_pessoa_contam_uma_vez(self) -> None:
        retida, morto = self.reter(), self.morto()
        for comando, alvo in (("libertar", retida), ("descartar", morto)):
            for chave in (IMPRESSAO_1, IMPRESSAO_2):
                codigo, texto = na_consola("ana", f"{comando} {alvo}", MOTIVO, actor=chave)
                with self.subTest(comando=comando, chave=chave):
                    self.assertEqual((codigo, "falta outra pessoa" in texto), (1, True))
        self.assertEqual((self.estado(self.cobranca), self.linha(morto)), ("pendente_confirmacao", ("aberta", None)))
        for comando, alvo in (("libertar", retida), ("descartar", morto)):
            self.assertEqual(na_consola("rui", f"{comando} {alvo}", MOTIVO, actor=IMPRESSAO_2)[0], 0)
        self.assertEqual((self.estado(self.cobranca), self.linha(morto)), ("paga", ("descartada", "ana, rui")))

    def test_retomar_tambem(self) -> None:
        self.parar()
        for chave in (IMPRESSAO_1, IMPRESSAO_2):
            self.assertEqual(na_consola("ana", f"retomar {self.viva()}", "documento", MOTIVO, actor=chave)[0], 1)
        self.assertTrue(self.suspensas())

    def test_retomar_com_o_id_da_loja_diz_que_nada_mudou(self) -> None:
        """Aconteceu no ensaio de `staging`: o `parar` leva o id da loja, e o `retomar` o da paragem."""
        self.parar()
        codigo, texto = na_consola("ana", f"retomar {self.tenant}", "documento", MOTIVO)
        self.assertEqual((codigo, "nada mudou" in texto, "nao o da loja" in texto), (1, True, True))
        self.assertTrue(self.suspensas())

    def test_ao_mesmo_tempo(self) -> None:
        """Quem chega a meio de outra decisao espera por ela, e le o que ela deixou."""
        for antes, primeiro, segunda, desfecho, fim in (
            ((), "ana", "ana", "falta_outra_pessoa", ("aberta", None)),
            ((), "ana", "rui", "descartada", ("descartada", "ana, rui")),
            (("ana",), "rui", "eva", "ja_fechada", ("descartada", "ana, rui")),
        ):
            with self.subTest(primeiro=primeiro, segunda=segunda):
                morto, desfechos = self.morto(), []
                for quem in antes:
                    na_base(self.tenant, DESCARTAR, morto, MOTIVO, quem)
                primeira = ligacao.ligar("breakglass")
                self.addCleanup(primeira.close)
                cursor = primeira.cursor()
                cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
                cursor.execute(DESCARTAR, (morto, MOTIVO, primeiro))
                fio = threading.Thread(
                    target=lambda: desfechos.append(na_base(self.tenant, DESCARTAR, morto, MOTIVO, segunda)))
                fio.start()
                time.sleep(1)
                self.assertEqual(desfechos, [])
                primeira.commit()
                fio.join(20)
                self.assertEqual((desfechos, self.linha(morto)), ([desfecho], fim))


class TestUmSoCaminho(ComPortao):
    def test_a_credencial_do_lote_nao_decide(self) -> None:
        self.parar()
        retida, morto, viva = str(uuid.uuid4()), self.morto(), self.viva()
        fechado = self.morto()
        for quem in ("ana", "rui"):
            na_base(self.tenant, DESCARTAR, fechado, MOTIVO, quem)
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        cursor = lote.cursor()
        for sql in (
            f"SELECT platform.retido_decidir('{retida}', 'liberta', '{MOTIVO}', 'ana')",
            f"SELECT platform.confirmacoes_suspender(NULL, '{MOTIVO}', 'ana')",
            f"SELECT platform.confirmacoes_levantar('{viva}', '{MOTIVO}', 'chamada', 'ana')",
            f"SELECT platform.dlq_descartar_pagamento({morto}, '{MOTIVO}', 'ana')",
            "SELECT platform.breakglass_ler('retidos', '')",
            f"INSERT INTO platform.evt_dlq_aprovacoes (dlq_id, aprovador) VALUES ({morto}, 'ana')",
            f"UPDATE platform.events_dlq SET estado = 'descartada', resolvido_at = now(), resolvido_por = 'ana, rui' WHERE id = {morto}",
            f"UPDATE platform.events_dlq SET resolvido_por = 'eva, ze' WHERE id = {fechado}",
            *(f"INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, envelope, erro, tentativas, "
              f"estado, resolvido_at, resolvido_por) SELECT consumer, event_id, tipo, versao, tenant_id, envelope, erro, "
              f"tentativas, 'descartada', now(), 'ana, rui' FROM platform.events_dlq WHERE id = {morto}",),
        ):
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            with self.subTest(sql=sql[:60]), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql)
            lote.rollback()
        # Reprocessar um payment.*, e descartar o que nao o e, continuam a ser dela.
        dlq.descartar(cursor, self.morto("order.created"), "ana")
        cursor.execute(
            "UPDATE platform.events_dlq SET estado = 'reprocessada', resolvido_at = now(), resolvido_por = 'ana' WHERE id = %s", (morto,))
        lote.commit()
        self.assertEqual(self.linha(morto), ("reprocessada", "ana"))

    def test_descartar_so_um_payment_aberto_e_desta_loja(self) -> None:
        outro, morto = self.morto("order.paid"), self.morto()
        self.assertEqual(na_base(self.tenant, DESCARTAR, outro, MOTIVO, "ana"), "desconhecida")
        self.assertEqual(na_base(self.criar_tenant(), DESCARTAR, morto, MOTIVO, "ana"), "desconhecida")
        for motivo in ("ok", None, "liguei ao 923 456 789"):
            with self.subTest(motivo=motivo), self.assertRaisesRegex(Exception, "evt_dlq_aprovacoes_motivo_ck"):
                na_base(self.tenant, DESCARTAR, morto, motivo, "ana")
        for quem in ("ana", "rui"):
            na_base(self.tenant, DESCARTAR, morto, MOTIVO, quem)
        self.assertEqual(na_base(self.tenant, DESCARTAR, morto, MOTIVO, "eva"), "ja_fechada")
        self.assertEqual(self.linha(morto), ("descartada", "ana, rui"))


class TestORasto(ComPortao):
    def test_cada_decisao_fica_na_cadeia_da_loja_com_quem(self) -> None:
        retida, morto = self.reter(), self.morto()
        for quem in ("ana", "ana", "rui"):
            na_consola(quem, f"libertar {retida}", MOTIVO, f"descartar {morto}", MOTIVO)
        self.assertEqual(self.rasto("retained_payment_reviews"), [
            ("staff", quem, "payment.manual_confirm", f"{retida}:liberta") for quem in ("ana", "rui")])
        self.assertEqual(self.rasto("events_dlq"), [
            ("staff", quem, "payment.manual_confirm", f"{morto}:descarta") for quem in ("ana", "rui")])

    def test_a_accao_escreve_se_antes_e_sem_ela_nada_se_faz(self) -> None:
        actor = f"SHA256:ensaio-{uuid.uuid4().hex}"
        gravar = bg.gravar_pelo_psql(base_do_ensaio())

        def sem_base(*_linha) -> None:
            raise RuntimeError("a base nao respondeu")

        codigo, texto = na_consola("ana", f"parar {self.tenant}", MOTIVO, gravar=sem_base, actor=actor)
        self.assertEqual((codigo, "nada mudou" in texto, self.suspensas()), (bg.SAIDA_SEM_REGISTO, True, False))

        antes: list[bool] = []

        def ver_e_gravar(*linha) -> None:
            antes.append(self.suspensas())
            gravar(*linha)

        self.assertEqual(na_consola("ana", f"parar {self.tenant}", MOTIVO, gravar=ver_e_gravar, actor=actor)[0], 0)
        self.assertEqual((antes, self.suspensas()), ([False], True))
        self.semente.execute(
            "SELECT action, entity_id FROM platform.audit_log WHERE actor_id = %s AND tenant_id IS NULL", (actor,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("breakglass.action", "staging/kamba-staging-1")])

    def test_o_resumo_da_linha_prova_quem_e_o_que_pediu(self) -> None:
        campos = dict(sessao=uuid.uuid4().hex, actor=IMPRESSAO_1, perfil="pagamentos", ambiente="prod", host="h",
                      prazo=datetime.now(timezone.utc))
        pedido = bg.PedidoDeAccao("recusar", dados=("", "x", MOTIVO, ""))
        resumos = {
            bg.resumo_da_accao(bg.Sessao(**campos, pessoa=quem), que)
            for quem in ("ana", "rui") for que in (pedido, bg.PedidoDeAccao("recusar", dados=("", "x", "outra razao", "")))}
        self.assertEqual(len(resumos), 2, "o que se pediu; quem, esta na abertura da mesma sessao")
        abertura = dict(campos, razao="um motivo", prazo=campos["prazo"])
        self.assertNotEqual(bg.resumo(bg.Pedido(**abertura, pessoa="ana")), bg.resumo(bg.Pedido(**abertura, pessoa="rui")))


class TestOQueSeLe(ComPortao):
    def test_de_todas_as_lojas_e_so_o_que_e_preciso(self) -> None:
        retida, morto = self.reter(), self.morto()
        na_consola("ana", f"libertar {retida}", MOTIVO, f"descartar {morto}", MOTIVO)
        outra = self.criar_tenant()
        self.semente.execute("UPDATE platform.tenants SET nome = %s WHERE id = %s", (f"Loja \x1b[2J{outra[:8]}", outra))
        codigo, texto = na_consola("rui", "retidos", "mortos", f"lojas {outra[:8]}", f"loja {self.tenant}")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (retida, str(morto), outra, self.dono, f"ja aprovou: ana ({MOTIVO})"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("\x1b", texto, "o nome da loja nao manda no terminal de quem decide")
        self.parar()
        self.assertIn(self.viva(), na_consola("rui", "paradas")[1])
        self.assertEqual(na_consola("rui", f"loja {uuid.uuid4()}")[1].splitlines()[-1], "nenhuma loja com este id.")

    def test_as_tabelas_continuam_fechadas(self) -> None:
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        for tabela in ("tenants", "events_dlq", "evt_dlq_aprovacoes", "retained_payment_reviews",
                       "payment_confirmation_suspensions", "payment_confirmers", "audit_log"):
            cursor.execute("SELECT set_config('app.leitura_breakglass', 'on', true)")
            with self.subTest(tabela=tabela), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(f"SELECT 1 FROM platform.{tabela}")
            conexao.rollback()
        cursor.execute("SELECT platform.breakglass_ler('lojas', '')")
        cursor.execute("SELECT current_setting('app.tenant_id', true), current_setting('app.leitura_breakglass', true)")
        self.assertEqual(list(cursor.fetchone()), ["", "off"], "a leitura fecha o que abriu")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('tudo', '')")
        conexao.rollback()


class TestAConsola(ComPortao):
    def test_no_prazo_fecha_se(self) -> None:
        agora = datetime.now(timezone.utc)
        relogio = iter([agora, agora + timedelta(hours=2)])
        dito = io.StringIO()
        codigo = bg.consola_de_pagamentos(
            bg.Sessao(uuid.uuid4().hex, IMPRESSAO_1, "pagamentos", "staging", "h", agora + timedelta(hours=1), "ana"),
            lambda *_: self.fail("nao se escreve"), lambda *_: self.fail("nem se pergunta"), lambda _p: "ajuda", dito, dito,
            lambda: next(relogio))
        self.assertEqual((codigo, "prazo atingido" in dito.getvalue()), (124, True))

    def test_uma_recusa_da_base_nao_passa_por_feito(self) -> None:
        self.assertEqual(na_consola("ana", f"retomar {uuid.uuid4()}", "chamada", MOTIVO)[0], 1)
        retida = self.reter()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        funcao = "platform.retido_decidir(uuid, text, text, text)"
        cursor = admin.cursor()
        cursor.execute(f"REVOKE EXECUTE ON FUNCTION {funcao} FROM kamba_breakglass")
        admin.commit()
        try:
            codigo, texto = na_consola("ana", f"recusar {retida}", MOTIVO)
        finally:
            cursor.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_breakglass")
            admin.commit()
        self.assertEqual((codigo, "a base recusou" in texto), (1, True))
        self.assertEqual(self.estado(self.cobranca), "pendente_confirmacao")

    def test_todos_os_desfechos_da_base_tem_texto(self) -> None:
        self.semente.execute(
            "SELECT string_agg(prosrc, ' ') FROM pg_proc WHERE proname IN "
            "('retido_decidir', 'confirmacoes_suspender', 'confirmacoes_levantar', 'dlq_descartar_pagamento')")
        devolvidos = set(re.findall(r"RETURN '([a-z_]+)'", self.semente.fetchone()[0]))
        self.assertGreater(len(devolvidos), 10)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())
        self.assertEqual(set(bg.FEITOS) - set(bg.DESFECHOS), set())


class TestADescida(ComPortao):
    def test_as_aprovacoes_dadas_com_um_nome_escrito_deixam_de_contar(self) -> None:
        retida, morto = self.reter(), self.morto()
        self.parar(self.segundo)
        viva = self.viva()
        self.addCleanup(alembic_ok, "upgrade", "head")
        self.confirmar(self.cursor, self.tenant)
        alembic_ok("downgrade", ANTES)
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        cursor = lote.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
        cursor.execute("SELECT platform.retido_decidir(%s, 'liberta', %s, 'inventado')", (retida, MOTIVO))
        self.assertEqual(cursor.fetchone()[0], "falta_outra_pessoa")
        cursor.execute("SELECT platform.confirmacoes_levantar(%s, %s, 'chamada', 'inventado')", (viva, MOTIVO))
        self.assertEqual(cursor.fetchone()[0], "falta_outra_pessoa")
        cursor.execute("INSERT INTO platform.evt_dlq_aprovacoes (dlq_id, aprovador) VALUES (%s, 'inventado')", (morto,))
        lote.commit()
        alembic_ok("upgrade", "head")
        for linhas in ((f"libertar {retida}", MOTIVO), (f"retomar {viva}", "chamada", MOTIVO), (f"descartar {morto}", MOTIVO)):
            with self.subTest(comando=linhas[0]):
                self.assertEqual(na_consola("ana", *linhas)[0], 1)
        self.assertEqual((self.estado(self.cobranca), self.linha(morto)[0]), ("pendente_confirmacao", "aberta"))
