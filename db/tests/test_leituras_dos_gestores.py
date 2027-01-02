"""Gate 8: a pagina dos gestores le por duas portas, deixa rasto de cada leitura e nao decide nada (KAM-651)."""

from __future__ import annotations

import json
import os
import re
import time
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
from tests import factories
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, sqlstate
from tests.test_breakglass import _ComCadeiaDePlataforma, _desligar, _religar

ABRIR = "SELECT platform.gestao_leitura_abrir(%s, %s, %s)"
LINHAS = "SELECT platform.gestao_leitura_linhas(%s, %s)"
#: As dez da pagina. E a mao de proposito: uma a mais na base tem de avermelhar aqui.
LISTAS = ("casos", "retidos", "paradas", "anomalias", "limitacoes", "nomes", "por-nascer", "documentos", "mensalidades", "custos")


def _ligar_da_pagina(caso: unittest.TestCase):
    """Uma ligacao com o papel da pagina, que fecha no fim do ensaio."""
    destino = ligacao.alvo()
    conexao = pg8000.dbapi.connect(
        user=bootstrap.PAPEL_DA_GESTAO, password=os.environ[bootstrap.VARIAVEL_DO_PAPEL_DA_GESTAO],
        host=destino.host, port=destino.porta, database=destino.base, application_name="kamba-db:ensaio-gestao")
    caso.addCleanup(conexao.close)
    return conexao


