"""Uma pessoa da KAMBA decide o nome de um produto pela chave com que entrou (KAM-503, revisao `0151`).

O lote que abre o caso e aplica a decisao mede-se em `packages/core-ts/tests_bd/nomes.bd.test.ts`. Aqui, quem
decide: a consola, a funcao da base, o rasto e a descida.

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

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_rever_nomes.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

DECIDIR = "SELECT platform.revisao_nome_decidir(%s, %s, %s, %s)"
MOTIVO = "faca de cozinha, e nao uma arma"
VERSAO = "1.0.0+ensaio"


class TestDecidirUmNome(ComLedger):
    def setUp(self) -> None:
        super().setUp()
        self.loja = self.criar_tenant()
        self.semente.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "versao_politica, origem, conteudo_sha256) VALUES (%s, 'categoria', 'casa', 'permitida', '{}', %s, 'regra', "
            "sha256('x'))", (self.loja, VERSAO))
        self.addCleanup(
            self.semente.execute, "UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = %s", (self.loja,))

    def nome(self, sku: str = "a", nome: str = "Faca de chefe") -> str:
        """Um produto com o nome por rever, e o caso que o lote abre. Devolve o id do caso."""
        self.semente.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado) "
            "VALUES (%s, %s, %s, 'fixo', 100000, 'rascunho')", (self.loja, sku, nome))
        self.semente.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            "versao_politica, origem, conteudo_sha256) VALUES (%s, 'produto', %s, 'condicional', "
            "'{classificador_condicional}', %s, 'llm', platform.conteudo_sha256_do_produto('casa', %s))",
            (self.loja, sku, VERSAO, nome))
        self.semente.execute(
            "INSERT INTO platform.review_case (tenant_id, tipo, motivo_codigo, motivo_interno, motivo_publico, evidencias, "
            "estado, prioridade, fila_at, sla_due_at, sla_alerta_at) SELECT tenant_id, 'catalogo', chave, 'regras=x', "
            "'categoria_nao_permitida', '[]', 'aberto', 5, now(), now() + interval '3 days', now() + interval '2 days' "
            "FROM platform.v_nomes_por_rever WHERE tenant_id = %s AND sku = %s RETURNING id::text", (self.loja, sku))
        return self.semente.fetchone()[0]

    def caso(self, caso: str) -> tuple:
        self.semente.execute(
            "SELECT r.estado, r.efeito_pendente_at IS NOT NULL, "
            "ARRAY(SELECT l.decisao || ':' || l.regra FROM platform.review_decision_log l WHERE l.case_id = r.id) "
            "FROM platform.review_case r WHERE r.id = %s", (caso,))
        estado, pendente, decisoes = self.semente.fetchone()
        return estado, pendente, list(decisoes)

    def test_ve_se_e_decide_se_na_consola(self) -> None:
        sim, nao = self.nome("a", "Faca de chefe"), self.nome("b", "Faca\x1b[2J de mato")
        codigo, texto = na_consola("ana", "nomes")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (sim, nao, "«Faca de chefe»", self.loja, "categoria casa", "duvida: classificador_condicional"):
            self.assertIn(pedaco, texto)
        self.assertNotIn(sim, na_consola("ana", "casos")[1], "um nome por rever esta so numa lista (KAM-540)")
        self.assertNotIn("\x1b", texto, "o nome do produto nao manda no terminal de quem decide")
        for comando, caso, dito in (("aprovar-nome", sim, "aprovado:"), ("recusar-nome", nao, "recusado:")):
            codigo, texto = na_consola("ana", f"{comando} {caso}", MOTIVO)
            self.assertEqual((codigo, dito in texto), (0, True), texto)
        self.assertEqual(self.caso(sim), ("decidido", True, [f"aprovar:{MOTIVO}"]))
        self.assertEqual(self.caso(nao), ("decidido", True, [f"rejeitar:{MOTIVO}"]))
        self.assertNotIn(sim, na_consola("rui", "nomes")[1])
        # A segunda pessoa ja nao encontra nada, e a decisao da primeira fica, mesmo com o id na mao.
        self.assertEqual(na_base(self.loja, DECIDIR, sim, "rejeitar", MOTIVO, "rui"), "nome_ja_decidido")
        self.assertEqual(na_consola("rui", f"recusar-nome {sim}", MOTIVO)[0], 1)
        self.assertEqual(self.caso(sim)[2], [f"aprovar:{MOTIVO}"])
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log "
            "WHERE tenant_id = %s AND entity = 'review_case' ORDER BY id", (self.loja,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [
            ("staff", "ana", "review.acesso", f"{sim}:aprovar"), ("staff", "ana", "review.acesso", f"{nao}:rejeitar")])

    def test_uma_chave_de_nomes_so_decide_nomes(self) -> None:
        caso, escritas = self.nome(), []
        linhas = iter((f"libertar {uuid.uuid4()}", MOTIVO, "retidos", f"parar {self.loja}", MOTIVO, "ajuda",
                       f"aprovar-nome {caso}", MOTIVO, "sair"))
        dito = io.StringIO()
        codigo = bg.consola_de_pagamentos(
            bg.Sessao(uuid.uuid4().hex, "SHA256:ensaio", "nomes", "staging", "h",
                      datetime.now(timezone.utc) + timedelta(hours=1), "eva"),
            lambda *linha: escritas.append(linha), base_do_ensaio().correr, lambda _p: next(linhas), dito, dito)
        self.assertEqual((codigo, len(escritas)), (0, 1), dito.getvalue())
        self.assertEqual(dito.getvalue().count("nao e do perfil"), 3)
        self.assertNotIn("libertar <id>", dito.getvalue(), "a ajuda so mostra o que a chave pode")
        self.assertEqual(self.caso(caso)[0], "decidido")

    def test_a_base_recusa_o_que_nao_e_um_nome_a_espera(self) -> None:
        caso = self.nome()
        self.assertEqual(na_base(self.loja, DECIDIR, str(uuid.uuid4()), "aprovar", MOTIVO, "ana"), "nome_desconhecido")
        self.assertEqual(na_base(self.criar_tenant(), DECIDIR, caso, "aprovar", MOTIVO, "ana"), "nome_desconhecido")
        for decisao, motivo, quem in (("pedir_info", MOTIVO, "ana"), (None, MOTIVO, "ana"), ("aprovar", "ok", "ana"),
                                      ("aprovar", None, "ana"), ("aprovar", "x" * 121, "ana"), ("aprovar", MOTIVO, None),
                                      ("aprovar", MOTIVO, "Ana Maria")):
            with self.subTest(decisao=decisao, motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(self.loja, DECIDIR, caso, decisao, motivo, quem)
        self.assertEqual(na_consola("ana", f"aprovar-nome {caso}", "x" * 121)[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.semente.execute("UPDATE platform.offer_terms SET nome = 'Outro nome' WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(na_base(self.loja, DECIDIR, caso, "aprovar", MOTIVO, "ana"), "nome_mudou")
        self.assertEqual(self.caso(caso), ("aberto", False, []))

    def test_so_a_chave_decide(self) -> None:
        caso = self.nome()
        for papel in ("app", "batch"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.loja,))
            with self.subTest(papel=papel), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(DECIDIR, (caso, "aprovar", MOTIVO, "ana"))
        for papel in ("app", "breakglass"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            with self.subTest(vista=papel), self.assertRaisesRegex(Exception, "42501"):
                conexao.cursor().execute("SELECT 1 FROM platform.v_nomes_por_rever")
        self.semente.execute(
            "SELECT array_agg(DISTINCT grantee::regrole::text) FROM pg_class c, aclexplode(c.relacl) a "
            "WHERE c.oid = 'platform.v_nomes_por_rever'::regclass AND a.grantee <> c.relowner")
        self.assertEqual(list(self.semente.fetchone()[0]), ["kamba_batch"])

    def test_todos_os_desfechos_tem_texto(self) -> None:
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'revisao_nome_decidir'")
        devolvidos = set(re.findall(r"'(nome_[a-z_]+)'", self.semente.fetchone()[0]))
        self.assertEqual(len(devolvidos), 5)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        caso = self.nome()
        na_base(self.loja, DECIDIR, caso, "aprovar", MOTIVO, "ana")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.v_nomes_por_rever'), to_regproc('platform.revisao_nome_decidir'), "
            "(SELECT count(*) FROM platform.evt_subscricoes WHERE tipo = 'catalog.name_reviewed')")
        self.assertEqual(list(self.semente.fetchone()), [None, None, 0])
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('mortos', '')")
        self.assertIsNotNone(json.dumps(cursor.fetchone()[0]))
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('nomes', '')")
        conexao.rollback()
        alembic_ok("upgrade", "head")
        self.assertEqual(self.caso(caso), ("decidido", True, [f"aprovar:{MOTIVO}"]))
