"""Uma pessoa da KAMBA ve os documentos de um registo e decide o caso, pela chave dela (KAM-531, revisao `0172`).

O lote que recebe os documentos e aplica a decisao mede-se em `db/tests_integracao/test_documentos_da_loja.py`.
Aqui, quem ve e quem decide: a consola, as funcoes da base, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

import ligacao
from tests.base import ComBase, alembic_ok
from tests.portao import bg, na_base, na_consola

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_documentos_da_loja.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

DECIDIR = "SELECT platform.revisao_documentos_decidir(%s, %s, %s, %s, %s)"
ABRIR = "SELECT platform.revisao_documentos_abrir(%s, %s, %s)"
MOTIVO = "o nome bate com o do alvara"
FUNCOES = ("revisao_documentos_ler", "revisao_documentos_abrir", "revisao_documentos_decidir")


def chave() -> bytes:
    return hashlib.sha256(uuid.uuid4().bytes).digest()


class TestDocumentosDeUmRegisto(ComBase):
    def setUp(self) -> None:
        super().setUp()
        conexao = ligacao.ligar("admin")
        conexao.autocommit = True
        self.addCleanup(conexao.close)
        self.c = conexao.cursor()
        self.casos: list[str] = []
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        self.c.execute("SET session_replication_role = replica")
        for tabela, coluna in (("kyc_acesso", "tenant_id"), ("onboarding_aviso", "tenant_id"),
                               ("review_decision_log", "tenant_id"), ("review_case", "tenant_id"),
                               ("kyc_check", "tenant_id"), ("onboarding_case", "tenant_id")):
            self.c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
            if self.c.fetchone()[0]:
                self.c.execute(f"DELETE FROM platform.{tabela} WHERE {coluna} = ANY(%s::uuid[])", (self.casos,))
        self.c.execute("SET session_replication_role = origin")

    def registo(self, *, tipo: str = "kyc", prioridade: int = 5, nome: str = "Loja da Rita",
                tipos: tuple[str, ...] = ("nif", "alvara", "banco")) -> tuple[str, str, str]:
        """Um registo em revisao, com o BI e os outros `tipos` entregues, e um caso a espera. `(loja, caso, documento)`."""
        self.c.execute(
            "INSERT INTO platform.onboarding_case (origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
            "phone_enc, phone_hmac, fase) VALUES ('convite', %s, 'moda', '\\x01', %s, '\\x02', %s, 'em_revisao') "
            "RETURNING id::text, tenant_id::text", (nome, chave(), chave()))
        registo, loja = self.c.fetchone()
        self.casos.append(loja)
        for outro in tipos:
            self.documento(registo, loja, outro)
        documento = self.documento(registo, loja)
        self.c.execute(
            "INSERT INTO platform.review_case (tenant_id, onboarding_id, tipo, motivo_codigo, motivo_interno, "
            "motivo_publico, evidencias, estado, prioridade, fila_at, sla_due_at, sla_alerta_at) VALUES (%s, %s, %s, "
            "'kyc_k1', 'marcas=nif_divergente;score=40', 'nao_foi_possivel_validar', '[]', 'aberto', %s, now(), "
            "now() + interval '1 day', now() + interval '19 hours') RETURNING id::text",
            (loja, registo, tipo, prioridade))
        return loja, self.c.fetchone()[0], documento

    def documento(self, registo: str, loja: str, tipo: str = "bi") -> str:
        sha = chave()
        self.c.execute(
            "INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, extraido_enc, flags, "
            "resultado, versao_regras) VALUES (%s, %s, %s, %s, %s, '\\x01', '{nif_divergente}', 'fila', '1.0.0') "
            "RETURNING id::text", (registo, loja, tipo, f"t/{loja}/kyc_documento/{sha.hex()[:8]}", sha))
        return self.c.fetchone()[0]

    def caso(self, caso: str) -> tuple:
        self.c.execute(
            "SELECT r.estado, r.efeito_pendente_at IS NOT NULL, ARRAY(SELECT l.instancia || ':' || l.decisao || ':' || "
            "l.regra FROM platform.review_decision_log l WHERE l.case_id = r.id ORDER BY l.em) "
            "FROM platform.review_case r WHERE r.id = %s", (caso,))
        estado, pendente, decisoes = self.c.fetchone()
        return estado, pendente, list(decisoes)

    def rasto(self, loja: str) -> list[tuple]:
        self.c.execute("SELECT actor_id, action, entity, entity_id FROM platform.audit_log WHERE tenant_id = %s "
                       "ORDER BY id", (loja,))
        return [tuple(x) for x in self.c.fetchall()]

    def docs(self, pessoa: str, *linhas: str) -> tuple[int, str]:
        return na_consola(pessoa, *linhas, perfil="documentos")

    # ------------------------------------------------------------------ a consola

    def test_ve_se_abre_se_e_decide_se(self) -> None:
        loja, caso, documento = self.registo(nome="Loja\x1b[2J da Rita")
        codigo, texto = self.docs("ana", "documentos")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (caso, documento, "da Rita", "categoria moda", "marcas=nif_divergente;score=40", "uma pessoa",
                       "marcas: nif_divergente"):
            self.assertIn(pedaco, texto)
        self.assertNotIn("\x1b", texto, "o nome do negocio nao manda no terminal de quem decide")
        codigo, texto = self.docs("ana", f"abrir {documento}")
        self.assertEqual(codigo, 0, texto)
        [dada] = re.findall(r"/entrar/documento#([A-Za-z0-9_-]{43})", texto)
        self.c.execute("SELECT token_sha256, operador, usado_at, expira_at <= now() + interval '5 minutes' "
                       "FROM platform.kyc_acesso WHERE verificacao_id = %s", (documento,))
        self.assertEqual(tuple(self.c.fetchone()), (hashlib.sha256(dada.encode()).digest(), "ana", None, True))
        codigo, texto = self.docs("ana", f"aprovar-caso {caso}", MOTIVO)
        self.assertEqual((codigo, "aprovado:" in texto), (0, True), texto)
        self.assertEqual(self.caso(caso), ("decidido", True, [f"primeira:aprovar:{MOTIVO}"]))
        self.assertEqual(self.rasto(loja), [
            ("ana", "review.acesso", "kyc_check", f"{documento}:documento"),
            ("ana", "review.acesso", "review_case", f"{caso}:aprovar")])
        # Decidido, o documento ja nao se abre.
        self.assertNotIn(caso, self.docs("rui", "documentos")[1])
        self.assertEqual(self.docs("rui", f"abrir {documento}")[0], 1)
        self.assertEqual(na_base(loja, ABRIR, documento, chave(), "rui"), "documento_desconhecido")
        self.assertEqual(na_base(loja, DECIDIR, caso, "rejeitar", MOTIVO, None, "rui"), "registo_ja_decidido")

    def test_uma_chave_nao_serve_a_outra(self) -> None:
        """Quem decide pagamentos nao abre documentos, e quem abre documentos nao decide pagamentos nem nomes."""
        _, caso, documento = self.registo()
        for perfil, linhas in (
            ("pagamentos", ("documentos", f"abrir {documento}", f"aprovar-caso {caso}", MOTIVO)),
            ("nomes", ("documentos", f"abrir {documento}", f"recusar-caso {caso}", MOTIVO)),
            ("documentos", ("retidos", f"libertar {uuid.uuid4()}", MOTIVO, "nomes")),
        ):
            with self.subTest(perfil=perfil):
                texto = na_consola("eva", *linhas, perfil=perfil)[1]
                self.assertEqual(texto.count("nao e do perfil"), 3, texto)
        self.assertEqual(self.caso(caso), ("aberto", False, []))
        ajuda = self.docs("eva", "ajuda")[1]
        self.assertIn("aprovar-caso <id>", ajuda)
        self.assertNotIn("libertar <id>", ajuda)
        self.assertNotIn("abrir <documento>", na_consola("eva", "ajuda")[1])

    # ------------------------------------------------------------------ as regras

    def test_um_caso_de_risco_alto_pede_duas_pessoas(self) -> None:
        loja, caso, _ = self.registo(prioridade=1)
        self.assertIn("duas pessoas", self.docs("ana", "documentos")[1])
        for _ in range(2):
            self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "falta_outra_pessoa")
        self.assertEqual(self.caso(caso), ("em_analise", False, [f"primeira:aprovar:{MOTIVO}"]))
        self.assertIn("uma ja aprovou", self.docs("rui", "documentos")[1])
        # Um pedido pelo meio recomeca a contagem: as duas tem de aprovar o mesmo.
        self.assertEqual(na_base(loja, DECIDIR, caso, "pedir_info", MOTIVO, "bi", "rui"), "registo_documento_pedido")
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "rui"), "falta_outra_pessoa")
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_aprovado")
        self.assertEqual(self.caso(caso)[:2], ("decidido", True))
        # E um documento novo tambem: a segunda pessoa nao aprova o que a primeira nao viu.
        loja, caso, documento = self.registo(prioridade=1)
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "falta_outra_pessoa")
        self.c.execute("SELECT onboarding_id::text FROM platform.kyc_check WHERE id = %s", (documento,))
        self.documento(self.c.fetchone()[0], loja, "nif")
        self.assertNotIn("uma ja aprovou", self.docs("rui", "documentos")[1])
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "rui"), "falta_outra_pessoa")
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_aprovado")
        # Recusar pede so uma.
        loja, caso, _ = self.registo(prioridade=1)
        self.assertEqual(na_base(loja, DECIDIR, caso, "rejeitar", MOTIVO, None, "ana"), "registo_recusado")

    def test_sem_os_quatro_documentos_nao_se_aprova(self) -> None:
        loja, caso, _ = self.registo(tipos=("nif", "alvara"))
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_incompleto")
        self.assertEqual(self.caso(caso), ("aberto", False, []))
        self.assertEqual(na_base(loja, DECIDIR, caso, "pedir_info", MOTIVO, "banco", "ana"), "registo_documento_pedido")

    def test_pedir_um_documento_deixa_o_caso_a_espera_do_dono(self) -> None:
        loja, caso, documento = self.registo()
        codigo, texto = self.docs("ana", f"pedir-documento {caso} bi", MOTIVO)
        self.assertEqual((codigo, "pedido:" in texto), (0, True), texto)
        self.assertEqual(self.caso(caso), ("em_analise", True, [f"primeira:pedir_info:pedir_bi: {MOTIVO}"]))
        self.assertIn("espera pelo dono", self.docs("ana", "documentos")[1])
        self.c.execute("SELECT onboarding_id::text FROM platform.kyc_check WHERE id = %s", (documento,))
        self.documento(self.c.fetchone()[0], loja)
        self.assertNotIn("espera pelo dono", self.docs("ana", "documentos")[1])
        self.assertEqual(self.docs("ana", f"pedir-documento {caso} passaporte")[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(self.docs("ana", f"pedir-documento {caso}")[0], bg.SAIDA_PEDIDO_INVALIDO)
        loja, caso, _ = self.registo(tipo="categoria")
        self.assertEqual(na_base(loja, DECIDIR, caso, "pedir_info", MOTIVO, "bi", "ana"), "registo_sem_documento_a_pedir")

    def test_um_recurso_e_visto_por_outra_pessoa(self) -> None:
        loja, caso, _ = self.registo()
        na_base(loja, DECIDIR, caso, "rejeitar", MOTIVO, None, "ana")
        self.c.execute("UPDATE platform.review_case SET estado = 'recurso_aberto', efeito_pendente_at = NULL "
                       "WHERE id = %s", (caso,))
        self.assertIn("RECURSO", self.docs("rui", "documentos")[1])
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_pede_outra_pessoa")
        self.assertEqual(na_base(loja, DECIDIR, caso, "pedir_info", MOTIVO, "bi", "rui"), "registo_sem_documento_a_pedir")
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "rui"), "registo_aprovado")
        self.assertEqual(self.caso(caso), (
            "decidido_final", True, [f"primeira:rejeitar:{MOTIVO}", f"recurso:aprovar:{MOTIVO}"]))

    # ------------------------------------------------------------------ o que a base recusa

    def test_a_base_recusa_o_que_nao_e_um_caso_a_espera(self) -> None:
        loja, caso, documento = self.registo()
        outra = self.registo()[0]
        self.assertEqual(na_base(outra, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_desconhecido")
        self.assertEqual(na_base(outra, ABRIR, documento, chave(), "ana"), "documento_desconhecido")
        for decisao, motivo, tipo, quem in (
            ("escalar", MOTIVO, None, "ana"), (None, MOTIVO, None, "ana"), ("aprovar", "ok", None, "ana"),
            ("aprovar", None, None, "ana"), ("aprovar", "x" * 101, None, "ana"), ("aprovar", MOTIVO, None, None),
            ("aprovar", MOTIVO, None, "Ana Maria"), ("pedir_info", MOTIVO, None, "ana"),
            ("pedir_info", MOTIVO, "passaporte", "ana"),
        ):
            with self.subTest(decisao=decisao, motivo=motivo, tipo=tipo, quem=quem), \
                    self.assertRaisesRegex(Exception, "23514"):
                na_base(loja, DECIDIR, caso, decisao, motivo, tipo, quem)
        for token, quem in ((b"curta", "ana"), (chave(), "Ana Maria"), (chave(), None)):
            with self.subTest(quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(loja, ABRIR, documento, token, quem)
        self.assertEqual(self.rasto(loja), [])
        # Um nome de produto e um caso de Trust & Safety tem a sua porta.
        self.c.execute("UPDATE platform.review_case SET tipo = 'es_falhado' WHERE id = %s", (caso,))
        self.assertEqual(na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana"), "registo_desconhecido")
        self.assertEqual(na_base(loja, ABRIR, documento, chave(), "ana"), "documento_desconhecido")
        self.assertNotIn(caso, self.docs("ana", "documentos")[1])

    def test_um_documento_apagado_nao_se_abre(self) -> None:
        loja, _, documento = self.registo()
        self.c.execute("UPDATE platform.kyc_check SET extraido_enc = NULL WHERE id = %s", (documento,))
        self.assertEqual(na_base(loja, ABRIR, documento, chave(), "ana"), "documento_desconhecido")
        self.assertNotIn(documento, self.docs("ana", "documentos")[1])

    # ------------------------------------------------------------------ quem pode

    def test_so_o_portao_executa_e_so_o_lote_ve_as_tabelas(self) -> None:
        loja, caso, documento = self.registo()
        for papel in ("app", "batch", "identity"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            conexao.autocommit = True
            cursor = conexao.cursor()
            for sql, valores in (("SELECT platform.revisao_documentos_ler()", ()),
                                 (ABRIR, (documento, chave(), "ana")), (DECIDIR, (caso, "aprovar", MOTIVO, None, "ana"))):
                with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                    cursor.execute(sql, valores)
        for papel in ("app", "identity", "breakglass"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            conexao.autocommit = True
            proibidos = ["SELECT 1 FROM platform.kyc_acesso"]
            if papel == "app":
                # Desde a 0178 a aplicacao escreve que o SMS saiu, e so isso: nao le o que o aviso diz, nem o muda.
                proibidos += [f"SELECT {coluna} FROM platform.onboarding_aviso"
                              for coluna in ("aviso", "motivo_publico", "tentativas", "tentado_at", "criado_at")]
                proibidos += ["UPDATE platform.onboarding_aviso SET aviso = 'aprovado'",
                              "INSERT INTO platform.onboarding_aviso DEFAULT VALUES", "DELETE FROM platform.onboarding_aviso"]
            else:
                proibidos.append("SELECT 1 FROM platform.onboarding_aviso")
            for sql in proibidos:
                with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                    conexao.cursor().execute(sql)
        # A chave escreve-a so a funcao, depois do rasto: o lote gasta-a, e nao a cria nem a prolonga.
        lote = ligacao.ligar("batch")
        self.addCleanup(lote.close)
        lote.autocommit = True
        for sql in ("INSERT INTO platform.kyc_acesso DEFAULT VALUES", "UPDATE platform.kyc_acesso SET expira_at = now()",
                    "UPDATE platform.onboarding_aviso SET aviso = 'aprovado'"):
            with self.subTest(sql=sql), self.assertRaisesRegex(Exception, "42501"):
                lote.cursor().execute(sql)

    def test_a_aplicacao_nao_ganha_nada_com_a_variavel(self) -> None:
        self.registo()
        conexao = ligacao.ligar("app")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.leitura_documentos', 'on', true)")
        # `kamba_app` nem le a tabela; a politica e so do dono das funcoes.
        with self.assertRaisesRegex(Exception, "42501"):
            cursor.execute("SELECT count(*) FROM platform.review_case")
        self.c.execute("SELECT polroles::regrole[]::text FROM pg_policy WHERE polname = 'documentos_por_decidir'")
        self.assertEqual(self.c.fetchone()[0], "{kamba_migrator}")

    def test_todos_os_desfechos_tem_texto(self) -> None:
        self.c.execute("SELECT string_agg(prosrc, '') FROM pg_proc WHERE proname = ANY(%s)", (list(FUNCOES),))
        devolvidos = set(re.findall(r"'((?:registo|documento)_[a-z_]+|falta_outra_pessoa)'", self.c.fetchone()[0]))
        self.assertEqual(len(devolvidos), 11)
        self.assertEqual(devolvidos - set(bg.DESFECHOS), set())

    def test_o_que_se_le_nao_leva_identificadores(self) -> None:
        loja, caso, _ = self.registo()
        [linha] = [x for x in json.loads(json.dumps(self._ler())) if x["id"] == caso]
        # As que a pagina dos gestores desenha (KAM-656). Dos revisores vai o resumo do codigo, e dos donos nada.
        chaves = Path(__file__).resolve().parents[1] / "tests" / "chaves_da_gestao.json"
        self.assertEqual(sorted(linha), json.loads(chaves.read_text(encoding="utf-8"))["documentos"])
        self.assertEqual(set(linha["documentos"][0]), {"id", "tipo", "marcas", "segundos"})
        self.assertEqual(linha["loja"], loja)

    def _ler(self) -> list[dict]:
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.revisao_documentos_ler()")
        lido = cursor.fetchone()[0]
        return json.loads(lido) if isinstance(lido, str) else lido

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        loja, caso, _ = self.registo()
        na_base(loja, DECIDIR, caso, "aprovar", MOTIVO, None, "ana")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.c.execute(
            "SELECT to_regclass('platform.onboarding_aviso'), to_regclass('platform.kyc_acesso'), "
            "(SELECT count(*) FROM pg_proc WHERE proname = ANY(%s)), "
            "(SELECT count(*) FROM pg_policy WHERE polname = 'documentos_por_decidir')", (list(FUNCOES),))
        self.assertEqual(tuple(self.c.fetchone()), (None, None, 0, 0))
        self.assertEqual(self.caso(caso)[0], "decidido")