class TestLeiturasDosGestores(_ComCadeiaDePlataforma):
    def setUp(self) -> None:
        super().setUp()
        self.pessoa = f"ensaio-{uuid.uuid4().hex[:12]}"
        self._actores.append(self.pessoa)
        self.sessao = uuid.uuid4().hex
        self.conexao = _ligar_da_pagina(self)
        self.cursor = self.conexao.cursor()

        def limpar() -> None:
            admin = ligacao.ligar("admin")
            admin.cursor().execute("DELETE FROM platform.gestao_leituras WHERE pessoa = %s", (self.pessoa,))
            admin.commit()
            admin.close()
        self.addCleanup(limpar)

    def _abrir(self, lista: str = "nomes", *, confirmar: bool = True) -> str:
        self.cursor.execute(ABRIR, (self.pessoa, lista, self.sessao))
        chave = str(self.cursor.fetchone()[0])
        if confirmar:
            self.conexao.commit()
        return chave

    def _ler(self, lista: str, chave: str | None):
        self.cursor.execute(LINHAS, (lista, chave))
        linhas = self.cursor.fetchone()[0]
        self.conexao.commit()
        return linhas

    def _recusa(self, sql: str, parametros: tuple = (), estado: str = PRIVILEGIO_INSUFICIENTE) -> None:
        with self.assertRaises(pg8000.dbapi.Error) as erro:
            self.cursor.execute(sql, parametros)
        self.conexao.rollback()
        self.assertEqual(sqlstate(erro.exception), estado)

    def _encadear(self) -> int:
        """O que o lote faz em cada volta."""
        lote = self.ligar("batch")
        c = lote.cursor()
        c.execute("SELECT platform.gestao_leituras_encadear()")
        lote.commit()
        return c.fetchone()[0]

    def _rasto(self) -> list[tuple]:
        self._encadear()
        return [tuple(l) for l in self.consultar(
            "SELECT actor_type, action, entity, entity_id FROM platform.audit_log "
            "WHERE tenant_id IS NULL AND actor_id = %s ORDER BY id", (self.pessoa,))]

    def test_cada_abertura_passa_para_a_cadeia_uma_vez_e_com_a_chave_dela(self) -> None:
        chave = self._abrir("nomes")
        self._abrir("casos", confirmar=False)
        self.assertEqual(self._encadear(), 1)
        self.assertEqual(self._encadear(), 0)
        self.conexao.rollback()
        linhas = self.consultar(
            "SELECT entity_id, payload_hash = sha256(convert_to(%s, 'UTF8')) FROM platform.audit_log "
            "WHERE tenant_id IS NULL AND actor_id = %s", (chave, self.pessoa))
        self.assertEqual([tuple(l) for l in linhas], [(f"gestao/nomes/{self.sessao}", True)])
        # Encadeada, a chave continua a servir ate ao minuto.
        self._ler("nomes", chave)

    def test_com_a_auditoria_parada_nao_se_abre_mais_nada(self) -> None:
        self._abrir()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        for minutos, abre in ((14, True), (16, False)):
            admin.cursor().execute(
                "UPDATE platform.gestao_leituras SET aberta_at = now() - make_interval(mins => %s) WHERE pessoa = %s",
                (minutos, self.pessoa))
            admin.commit()
            with self.subTest(minutos=minutos):
                self._abrir() if abre else self._recusa(ABRIR, (self.pessoa, "nomes", self.sessao), "55000")
        self._encadear()
        self._abrir()

    def test_cada_lista_le_se_e_fica_escrito_quem_a_leu(self) -> None:
        for lista in LISTAS:
            with self.subTest(lista=lista):
                self.assertIsInstance(self._ler(lista, self._abrir(lista)), list)
        self.assertEqual(self._rasto(), [
            ("staff", "breakglass.action", "host", f"gestao/{lista}/{self.sessao}") for lista in LISTAS])

    def test_le_o_que_a_consola_le(self) -> None:
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        loja = factories.tenant(c)
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
        c.execute("INSERT INTO platform.payment_confirmation_suspensions (tenant_id, operador, motivo) "
                  "VALUES (%s, 'ensaio', 'ensaio das leituras')", (loja,))
        admin.commit()

        def limpar() -> None:
            c.execute("SELECT set_config('app.tenant_id', %s, false)", (loja,))
            c.execute("DELETE FROM platform.payment_confirmation_suspensions WHERE tenant_id = %s", (loja,))
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (loja,))
            admin.commit()
        self.addCleanup(limpar)
        consola = self.ligar("breakglass").cursor()
        consola.execute("SELECT platform.breakglass_ler('paradas', '')")
        sem_idade = lambda linhas: [{k: v for k, v in l.items() if k not in ("segundos", "vista")} for l in linhas]  # noqa: E731
        lidas = sem_idade(self._ler("paradas", self._abrir("paradas")))
        self.assertIn(loja, [l["loja"] for l in lidas])
        self.assertEqual(lidas, sem_idade(consola.fetchone()[0]))

    def test_quem_desfaz_a_abertura_nao_chega_a_ler(self) -> None:
        self._recusa(LINHAS, ("nomes", self._abrir(confirmar=False)))
        chave = self._abrir(confirmar=False)
        self.conexao.rollback()
        self._recusa(LINHAS, ("nomes", chave))
        self.cursor.execute("SAVEPOINT s")
        chave = self._abrir(confirmar=False)
        self.cursor.execute("RELEASE SAVEPOINT s")
        self._recusa(LINHAS, ("nomes", chave))
        self.assertEqual(self._rasto(), [])

    def test_a_chave_serve_a_lista_dela_e_mais_nenhuma(self) -> None:
        chave = self._abrir("nomes")
        for lista, outra in (("casos", chave), ("nomes", str(uuid.uuid4())), ("nomes", None), (None, chave)):
            with self.subTest(lista=lista):
                self._recusa(LINHAS, (lista, outra))

    def test_a_chave_acaba_ao_fim_de_um_minuto(self) -> None:
        chave = self._abrir()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        for segundos, serve in ((55, True), (65, False)):
            c.execute("UPDATE platform.gestao_leituras SET aberta_at = now() - make_interval(secs => %s) WHERE pessoa = %s",
                      (segundos, self.pessoa))
            admin.commit()
            with self.subTest(segundos=segundos):
                self._ler("nomes", chave) if serve else self._recusa(LINHAS, ("nomes", chave))

    def test_uma_transaccao_aberta_nao_prolonga_a_chave(self) -> None:
        chave = self._abrir()
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        c.execute("UPDATE platform.gestao_leituras SET aberta_at = now() - interval '57 seconds' WHERE pessoa = %s", (self.pessoa,))
        admin.commit()
        self.cursor.execute(LINHAS, ("nomes", chave))
        self.cursor.fetchone()
        time.sleep(3.5)
        self._recusa(LINHAS, ("nomes", chave))

    def test_cada_lista_tem_as_chaves_que_a_pagina_le(self) -> None:
        """O `chaves_da_gestao.json` e o que o `gestao.test.ts` desenha. Uma chave que mude de nome avermelha aqui."""
        corpo = self.consultar("SELECT pg_get_functiondef('platform.breakglass_ler(text, text)'::regprocedure)")[0][0]
        esperadas = json.loads((Path(__file__).parent / "chaves_da_gestao.json").read_text(encoding="utf-8"))
        # Os custos nao tem casos, e a folha deles confere-se ao lado da consola.
        self.assertEqual(set(esperadas), set(LISTAS) - {"custos"})
        juntas = set(re.findall(r"jsonb_build_object\('(loja)', v_loja\.id, '(nome)'", corpo)[0])
        # A dos registos e a das mensalidades vem de outras funcoes, e conferem-nas o `test_uma_pessoa_ve_os_documentos.py`
        # e o `test_uma_pessoa_ve_as_mensalidades_na_pagina.py`.
        for lista, chaves in ((l, c) for l, c in esperadas.items() if l not in ("documentos", "mensalidades")):
            with self.subTest(lista=lista):
                ramo = corpo.split(f"WHEN '{lista}' THEN\n", 1)[1].split("INTO v_linhas", 1)[0]
                ramo = re.sub(r" IN \([^)]*\)", "", ramo)
                self.assertEqual(sorted(set(re.findall(r"'([a-z_]+)', ", ramo)) | juntas), chaves)

    def test_sem_pessoa_sessao_ou_lista_da_pagina_nao_ha_abertura(self) -> None:
        for pessoa, lista, sessao in (
            (None, "nomes", self.sessao), ("", "nomes", self.sessao), ("Armando", "nomes", self.sessao),
            (self.pessoa, "nomes", None), (self.pessoa, "nomes", "x"), (self.pessoa, None, self.sessao),
            (self.pessoa, "mortos", self.sessao), (self.pessoa, "lojas", self.sessao), (self.pessoa, "loja", self.sessao),
            (self.pessoa, "nomes/x", self.sessao),
        ):
            with self.subTest(pessoa=pessoa, lista=lista, sessao=sessao):
                self._recusa(ABRIR, (pessoa, lista, sessao), "23502" if None in (pessoa, lista, sessao) else VIOLACAO_DE_CHECK)

    def test_nao_executa_mais_nada_e_nao_toca_em_tabela_nenhuma(self) -> None:
        executa = [l[0] for l in self.consultar(
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public') "
            "AND has_schema_privilege('kamba_gestao', n.oid, 'USAGE') "
            "AND has_function_privilege('kamba_gestao', p.oid, 'EXECUTE') ORDER BY 1")]
        self.assertEqual(executa, ["gestao_entrada_registar", "gestao_leitura_abrir", "gestao_leitura_linhas"])
        alcanca = self.consultar(
            "SELECT c.oid::regclass::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%%' "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND (has_any_column_privilege('kamba_gestao', c.oid, 'SELECT') "
            "OR has_any_column_privilege('kamba_gestao', c.oid, 'INSERT') "
            "OR has_any_column_privilege('kamba_gestao', c.oid, 'UPDATE') "
            "OR has_table_privilege('kamba_gestao', c.oid, 'DELETE, TRUNCATE'))")
        self.assertEqual([l[0] for l in alcanca], [])

    def test_as_portas_das_decisoes_recusam_no(self) -> None:
        for sql in ("SELECT platform.breakglass_ler('nomes', '')",
                    "SELECT platform.breakglass_registar('breakglass.action', 'x', 'x', '\\x00')",
                    "SELECT platform.revisao_caso_responder(NULL, NULL, NULL, NULL, NULL)",
                    "SELECT 1 FROM platform.audit_log", "SELECT 1 FROM platform.tenants"):
            with self.subTest(sql=sql):
                with self.assertRaises(pg8000.dbapi.Error) as erro:
                    self.cursor.execute(sql)
                self.conexao.rollback()
                # Uma funcao com outra assinatura dava 42883, e o caso deixava de provar a recusa.
                self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)


