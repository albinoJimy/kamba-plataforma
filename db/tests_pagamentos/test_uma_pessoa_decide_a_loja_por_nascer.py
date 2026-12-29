"""Uma pessoa da KAMBA repete ou desfaz a criacao de uma loja que parou (KAM-530, revisao `0171`).

O ciclo que cria, para e apaga mede-se em `packages/core-ts/tests_bd/ciclo_do_provisionamento.bd.test.ts`. Aqui, quem
decide: a consola, a funcao da base, os papeis, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import alembic_ok
from tests.portao import bg, na_base, na_consola
from tests_pagamentos.base import ComLedger

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_loja_por_nascer.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
[PRIMEIRO_PASSO] = REVISAO.parent.glob("*_loja_no_primeiro_passo.py")
[ANTES_DO_PRIMEIRO_PASSO] = re.findall(r'^down_revision = "(\d+)"$', PRIMEIRO_PASSO.read_text(encoding="utf-8"), re.M)

DECIDIR = "SELECT platform.revisao_saga_decidir(%s, %s, %s, %s)"
MOTIVO = "o proxy da IA estava em baixo"


class TestDecidirUmaLojaPorNascer(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.casos: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        # O lote conta os casos de toda a base: um deixado aqui dizia-lhe que ha uma loja parada.
        self.semente.execute("DELETE FROM platform.provisioning_step WHERE onboarding_id = ANY(%s::uuid[])", (self.casos,))

    def parada(self, fase: str = "provisionando", motivo: str = "saga:chave_llm", na_fila: bool = True) -> tuple[str, str, str]:
        """Uma loja cujo passo da chave falhou tres vezes. Devolve a loja, o registo e o caso de revisao."""
        # Sem o `criar_tenant`: esse ja deixa a loja aprovada, com o registo dela.
        loja, registo = factories.tenant(self.semente), str(uuid.uuid4())
        self._tenants.append(loja)
        self.casos.append(registo)
        self.semente.execute(
            "INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, "
            "nif_enc, nif_hmac, phone_enc, phone_hmac) VALUES (%s, %s, %s, 'convite', 'Loja', 'alimentar', %s, %s, %s, %s)",
            (registo, loja, fase, os.urandom(40), os.urandom(32), os.urandom(40), os.urandom(32)))
        self.semente.execute(
            "INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt, error_code) VALUES "
            "(%s, %s, 'tenant_e_caso', 'concluido', 1, NULL), (%s, %s, 'chave_llm', 'escalado', 3, 'TypeError')",
            (registo, loja, registo, loja))
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, "
            "motivo_publico, estado, sla_alerta_at, sla_due_at) VALUES ('saga', %s, %s, %s, 'ensaio', "
            "'nao_foi_possivel_validar', %s, now(), now() + interval '1 day') RETURNING id::text",
            (loja, registo, motivo, "aberto" if na_fila else "em_triagem_automatica"))
        return loja, registo, self.semente.fetchone()[0]

    def estado(self, registo: str, caso: str) -> tuple:
        self.semente.execute(
            "SELECT c.fase, r.estado, (SELECT p.status || ':' || p.attempt FROM platform.provisioning_step p "
            "WHERE p.onboarding_id = c.id AND p.step = 'chave_llm'), "
            "ARRAY(SELECT l.decisao || ':' || l.regra FROM platform.review_decision_log l WHERE l.case_id = r.id) "
            "FROM platform.onboarding_case c JOIN platform.review_case r ON r.id = %s WHERE c.id = %s", (caso, registo))
        fase, revisao, passo, decisoes = self.semente.fetchone()
        return fase, revisao, passo, list(decisoes)

    def test_ve_se_repete_se_e_desfaz_se_na_consola(self) -> None:
        (uma, ra, ca), (outra, rb, cb) = self.parada(), self.parada(na_fila=False)
        codigo, texto = na_consola("ana", "por-nascer")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (ca, cb, uma, outra, "parou em chave_llm, causa TypeError"):
            self.assertIn(pedaco, texto)
        for comando, caso, dito in (("repetir-loja", ca, "a repetir:"), ("desfazer-loja", cb, "cancelado:")):
            codigo, texto = na_consola("ana", f"{comando} {caso}", MOTIVO)
            self.assertEqual((codigo, dito in texto), (0, True), texto)
        self.assertEqual(self.estado(ra, ca), ("provisionando", "decidido", "falhado:3", [f"aprovar:{MOTIVO}"]))
        # O passo fica como estava: e por ele que o lote sabe o que ha para apagar.
        self.assertEqual(self.estado(rb, cb), ("cancelado", "decidido", "escalado:3", [f"rejeitar:{MOTIVO}"]))
        texto = na_consola("rui", "por-nascer")[1]
        self.assertNotIn(ca, texto)
        self.assertNotIn(cb, texto)
        for caso, decisao in ((ca, "desfazer"), (cb, "repetir")):
            loja = uma if caso == ca else outra
            self.assertEqual(na_base(loja, DECIDIR, caso, decisao, MOTIVO, "rui"), "loja_por_nascer_ja_decidida")
        self.assertEqual(na_consola("rui", f"desfazer-loja {ca}", MOTIVO)[0], 1)
        self.assertEqual(self.estado(ra, ca)[0], "provisionando")
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log "
            "WHERE tenant_id = ANY(%s::uuid[]) AND entity = 'review_case' ORDER BY id", ([uma, outra],))
        self.assertEqual({tuple(x) for x in self.semente.fetchall()}, {
            ("staff", "ana", "review.acesso", f"{ca}:repetir"), ("staff", "ana", "review.acesso", f"{cb}:desfazer")})

    def sem_loja(self, status: str = "escalado", fase: str = "provisionando") -> tuple[str, str, str]:
        """Um registo cuja loja ainda nao existe: o primeiro passo falhou. Devolve a loja, o registo e o caso."""
        loja, registo = str(uuid.uuid4()), str(uuid.uuid4())
        self._tenants.append(loja)
        self.casos.append(registo)
        self.semente.execute(
            "INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, "
            "nif_enc, nif_hmac, phone_enc, phone_hmac) VALUES (%s, %s, %s, 'convite', %s, 'alimentar', %s, %s, %s, %s)",
            (registo, loja, fase, f"Mercearia {registo[:8]}", os.urandom(40), os.urandom(32), os.urandom(40), os.urandom(32)))
        self.semente.execute(
            "INSERT INTO platform.provisioning_step (onboarding_id, tenant_id, step, status, attempt, error_code) "
            "VALUES (%s, %s, 'tenant_e_caso', %s, 3, 'sql_53300')", (registo, loja, status))
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, "
            "motivo_publico, estado, sla_alerta_at, sla_due_at) VALUES ('saga', %s, %s, 'saga:tenant_e_caso', 'ensaio', "
            "'nao_foi_possivel_validar', 'aberto', now(), now() + interval '1 day') RETURNING id::text", (loja, registo))
        return loja, registo, self.semente.fetchone()[0]

    def test_uma_loja_que_ainda_nao_existe_ve_se_repete_se_e_desfaz_se(self) -> None:
        (uma, ra, ca), (outra, rb, cb), (com_linha, _rc, cc) = self.sem_loja(), self.sem_loja(), self.parada()
        # Um registo que nao parou, e um que ja saiu da criacao: nem o nome deles aparece.
        calados = [self.sem_loja(status="falhado"), self.sem_loja(fase="aguarda_es")]
        codigo, texto = na_consola("ana", "por-nascer")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (ca, cb, cc, uma, outra, com_linha, "parou em tenant_e_caso, causa sql_53300", f"Mercearia {ra[:8]}"):
            self.assertIn(pedaco, texto)
        self.assertEqual([texto.count(c) for c in (ca, cb, cc)], [1, 1, 1])
        for loja, registo, caso in calados:
            for pedaco in (loja, caso, f"Mercearia {registo[:8]}"):
                self.assertNotIn(pedaco, texto)
            self.assertEqual(na_consola("ana", f"desfazer-loja {caso}", MOTIVO)[0], 1)
            self.assertEqual(na_base(loja, DECIDIR, caso, "desfazer", MOTIVO, "ana"), "loja_por_nascer_ja_decidida")
        for comando, caso, dito in (("repetir-loja", ca, "a repetir:"), ("desfazer-loja", cb, "cancelado:")):
            codigo, texto = na_consola("ana", f"{comando} {caso}", MOTIVO)
            self.assertEqual((codigo, dito in texto), (0, True), texto)
        self.semente.execute(
            "SELECT c.id::text, c.fase, p.status, (SELECT l.decisao || ':' || l.regra FROM platform.review_decision_log l "
            "JOIN platform.review_case r ON r.id = l.case_id WHERE r.onboarding_id = c.id), "
            "(SELECT a.actor_id || ':' || a.entity_id FROM platform.audit_log a WHERE a.tenant_id = c.tenant_id AND a.entity = 'review_case') "
            "FROM platform.onboarding_case c JOIN platform.provisioning_step p ON p.onboarding_id = c.id "
            "WHERE c.id = ANY(%s::uuid[])", ([ra, rb],))
        self.assertEqual({tuple(x) for x in self.semente.fetchall()}, {
            (ra, "provisionando", "falhado", f"aprovar:{MOTIVO}", f"ana:{ca}:repetir"),
            (rb, "cancelado", "escalado", f"rejeitar:{MOTIVO}", f"ana:{cb}:desfazer")})
        texto = na_consola("rui", "por-nascer")[1]
        self.assertNotIn(ca, texto)
        self.assertNotIn(cb, texto)

    def test_as_outras_leituras_nao_passam_a_ver_registos(self) -> None:
        loja, registo, caso = self.sem_loja()
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        for o_que, alvo in (("lojas", "Mercearia"), ("loja", loja), ("retidos", ""), ("paradas", ""), ("mortos", ""),
                            ("nomes", ""), ("limitacoes", "")):
            with self.subTest(o_que=o_que):
                cursor.execute("SELECT platform.breakglass_ler(%s, %s)::text", (o_que, alvo))
                texto = cursor.fetchone()[0]
                self.assertNotIn(loja, texto)
                self.assertNotIn(registo[:8], texto)
        cursor.execute("SELECT platform.breakglass_ler('por-nascer', '')::text, "
                       "current_setting('app.registo_busca', true), current_setting('app.leitura_breakglass', true)")
        texto, busca, leitura = cursor.fetchone()
        self.assertIn(caso, texto)
        self.assertEqual((busca, leitura), ("off", "off"))
        with self.assertRaisesRegex(Exception, "42501"):
            cursor.execute("SELECT 1 FROM platform.onboarding_case")

    def test_a_descida_do_primeiro_passo_deixa_o_resto(self) -> None:
        nova, velha = self.sem_loja()[2], self.parada()[2]
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES_DO_PRIMEIRO_PASSO)
        texto = na_consola("ana", "por-nascer")[1]
        self.assertIn(velha, texto)
        self.assertNotIn(nova, texto)
        alembic_ok("upgrade", "head")
        self.assertIn(nova, na_consola("ana", "por-nascer")[1])

    def test_a_base_recusa_o_que_nao_e_uma_loja_parada(self) -> None:
        loja, registo, caso = self.parada()
        self.assertEqual(na_base(loja, DECIDIR, str(uuid.uuid4()), "repetir", MOTIVO, "ana"), "loja_por_nascer_desconhecida")
        self.assertEqual(na_base(self.criar_tenant(), DECIDIR, caso, "desfazer", MOTIVO, "ana"), "loja_por_nascer_desconhecida")
        # Nem com a variavel que abre os registos de todas as lojas ao dono das buscas (revisao 0100).
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true), set_config('app.registo_busca', 'on', true)",
                       (self.criar_tenant(),))
        cursor.execute(DECIDIR, (caso, "desfazer", MOTIVO, "ana"))
        self.assertEqual(cursor.fetchone()[0], "loja_por_nascer_desconhecida")
        conexao.rollback()
        for decisao, motivo, quem in (("aprovar", MOTIVO, "ana"), (None, MOTIVO, "ana"), ("repetir", "ok", "ana"),
                                      ("repetir", None, "ana"), ("repetir", "x" * 121, "ana"), ("repetir", MOTIVO, None),
                                      ("repetir", MOTIVO, "Ana Maria")):
            with self.subTest(decisao=decisao, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(loja, DECIDIR, caso, decisao, motivo, quem)
        # O caso do teste do KAM-442 tambem e `saga`, e nao se decide por aqui.
        do_teste, _registo, outro = self.parada(motivo="smoke:sem_resposta")
        self.assertNotIn(outro, na_consola("ana", "por-nascer")[1])
        self.assertEqual(na_base(do_teste, DECIDIR, outro, "desfazer", MOTIVO, "ana"), "loja_por_nascer_desconhecida")
        # Uma loja que ja seguiu, por ter sido repetida a mao, nao se cancela.
        self.semente.execute("UPDATE platform.provisioning_step SET status = 'concluido', error_code = NULL WHERE onboarding_id = %s", (registo,))
        self.assertEqual(na_base(loja, DECIDIR, caso, "desfazer", MOTIVO, "ana"), "loja_por_nascer_ja_decidida")
        self.assertEqual(self.estado(registo, caso), ("provisionando", "aberto", "concluido:3", []))

    def test_uma_loja_aberta_nunca_se_cancela_por_aqui(self) -> None:
        loja, registo, caso = self.parada(fase="aguarda_es")
        self.assertNotIn(caso, na_consola("ana", "por-nascer")[1])
        self.assertEqual(na_base(loja, DECIDIR, caso, "desfazer", MOTIVO, "ana"), "loja_por_nascer_ja_decidida")
        self.assertEqual(self.estado(registo, caso)[0], "aguarda_es")

    def test_cada_papel_so_executa_o_seu(self) -> None:
        loja, _registo, caso = self.parada()
        decidir, vista = (DECIDIR, (caso, "repetir", MOTIVO, "ana")), ("SELECT 1 FROM platform.v_lojas_por_nascer", ())
        for papel, (sql, valores) in (("app", decidir), ("batch", decidir), ("app", vista), ("breakglass", vista)):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql, valores)

    def test_todos_os_desfechos_tem_texto(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'revisao_saga_decidir'")
        devolvidos = set(re.findall(r"'(loja_[a-z_]+)'", self.semente.fetchone()[0]))
        self.assertEqual(len(devolvidos), 4)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, registo, caso = self.parada()
        na_base(loja, DECIDIR, caso, "desfazer", MOTIVO, "ana")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.v_lojas_por_nascer'), to_regproc('platform.revisao_saga_decidir'), "
            "(SELECT count(*) FROM platform.onboarding_transicoes() t WHERE t::text LIKE '(provisionando,cancelar%%')")
        self.assertEqual(list(self.semente.fetchone()), [None, None, 0])
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('limitacoes', '')")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('por-nascer', '')")
        conexao.rollback()
        alembic_ok("upgrade", "head")
        self.assertEqual(self.estado(registo, caso)[0], "cancelado")
