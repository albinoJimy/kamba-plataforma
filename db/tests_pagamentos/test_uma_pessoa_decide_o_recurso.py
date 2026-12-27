"""Uma pessoa da KAMBA decide o recurso de uma loja limitada, pela chave com que entrou (KAM-529, revisao `0163`).

O recurso que sai do painel e a decisao que chega a escada medem-se em `packages/core-ts/tests_bd/recurso.bd.test.ts`.
Aqui, quem decide: a consola, as funcoes da base, os papeis, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import io
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ligacao
from tests.base import alembic_ok
from tests.portao import base_do_ensaio, bg, na_base, na_consola
from tests_pagamentos.base import ComLedger

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_recurso_da_limitacao.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

DECIDIR = "SELECT platform.revisao_limitacao_decidir(%s, %s, %s, %s)"
RECORRER = "SELECT platform.loja_recorrer_da_limitacao()"
ESTADO = "SELECT automatica, recurso FROM platform.loja_limitacao()"
MOTIVO = "vendas verdadeiras, por marcar"


class TestDecidirUmRecurso(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.lojas: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        # A `ts_sanction` e so de juntar, e referencia os casos que outros ensaios apagam.
        self.semente.execute("ALTER TABLE platform.ts_sanction DISABLE TRIGGER USER")
        self.semente.execute("DELETE FROM platform.ts_sanction WHERE tenant_id = ANY(%s::uuid[])", (self.lojas,))
        self.semente.execute("ALTER TABLE platform.ts_sanction ENABLE TRIGGER USER")

    def limitada(self, origem: str = "automatica", passo: str = "limitacao") -> str:
        """Uma loja com a sancao que a escada do KAM-097 grava. Devolve a loja."""
        loja = self.criar_tenant()
        self.lojas.append(loja)
        self.sancao(loja, origem, passo)
        return loja

    def sancao(self, loja: str, origem: str = "automatica", passo: str = "limitacao", recurso_de: str | None = None,
               estado: str | None = None) -> str:
        caso = None
        if origem == "humana":
            self.semente.execute(
                "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, "
                "sla_alerta_at, sla_due_at) VALUES ('trust', %s, %s, 'ensaio', 'nao_foi_possivel_validar', now(), now()) "
                "RETURNING id::text", (loja, f"sancao_{uuid.uuid4().hex[:12]}"))
            caso = self.semente.fetchone()[0]
        chave = f"recurso:{recurso_de}" if recurso_de else f"caso:{caso}" if caso else f"auto:{uuid.uuid4()}"
        self.semente.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, "
            "case_id, justificacao_salto, recurso_de, recurso_estado) VALUES (%s, %s, %s, %s, 'risco 60', "
            "'actividade_limitada', %s, %s, 'ensaio', %s, %s) RETURNING id::text",
            (loja, chave, passo, origem, str(uuid.uuid4()) if caso else "sistema:1.0.0", caso, recurso_de, estado))
        return self.semente.fetchone()[0]

    def no_painel(self, loja: str | None, sql: str) -> tuple | None:
        conexao = ligacao.ligar("app")
        try:
            cursor = conexao.cursor()
            if loja is not None:
                cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            cursor.execute(sql)
            linha = cursor.fetchone()
            conexao.commit()
            return None if linha is None else tuple(linha)
        finally:
            conexao.close()

    def pedido(self, loja: str | None = None) -> tuple[str, str]:
        """O dono pede, e o lote poe o caso a frente das pessoas. Devolve a loja e o caso."""
        loja = loja or self.limitada()
        self.assertEqual(self.no_painel(loja, RECORRER), ("pedido",))
        self.semente.execute(
            "UPDATE platform.review_case SET estado = 'aberto', fila_at = now(), sla_due_at = now() + interval '3 days', "
            "sla_alerta_at = now() + interval '2 days' WHERE tenant_id = %s AND tipo = 'recurso' RETURNING id::text", (loja,))
        return loja, self.semente.fetchone()[0]

    def caso(self, caso: str) -> tuple:
        self.semente.execute(
            "SELECT r.estado, r.efeito_pendente_at IS NOT NULL, "
            "ARRAY(SELECT l.decisao || ':' || l.regra FROM platform.review_decision_log l WHERE l.case_id = r.id) "
            "FROM platform.review_case r WHERE r.id = %s", (caso,))
        estado, pendente, decisoes = self.semente.fetchone()
        return estado, pendente, list(decisoes)

    def test_ve_se_e_decide_se_na_consola(self) -> None:
        (uma, sim), (outra, nao) = self.pedido(), self.pedido()
        self.semente.execute(
            "INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, ocorrido_em) "
            "SELECT %s, 'nao_entrega', 'media', gen_random_uuid(), now() - interval '1 hour' FROM generate_series(1, 2)", (uma,))
        codigo, texto = na_consola("ana", "limitacoes")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (sim, nao, uma, outra, "Sinais nos ultimos 180 dias: 2 nao_entrega", "dias: nenhum"):
            self.assertIn(pedaco, texto)
        for comando, caso, dito in (("nao-limitar", sim, "levantada:"), ("limitar", nao, "mantida:")):
            codigo, texto = na_consola("ana", f"{comando} {caso}", MOTIVO)
            self.assertEqual((codigo, dito in texto), (0, True), texto)
        self.assertEqual(self.caso(sim), ("decidido", True, [f"aprovar:{MOTIVO}"]))
        self.assertEqual(self.caso(nao), ("decidido", True, [f"rejeitar:{MOTIVO}"]))
        self.assertNotIn(sim, na_consola("rui", "limitacoes")[1])
        # A segunda pessoa ja nao encontra nada, e a decisao da primeira fica, mesmo com o id na mao.
        self.assertEqual(na_base(uma, DECIDIR, sim, "rejeitar", MOTIVO, "rui"), "limitacao_ja_decidida")
        self.assertEqual(na_consola("rui", f"limitar {sim}", MOTIVO)[0], 1)
        self.assertEqual(self.caso(sim)[2], [f"aprovar:{MOTIVO}"])
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log "
            "WHERE tenant_id = ANY(%s::uuid[]) AND entity = 'review_case' ORDER BY id", ([uma, outra],))
        self.assertEqual({tuple(x) for x in self.semente.fetchall()}, {
            ("staff", "ana", "review.acesso", f"{sim}:aprovar"), ("staff", "ana", "review.acesso", f"{nao}:rejeitar")})

    def test_uma_chave_de_nomes_nao_decide_recursos(self) -> None:
        _loja, caso = self.pedido()
        escritas = []
        linhas = iter(("limitacoes", f"nao-limitar {caso}", MOTIVO, f"limitar {caso}", MOTIVO, "sair"))
        dito = io.StringIO()
        bg.consola_de_pagamentos(
            bg.Sessao(uuid.uuid4().hex, "SHA256:ensaio", "nomes", "staging", "h",
                      datetime.now(timezone.utc) + timedelta(hours=1), "eva"),
            lambda *linha: escritas.append(linha), base_do_ensaio().correr, lambda _p: next(linhas), dito, dito)
        self.assertEqual((escritas, dito.getvalue().count("nao e do perfil")), ([], 3), dito.getvalue())
        self.assertEqual(self.caso(caso)[0], "aberto")

    def test_o_dono_so_recorre_da_limitacao_em_vigor(self) -> None:
        loja = self.limitada()
        self.assertEqual(self.no_painel(loja, ESTADO), (True, "por_pedir"))
        self.assertEqual(self.no_painel(self.criar_tenant(), ESTADO), None)
        for sem in (self.criar_tenant(), self.limitada(passo="aviso"), None):
            self.assertEqual(self.no_painel(sem, RECORRER), ("sem_limitacao",))
        por_pessoa = self.limitada(origem="humana")
        self.assertEqual(self.no_painel(por_pessoa, ESTADO), (False, "por_pedir"))
        self.pedido(loja)
        self.assertEqual(self.no_painel(loja, RECORRER), ("ja_pedido",))
        self.assertEqual(self.no_painel(loja, ESTADO), (True, "pedido"))
        self.semente.execute("SELECT count(*) FROM platform.review_case WHERE tenant_id = ANY(%s::uuid[])", ([loja],))
        self.assertEqual(self.semente.fetchone()[0], 1)

    def test_a_base_recusa_o_que_nao_e_um_recurso_a_espera(self) -> None:
        loja, caso = self.pedido()
        self.assertEqual(na_base(loja, DECIDIR, str(uuid.uuid4()), "aprovar", MOTIVO, "ana"), "limitacao_desconhecida")
        self.assertEqual(na_base(self.criar_tenant(), DECIDIR, caso, "aprovar", MOTIVO, "ana"), "limitacao_desconhecida")
        for decisao, motivo, quem in (("pedir_info", MOTIVO, "ana"), (None, MOTIVO, "ana"), ("aprovar", "ok", "ana"),
                                      ("aprovar", None, "ana"), ("aprovar", "x" * 121, "ana"), ("aprovar", MOTIVO, None),
                                      ("aprovar", MOTIVO, "Ana Maria")):
            with self.subTest(decisao=decisao, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(loja, DECIDIR, caso, decisao, motivo, quem)
        self.assertEqual(na_consola("ana", f"nao-limitar {caso}", "x" * 121)[0], bg.SAIDA_PEDIDO_INVALIDO)
        # Um caso de outro tipo nao se decide por aqui.
        self.semente.execute("UPDATE platform.review_case SET tipo = 'catalogo' WHERE id = %s", (caso,))
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, "ana"), "limitacao_desconhecida")
        self.assertEqual(self.caso(caso), ("aberto", False, []))

    def test_o_recurso_de_uma_pessoa_decide_o_outra(self) -> None:
        loja = self.limitada(origem="humana")
        self.semente.execute("SELECT 'pessoa:ana', md5('pessoa:ana')::uuid::text")
        ana = self.semente.fetchone()[1]
        self.semente.execute("ALTER TABLE platform.ts_sanction DISABLE TRIGGER USER")
        self.semente.execute("UPDATE platform.ts_sanction SET autor = %s WHERE tenant_id = %s", (ana, loja))
        self.semente.execute("ALTER TABLE platform.ts_sanction ENABLE TRIGGER USER")
        _loja, caso = self.pedido(loja)
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, "Ana"), "limitacao_da_mesma_pessoa")
        self.assertEqual(self.caso(caso), ("aberto", False, []))
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, "rui"), "limitacao_levantada")

    def test_as_vendas_por_marcar_de_uma_loja_ja_limitada_esperam_pelo_recurso(self) -> None:
        loja = self.criar_tenant()
        self.lojas.append(loja)
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, estado, "
            "fila_at, sla_alerta_at, sla_due_at) VALUES ('trust', %s, 'sancao_limitacao:entregas.x', 'ensaio', "
            "'nao_foi_possivel_validar', 'aberto', now(), now() + interval '2 days', now() + interval '3 days') "
            "RETURNING id::text", (loja,))
        caso = self.semente.fetchone()[0]
        self.assertIn(caso, na_consola("ana", "limitacoes")[1])
        sancao = self.sancao(loja)
        self.assertNotIn(caso, na_consola("ana", "limitacoes")[1])
        self.assertEqual(na_base(loja, DECIDIR, caso, "rejeitar", MOTIVO, "ana"), "limitacao_desconhecida")
        self.sancao(loja, "humana", recurso_de=sancao, estado="provido")
        self.assertIn(caso, na_consola("ana", "limitacoes")[1])

    def test_as_vendas_por_marcar_veem_se_e_decidem_se_na_mesma_consola(self) -> None:
        loja = self.criar_tenant()
        self.lojas.append(loja)
        self.semente.execute(
            "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, estado, "
            "fila_at, sla_alerta_at, sla_due_at) VALUES ('trust', %s, 'sancao_limitacao:entregas.x', 'ensaio', "
            "'nao_foi_possivel_validar', 'aberto', now(), now() + interval '2 days', now() + interval '3 days'), "
            "('trust', %s, 'sancao_limitacao:conta.x', 'ensaio', 'nao_foi_possivel_validar', 'aberto', now(), "
            "now() + interval '2 days', now() + interval '3 days') RETURNING id::text", (loja, loja))
        caso, outro = (x[0] for x in self.semente.fetchall())
        codigo, texto = na_consola("ana", "limitacoes")
        self.assertEqual(codigo, 0, texto)
        self.assertIn("nao esta limitada: tem vendas pagas que nao deu por entregues", texto)
        self.assertNotIn(outro, texto, "outro caso de T&S nao se decide por aqui")
        self.assertEqual(na_base(loja, DECIDIR, outro, "aprovar", MOTIVO, "ana"), "limitacao_desconhecida")
        codigo, texto = na_consola("ana", f"limitar {caso}", MOTIVO)
        self.assertEqual((codigo, "limitada:" in texto), (0, True), texto)
        self.assertEqual(self.caso(caso), ("decidido", True, [f"rejeitar:{MOTIVO}"]))

    def test_cada_papel_so_executa_o_seu(self) -> None:
        loja, caso = self.pedido()
        decidir, vista = (DECIDIR, (caso, "aprovar", MOTIVO, "ana")), ("SELECT 1 FROM platform.v_limitacoes_por_decidir", ())
        for papel, (sql, valores) in (
            ("app", decidir), ("batch", decidir), ("app", vista), ("breakglass", vista),
            ("batch", (RECORRER, ())), ("breakglass", (RECORRER, ())), ("batch", (ESTADO, ())), ("breakglass", (ESTADO, ())),
        ):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql, valores)

    def test_todos_os_desfechos_tem_texto(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'revisao_limitacao_decidir'")
        devolvidos = set(re.findall(r"'(limitacao_[a-z_]+)'", self.semente.fetchone()[0]))
        self.assertEqual(len(devolvidos), 7)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())

    def test_o_dono_sabe_cada_mudanca_menos_o_aviso_de_uma_pessoa(self) -> None:
        loja = self.limitada(passo="aviso")
        for estado in ("negado", "provido"):
            self.sancao(loja, "humana", recurso_de=self.sancao(loja), estado=estado)
        self.sancao(loja, "humana", passo="aviso")
        self.sancao(loja, "humana")
        self.semente.execute(
            "SELECT envelope -> 'payload' FROM platform.events_outbox WHERE tenant_id = %s "
            "AND tipo = 'tenant.limitation_changed' ORDER BY agregado_seq", (loja,))
        corpos = [x[0] if isinstance(x[0], dict) else json.loads(x[0]) for x in self.semente.fetchall()]
        self.assertEqual(corpos, [{"mudanca": m} for m in ("avisada", "aplicada", "mantida", "aplicada", "levantada", "decidida")])

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, caso = self.pedido()
        na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, "ana")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.v_limitacoes_por_decidir'), to_regproc('platform.revisao_limitacao_decidir'), "
            "to_regproc('platform.loja_limitacao'), to_regproc('platform.loja_recorrer_da_limitacao'), "
            "to_regproc('platform.ts_limitacao_mudou'), "
            "(SELECT count(*) FROM platform.evt_subscricoes WHERE tipo = 'tenant.limitation_changed')")
        self.assertEqual(list(self.semente.fetchone()), [None] * 5 + [0])
        # A escada continua a gravar, sem o aviso.
        self.sancao(loja)
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('nomes', '')")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('limitacoes', '')")
        conexao.rollback()
        alembic_ok("upgrade", "head")
        self.assertEqual(self.caso(caso), ("decidido", True, [f"aprovar:{MOTIVO}"]))