class TestAConsolaNaoDependeDaPagina(_ComCadeiaDePlataforma):
    """Uma pagina tomada por alguem prende o que puder, e a consola continua a escrever e a parar lojas."""

    def setUp(self) -> None:
        super().setUp()
        self.pessoa = f"ensaio-{uuid.uuid4().hex[:12]}"
        self._actores.append(self.pessoa)
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        c = admin.cursor()
        self.loja = factories.tenant(c)
        admin.commit()

        def limpar() -> None:
            c.execute("SELECT set_config('app.tenant_id', %s, false)", (self.loja,))
            c.execute("DELETE FROM platform.payment_confirmation_suspensions WHERE tenant_id = %s", (self.loja,))
            # A suspensao escreve um `settings.update` na cadeia da loja, e deixado ca prende as descidas da 0107.
            _desligar(c)
            c.execute("DELETE FROM platform.audit_log WHERE tenant_id = %s", (self.loja,))
            _religar(c)
            c.execute("DELETE FROM platform.audit_heads WHERE chave = %s::uuid", (self.loja,))
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (self.loja,))
            c.execute("DELETE FROM platform.gestao_leituras WHERE pessoa = %s", (self.pessoa,))
            admin.commit()
        self.addCleanup(limpar)

    def test_a_consola_escreve_com_todas_as_ligacoes_da_pagina_a_prender(self) -> None:
        presas = [_ligar_da_pagina(self) for _ in range(4)]
        for conexao in presas:
            c = conexao.cursor()
            # Todas as listas, abertas e lidas, sem confirmar nada.
            for lista in LISTAS:
                c.execute(ABRIR, (self.pessoa, lista, uuid.uuid4().hex))
            conexao.commit()
            c.execute(ABRIR, (self.pessoa, "paradas", uuid.uuid4().hex))
            chave = str(c.fetchone()[0])
            conexao.commit()
            c.execute(ABRIR, (self.pessoa, "casos", uuid.uuid4().hex))
            c.execute(LINHAS, ("paradas", chave))
        # O tecto de ligacoes e do papel, e nao da pagina.
        with self.assertRaises(pg8000.dbapi.Error) as erro:
            _ligar_da_pagina(self)
        self.assertEqual(sqlstate(erro.exception), "53300")
        with self.assertRaises(pg8000.dbapi.Error):
            presas[0].cursor().execute("ALTER ROLE kamba_gestao CONNECTION LIMIT 50")
        presas[0].rollback()
        presas[0].cursor().execute(ABRIR, (self.pessoa, "casos", uuid.uuid4().hex))

        consola = self.ligar("breakglass")
        c = consola.cursor()
        c.execute("SET lock_timeout = '2s'")
        for accao in ("breakglass.open", "breakglass.action", "breakglass.close"):
            c.execute("SELECT platform.breakglass_registar(%s, %s, 'ensaio', sha256('x'))", (accao, self.pessoa))
            consola.commit()
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (self.loja,))
        c.execute("SELECT platform.confirmacoes_suspender(NULL, 'ensaio com a pagina a prender', %s)", (self.pessoa,))
        consola.commit()
        # E o lote passa as aberturas confirmadas, com as outras por confirmar.
        lote = self.ligar("batch")
        c = lote.cursor()
        c.execute("SET lock_timeout = '2s'")
        c.execute("SELECT platform.gestao_leituras_encadear()")
        self.assertGreaterEqual(c.fetchone()[0], 4 * (len(LISTAS) + 1) - 3)
        lote.commit()

    def test_a_pagina_nao_chega_a_trinco_nenhum_e_os_servicos_sim(self) -> None:
        com = self.consultar(
            "SELECT r.rolname, count(*) FILTER (WHERE has_function_privilege(r.oid, p.oid, 'EXECUTE')), count(*) "
            "FROM pg_proc p CROSS JOIN pg_roles r WHERE p.pronamespace = 'pg_catalog'::regnamespace "
            "AND p.proname ~ '^pg_(try_)?advisory' AND r.rolname = ANY(%s) GROUP BY 1",
            ([*bootstrap.ATRIBUTOS, bootstrap.PAPEL_DA_GESTAO],))
        self.assertEqual(len(com), len(bootstrap.ATRIBUTOS) + 1)
        for papel, executa, ha in com:
            with self.subTest(papel=papel):
                self.assertGreater(ha, 10)
                self.assertEqual(executa, 0 if papel == bootstrap.PAPEL_DA_GESTAO else ha)


class TestPapelDaGestao(_ComCadeiaDePlataforma):
    def _atributos(self) -> tuple:
        return tuple(self.consultar(
            "SELECT rolcanlogin, rolpassword IS NOT NULL FROM pg_authid WHERE rolname = 'kamba_gestao'")[0])

    def test_sem_palavra_passe_o_papel_existe_e_nao_entra(self) -> None:
        self.addCleanup(bootstrap.aplicar)
        self.assertEqual(self._atributos(), (True, True))
        sem = {k: v for k, v in os.environ.items() if k != bootstrap.VARIAVEL_DO_PAPEL_DA_GESTAO}
        dito = [l for l in bootstrap.aplicar(sem) if bootstrap.PAPEL_DA_GESTAO in l]
        self.assertEqual(self._atributos(), (False, False))
        self.assertIn("nao entra", dito[0])
        bootstrap.aplicar()
        self.assertEqual(self._atributos(), (True, True))


if __name__ == "__main__":
    unittest.main()
