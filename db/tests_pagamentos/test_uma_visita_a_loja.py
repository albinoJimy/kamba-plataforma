"""Duas pessoas da KAMBA dizem que uma loja existe, e onde; sem elas a base recusa o nivel 2 (KAM-677, revisao `0235`).

As 20 vendas medem-se em `packages/core-ts/tests/confianca.test.ts`, e as duas condicoes juntas, com o processo de lote, em
`packages/core-ts/tests_bd/confianca.bd.test.ts`. Aqui, a consola, as funcoes, a guarda do nivel, os papeis e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import datetime
import re
import threading
import uuid
from pathlib import Path

import ligacao
from tests import factories
from tests.base import VIOLACAO_DE_CHECK, ComBase, ConsultaDoTypeScript, alembic, alembic_ok
from tests.portao import na_base, na_consola
from tests.test_kyc_schema import caso as novo_caso
from tests.test_kyc_schema import verificacao

RAIZ = Path(__file__).resolve().parents[2]
CONFIANCA = RAIZ / "packages" / "core-ts" / "src" / "confianca"
[REVISAO] = (RAIZ / "db" / "migrations" / "versions").glob("*_visita_a_loja.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

REGISTAR = "SELECT platform.visita_registar(%s, %s, %s, %s, %s)"
CONFIRMAR = "SELECT platform.visita_confirmar(%s, %s, %s)"
ANULAR = "SELECT platform.visita_anular(%s, %s, %s)"
DIA, MORADA, VIU = "2027-01-01", "Maianga, rua Amilcar Cabral, ao lado da farmacia", "loja aberta, com montra e stock"
NOTA = "liguei ao dono por video, e vi a montra"
FUNCOES = ("visitas_ler", "visita_registar", "visita_confirmar", "visita_anular")


class TestVisita(ComBase):
    def setUp(self) -> None:
        super().setUp()
        conexao = ligacao.ligar("admin")
        conexao.autocommit = True
        self.addCleanup(conexao.close)
        self.c = conexao.cursor()
        self.lojas: list[str] = []
        self.addCleanup(self._limpar)
        self.loja = self.nova_loja()

    def _limpar(self) -> None:
        self.c.execute("SET session_replication_role = replica")
        for tabela, coluna in (("store_visit", "tenant_id"), ("trust_level", "tenant_id"), ("kyc_check", "tenant_id"),
                               ("onboarding_case", "tenant_id"), ("tenants", "id")):
            self.c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
            if self.c.fetchone()[0]:
                self.c.execute(f"DELETE FROM platform.{tabela} WHERE {coluna} = ANY(%s::uuid[])", (self.lojas,))
        self.c.execute("SET session_replication_role = origin")

    def nova_loja(self, nivel: int = 1) -> str:
        loja = factories.tenant(self.c)
        self.lojas.append(loja)
        registo, _ = novo_caso(self.c, tenant_id=loja, fase="activo")
        verificacao(self.c, registo, loja, resultado="k1_ok")
        factories.confianca(self.c, loja, nivel=nivel, tecto=15_000_000)
        return loja

    def registar(self, quem: str = "ana", loja: str | None = None, dia: str | None = DIA, morada: str | None = MORADA,
                 viu: str | None = VIU) -> str:
        return na_base("", REGISTAR, loja or self.loja, dia, morada, viu, quem)

    def visita(self, loja: str | None = None) -> tuple[str, str]:
        """`(id, estado)` da ultima."""
        self.c.execute("SELECT visit_id::text, estado FROM platform.store_visit WHERE tenant_id = %s ORDER BY registada_em DESC LIMIT 1",
                       (loja or self.loja,))
        return tuple(self.c.fetchone())

    def confirmada(self, loja: str | None = None) -> str:
        self.assertEqual(self.registar(loja=loja), "visita_registada")
        visita = self.visita(loja)[0]
        self.assertEqual(na_base("", CONFIRMAR, visita, NOTA, "bruno"), "visita_confirmada")
        return visita

    def subir(self, loja: str, nivel: int = 2, tecto: int = 50_000_000, motivo: str = "historico_independente") -> tuple[str, tuple]:
        """O que o recalculo escreve."""
        q = ConsultaDoTypeScript("SQL_DEFINIR_NIVEL", CONFIANCA / "sql.ts")
        return q.sql, q.args(loja, nivel, str(tecto), motivo, "sistema:2027-01-02.3", "2027-01-02.3", None)

    def no_lote(self):
        conexao = ligacao.ligar("batch")
        conexao.autocommit = True
        self.addCleanup(conexao.close)
        return conexao.cursor()

    # ---------------------------------------------------------------- as duas pessoas

    def test_pela_consola_uma_regista_outra_confirma_e_a_mesma_nao_faz_as_duas(self) -> None:
        codigo, texto = na_consola("ana", f"registar-visita {self.loja} {DIA}", MORADA, VIU)
        self.assertEqual((codigo, "ainda nao conta" in texto), (0, True), texto)
        visita, estado = self.visita()
        self.assertEqual(estado, "registada")
        lista = na_consola("bruno", "visitas")[1]
        for dito in ("FALTA OUTRA PESSOA", self.loja, "nivel 1", f"visitada a {DIA}, em: {MORADA}", VIU, "registou ana"):
            self.assertIn(dito, lista)
        self.assertIn("nao conta duas vezes", na_consola("ana", "visitas", f"confirmar-visita {visita}", NOTA)[1])
        self.assertIn("veja primeiro", na_consola("bruno", f"confirmar-visita {visita}", NOTA)[1])
        self.assertEqual(self.visita()[1], "registada")
        codigo, texto = na_consola("bruno", "visitas", f"confirmar-visita {visita}", NOTA)
        self.assertEqual((codigo, "confirmada. Com ela" in texto), (0, True), texto)
        self.c.execute("SELECT visitada_em::text, morada, o_que_viu, registada_por, confirmada_por, confirmada_nota, confirmada_em IS NOT NULL "
                       "FROM platform.store_visit WHERE visit_id = %s", (visita,))
        self.assertEqual(tuple(self.c.fetchone()), (DIA, MORADA, VIU, "ana", "bruno", NOTA, True))
        self.assertIn(f"confirmou bruno: {NOTA}", na_consola("carla", "visitas")[1])
        self.c.execute("SELECT actor_type, actor_id, entity_id FROM platform.audit_log WHERE tenant_id = %s AND entity = 'store_visit' "
                       "ORDER BY id", (self.loja,))
        self.assertEqual([tuple(l) for l in self.c.fetchall()],
                         [("staff", "ana", f"{visita}:registada"), ("staff", "bruno", f"{visita}:confirmada")])

    def test_uma_visita_confirmada_so_deixa_de_valer_com_duas_pessoas(self) -> None:
        visita = self.confirmada()
        self.assertIn("continua a contar", na_consola("ana", "visitas", f"anular-visita {visita}", "a morada era de outra loja")[1])
        self.assertEqual(self.visita(), (visita, "confirmada"))
        lista = na_consola("bruno", "visitas")[1]
        self.assertRegex(lista, r"ana QUER ANULA-LA, ha 0h00m: a morada era de outra loja")
        self.assertIn("nao conta duas vezes", na_consola("ana", "visitas", f"anular-visita {visita}", "outra vez")[1])
        codigo, texto = na_consola("bruno", "visitas", f"anular-visita {visita}", "fui la e nao existe")
        self.assertEqual((codigo, "volta ao 1 em minutos" in texto), (0, True), texto)
        self.c.execute("SELECT estado, registada_por, confirmada_por, anular_por, anular_nota, anulada_por, anulada_nota "
                       "FROM platform.store_visit WHERE visit_id = %s", (visita,))
        self.assertEqual(tuple(self.c.fetchone()),
                         ("anulada", "ana", "bruno", "ana", "a morada era de outra loja", "bruno", "fui la e nao existe"))
        self.assertEqual(na_base("", ANULAR, visita, "outra vez", "carla"), "visita_ja_decidida")
        # A de antes fica, e a loja pode voltar a ser visitada.
        self.confirmada()
        self.c.execute("SELECT count(*) FROM platform.store_visit WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(self.c.fetchone()[0], 2)

    def test_quem_viu_a_lista_antes_de_ela_mudar_volta_a_ve_la(self) -> None:
        """Quem ia dar o primeiro passo da anulacao nao da o segundo sem o saber."""
        visita = self.confirmada()

        def entretanto(*_: object) -> None:
            if not feito:
                feito.append(na_base("", ANULAR, visita, "a loja mudou", "carla"))

        feito: list[str] = []
        # A linha do registo sai antes de cada accao: a primeira e a lista, a segunda a anulacao.
        passos = iter((lambda *_: None, entretanto))
        texto = na_consola("bruno", "visitas", f"anular-visita {visita}", "nao atende", gravar=lambda *a: next(passos)(*a))[1]
        self.assertEqual(feito, ["visita_falta_outra"])
        self.assertIn("veja primeiro", texto)
        self.assertEqual(self.visita(), (visita, "confirmada"))

    def test_desistir_de_uma_por_confirmar_basta_uma_pessoa(self) -> None:
        self.assertEqual(self.registar(), "visita_registada")
        self.assertEqual(self.registar("bruno"), "visita_ja_ha")
        visita = self.visita()[0]
        self.assertEqual(na_base("", ANULAR, visita, "enganei-me na loja", "ana"), "visita_desistida")
        self.assertEqual(na_base("", CONFIRMAR, visita, NOTA, "bruno"), "visita_ja_decidida")
        self.assertEqual(self.registar("bruno"), "visita_registada")

    def test_duas_confirmacoes_ao_mesmo_tempo_so_uma_vale(self) -> None:
        self.registar()
        visita, ditos = self.visita()[0], []
        juntas = threading.Barrier(2)

        def confirmar(quem: str) -> None:
            juntas.wait(10)
            ditos.append(na_base("", CONFIRMAR, visita, NOTA, quem))

        fios = [threading.Thread(target=confirmar, args=(q,)) for q in ("bruno", "carla")]
        for f in fios:
            f.start()
        for f in fios:
            f.join(20)
        self.assertEqual(sorted(ditos), ["visita_confirmada", "visita_ja_decidida"])

    def test_a_loja_que_saiu_nao_se_mostra_nem_se_confirma(self) -> None:
        self.registar()
        visita = self.visita()[0]
        self.c.execute("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = %s", (self.loja,))
        self.assertNotIn(MORADA, na_consola("bruno", "visitas")[1])
        self.assertEqual(na_base("", CONFIRMAR, visita, NOTA, "bruno"), "visita_sem_loja")
        self.assertEqual(self.visita()[1], "registada")
        self.assertEqual(na_base("", ANULAR, visita, "a loja saiu", "bruno"), "visita_desistida")

    def test_o_que_se_recusa_nao_escreve_nada(self) -> None:
        amanha = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=2)).date().isoformat()
        self.assertEqual(self.registar(dia=amanha), "visita_sem_data")
        self.assertEqual(self.registar(dia=None), "visita_sem_data")
        self.assertEqual(self.registar(loja=str(uuid.uuid4())), "visita_sem_loja")
        for campos in ({"quem": "Ana Maria"}, {"quem": None}, {"morada": "rua"}, {"morada": None}, {"viu": "ok"},
                       {"viu": "o dono e o 9 2 3 4 5 6 7 8 9"}):
            with self.subTest(**campos), self.assertRaisesRegex(Exception, "23514"):
                self.registar(**campos)
        for linhas in ((f"registar-visita {self.loja}",), (f"registar-visita {self.loja} ontem",), (f"registar-visita {self.loja} {amanha}",),
                       (f"registar-visita {self.loja} {DIA}", "rua"), (f"registar-visita {self.loja} {DIA}", MORADA, "923456789"),
                       ("visitas ja",), ("confirmar-visita",)):
            with self.subTest(linhas=linhas):
                self.assertIn("Nada mudou.", na_consola("ana", *linhas)[1])
        self.c.execute("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = %s", (self.loja,))
        self.assertEqual(self.registar(), "visita_sem_loja")
        self.assertEqual(na_base("", CONFIRMAR, str(uuid.uuid4()), NOTA, "bruno"), "visita_desconhecida")
        self.assertIn("nao ha nenhuma visita com este id", na_consola("ana", f"anular-visita {uuid.uuid4()}", "nao existe")[1])
        self.c.execute("SELECT count(*) FROM platform.store_visit WHERE tenant_id = %s", (self.loja,))
        self.assertEqual(self.c.fetchone()[0], 0)

    # ---------------------------------------------------------------- o nivel 2

    def test_sem_visita_confirmada_a_base_recusa_o_nivel_2(self) -> None:
        vizinha = self.nova_loja()
        self.confirmada(vizinha)
        lote = self.no_lote()

        def recusa(loja: str, **campos: object) -> None:
            with self.assertRaises(Exception) as visto:
                lote.execute(*self.subir(loja, **campos))
            self.assertIn(VIOLACAO_DE_CHECK, str(visto.exception))

        recusa(self.loja)
        self.registar()
        recusa(self.loja)
        visita = self.visita()[0]
        na_base("", CONFIRMAR, visita, NOTA, "bruno")
        recusa(self.loja, motivo="recalibracao")
        lote.execute(*self.subir(self.loja))
        self.assertEqual(len(lote.fetchall()), 1)
        # La em cima o tecto recalibra-se. Com a visita anulada, ja nem isso: so se sai.
        lote.execute(*self.subir(self.loja, tecto=40_000_000, motivo="recalibracao"))
        na_base("", ANULAR, visita, "a loja fechou", "ana")
        self.assertNotIn(self.loja, self.a_descer(lote), "com uma so pessoa nada muda")
        na_base("", ANULAR, visita, "a loja fechou", "bruno")
        recusa(self.loja, motivo="recalibracao")
        self.assertIn(self.loja, self.a_descer(lote))
        lote.execute(*self.subir(self.loja, nivel=1, tecto=15_000_000, motivo="recalibracao"))
        self.assertNotIn(self.loja, self.a_descer(lote), "no 1 nao precisa de visita")

    def a_descer(self, lote) -> list[str]:
        lote.execute(ConsultaDoTypeScript("SQL_TENANTS_A_DESCER", CONFIANCA / "lote.ts").sql)
        return [l[0] for l in lote.fetchall()]

    def test_ao_2_so_se_chega_do_1_e_ninguem_la_nasce(self) -> None:
        do_zero = self.nova_loja(nivel=0)
        self.confirmada(do_zero)
        nova = self.nova_loja()
        self.confirmada(nova)
        self.c.execute("DELETE FROM platform.trust_level WHERE tenant_id = %s", (nova,))
        lote = self.no_lote()
        for loja in (do_zero, nova):
            with self.subTest(loja=loja), self.assertRaises(Exception) as visto:
                lote.execute(*self.subir(loja))
            self.assertIn(VIOLACAO_DE_CHECK, str(visto.exception))

    def test_o_recalculo_e_o_painel_leem_so_a_visita_da_loja(self) -> None:
        vizinha = self.nova_loja()
        self.confirmada(vizinha)
        q = ConsultaDoTypeScript("SQL_VISITADA", CONFIANCA / "sql.ts")
        lote = self.no_lote()
        for loja, esperado in ((self.loja, False), (vizinha, True)):
            lote.execute(q.sql, q.args(loja))
            self.assertEqual(lote.fetchone()[0], esperado)
        painel = ConsultaDoTypeScript("SQL_NIVEL_DO_TENANT", RAIZ / "services" / "com" / "src" / "canal" / "vista.ts")
        app = ligacao.ligar("app")
        self.addCleanup(app.close)
        cursor = app.cursor()
        por_confirmar = self.nova_loja()
        self.registar(loja=por_confirmar)
        for loja, esperado in ((self.loja, "falta"), (por_confirmar, "registada"), (vizinha, "confirmada")):
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
            cursor.execute(painel.sql, painel.args(loja))
            self.assertEqual(dict(zip([d[0] for d in cursor.description], cursor.fetchone()))["visita"], esperado)
        cursor.execute("SELECT count(*) FROM platform.store_visit WHERE tenant_id = %s", (por_confirmar,))
        self.assertEqual(cursor.fetchone()[0], 0)
        cursor.execute("SELECT count(DISTINCT tenant_id) FROM platform.store_visit")
        self.assertEqual(cursor.fetchone()[0], 1, "so a da loja do contexto")

    # ---------------------------------------------------------------- papeis e descida

    def test_ninguem_escreve_nem_apaga_fora_das_funcoes(self) -> None:
        self.c.execute(
            "SELECT p.proname, array_agg(r.rolname::text ORDER BY r.rolname) FROM pg_proc p JOIN pg_roles r ON "
            "r.rolname IN ('kamba_app', 'kamba_batch', 'kamba_identity', 'kamba_breakglass', 'kamba_resolver', 'kamba_audit') "
            "AND has_function_privilege(r.oid, p.oid, 'EXECUTE') WHERE p.proname = ANY(%s) GROUP BY 1", (list(FUNCOES),))
        self.assertEqual({nome: list(papeis) for nome, papeis in self.c.fetchall()}, {f: ["kamba_breakglass"] for f in FUNCOES})
        self.confirmada()
        proibidos = ("SELECT morada FROM platform.store_visit", "INSERT INTO platform.store_visit DEFAULT VALUES",
                     "UPDATE platform.store_visit SET estado = 'confirmada'", "DELETE FROM platform.store_visit")
        for papel in ("app", "batch", "breakglass"):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            conexao.autocommit = True
            for sql in proibidos:
                with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                    conexao.cursor().execute(sql)
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.visitas_ler()")
        cursor.execute("SELECT current_setting('app.leitura_visitas', true), current_setting('app.tenant_id', true)")
        self.assertEqual(tuple(cursor.fetchone()), ("off", ""))

    def test_a_descida_recusa_com_uma_loja_no_2_e_sem_ela_repoe_a_proibicao(self) -> None:
        visita = self.confirmada()
        lote = self.no_lote()
        lote.execute(*self.subir(self.loja))
        self.addCleanup(alembic_ok, "upgrade", "head")
        r = alembic("downgrade", ANTES)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 loja(s) no nivel 2", r.stdout + r.stderr)
        self.assertEqual(self.visita(), (visita, "confirmada"))
        lote.execute(*self.subir(self.loja, nivel=1, tecto=15_000_000, motivo="recalibracao"))
        alembic_ok("downgrade", ANTES)
        self.c.execute("SELECT to_regclass('platform.store_visit'), (SELECT count(*) FROM pg_proc WHERE proname = ANY(%s)), "
                       "(SELECT prosrc LIKE '%%store_visit%%' FROM pg_proc WHERE proname = 'trust_level_guardar'), "
                       "(SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity = 'store_visit')", (list(FUNCOES), self.loja))
        self.assertEqual(tuple(self.c.fetchone()), (None, 0, False, 2))
        with self.assertRaisesRegex(Exception, "trust_level_piloto_ck"):
            lote.execute(*self.subir(self.loja))
