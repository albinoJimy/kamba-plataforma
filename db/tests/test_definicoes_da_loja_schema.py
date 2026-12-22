"""A revisao das definicoes da loja contra a base (KAM-425).

O que so uma base prova, e por isso este ficheiro existe:

1. **A forma**: o `valor` e um booleano, um inteiro ou um codigo, e **nenhum
   texto livre** cabe; a chave tem o formato `grupo.nome`.
2. **So de acrescentar**: a aplicacao insere e nao muda nem apaga, nao escolhe
   o instante e nao salta versoes. O valor em vigor e o da versao mais alta.
3. **A concorrencia**: duas ligacoes com a mesma versao na mao, e so uma entra,
   tambem com mais de uma instrucao por transaccao.
4. **A RLS**: um tenant nao le nem escreve as definicoes de outro.
5. **A auditoria**: cada escrita da aplicacao deixa uma linha `settings.update`,
   que se confere com a da tabela, e as duas caem juntas.
6. **O `downgrade`**: recusa com uma linha `settings.update` escrita, e sem ela
   desce e volta.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import unittest
from pathlib import Path

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_NOT_NULL,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

RAIZ = Path(__file__).resolve().parents[2]
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_definicoes_da_loja.py"))
TABELA = "platform.tenant_settings"

INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, chave, versao, valor, actor_type, actor_id) "
    "VALUES (%s, %s, %s, %s::jsonb, %s, %s)"
)
#: A escrita que os servicos usam: a versao que o chamador leu e a condicao. Zero
#: linhas e um conflito, e nao um erro.
MUDAR = (
    f"INSERT INTO {TABELA} (tenant_id, chave, versao, valor, actor_type, actor_id) "
    "SELECT %s::uuid, %s, %s::integer + 1, %s::jsonb, 'owner', %s "
    f"WHERE %s::integer = (SELECT coalesce(max(versao), 0) FROM {TABELA} WHERE tenant_id = %s::uuid AND chave = %s) "
    "ON CONFLICT DO NOTHING"
)
EM_VIGOR = f"SELECT valor, versao FROM {TABELA} WHERE tenant_id = %s AND chave = %s ORDER BY versao DESC LIMIT 1"


def mudar(cursor, tenant: str, chave: str, lida: int, valor: object, actor: str = "dono-1") -> int:
    cursor.execute(MUDAR, (tenant, chave, lida, None if valor is None else json.dumps(valor),
                           actor, lida, tenant, chave))
    return cursor.rowcount


class TestDefinicoesDaLoja(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()

    def _tenant(self) -> str:
        return factories.tenant(self.admin)

    def _como(self, papel: str, tenant: str | None) -> None:
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.admin, tenant)

    def _de_volta(self) -> None:
        self.admin.execute("RESET ROLE")
        self.admin.execute("RELEASE SAVEPOINT papel")

    # ------------------------------------------------------------ a forma

    def test_o_valor_aceita_as_tres_formas_e_a_omissao(self) -> None:
        tenant = self._tenant()
        # Os dois ultimos sao o **limite conhecido** da base: um inteiro com nove
        # digitos e um codigo que e um nome passam. Fecha-os o catalogo.
        aceites = ("true", "false", "0", "4320", "9007199254740991", '"tudo_ou_nada"', '"a"', None,
                   "923000000", '"maria"')
        for versao, valor in enumerate(aceites, start=1):
            with self.subTest(valor=valor):
                self.admin.execute(INSERIR, (tenant, "ensaio.forma", versao, valor, "owner", "dono-1"))

    def test_o_valor_recusa_o_que_nao_e_uma_escolha(self) -> None:
        """Nem frases, nem espacos, maiusculas ou pontuacao, nem estruturas."""
        tenant = self._tenant()
        recusados = (
            '"Rua da Missao, 12"', '"923000000"', '"+244923000000"', '"a@b.ao"', '"Maria"', '""',
            '"' + "a" * 65 + '"', '"a\\nb"', '"a\\n"', "-1", "1.5", "1.0", "9007199254740992",
            "null", "[]", "[1]", "{}", '{"a": 1}',
        )
        for valor in recusados:
            with self.subTest(valor=valor):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR,
                                   (tenant, "ensaio.forma", 1, valor, "owner", "dono-1"))

    def test_a_chave_a_versao_e_o_autor_tem_forma(self) -> None:
        tenant = self._tenant()
        casos = (
            ("sem grupo", (tenant, "prazo", 1, "1", "owner", "d")),
            ("maiuscula", (tenant, "Reserva.prazo", 1, "1", "owner", "d")),
            ("tres partes", (tenant, "a.b.c", 1, "1", "owner", "d")),
            ("mudanca de linha no fim", (tenant, "a.b\n", 1, "1", "owner", "d")),
            ("versao zero", (tenant, "a.b", 0, "1", "owner", "d")),
            ("autor desconhecido", (tenant, "a.b", 1, "1", "cliente", "d")),
            ("autor vazio", (tenant, "a.b", 1, "1", "owner", "")),
            ("autor com espacos", (tenant, "a.b", 1, "1", "owner", "Maria da Silva")),
            ("autor comprido", (tenant, "a.b", 1, "1", "owner", "d" * 121)),
            ("autor e-mail", (tenant, "a.b", 1, "1", "owner", "dono@loja.ao")),
            ("autor telefone", (tenant, "a.b", 1, "1", "owner", "923000000")),
            ("autor telefone internacional", (tenant, "a.b", 1, "1", "owner", "+244923000000")),
        )
        for nome, parametros in casos:
            with self.subTest(caso=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, parametros)
        self.assertErroSql(VIOLACAO_DE_NOT_NULL, self.admin, INSERIR, (tenant, "a.b", 1, "1", "owner", None))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, INSERIR,
                           ("00000000-0000-4000-8000-000000000425", "a.b", 1, "1", "owner", "d"))

    # ------------------------------------------------------------ so de acrescentar

    def test_o_valor_em_vigor_e_o_da_versao_mais_alta_e_o_historico_fica(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 0, 7), 1)
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 1, 3, "dono-2"), 1)
        self.admin.execute(EM_VIGOR, (tenant, "ensaio.dias"))
        self.assertEqual(tuple(self.admin.fetchone()), (3, 2))
        # Voltar a omissao e uma mudanca como as outras, com autor.
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 2, None), 1)
        self.admin.execute(EM_VIGOR, (tenant, "ensaio.dias"))
        self.assertEqual(tuple(self.admin.fetchone()), (None, 3))
        self.admin.execute(
            f"SELECT versao, valor, actor_id FROM {TABELA} WHERE chave = 'ensaio.dias' ORDER BY versao")
        self.assertEqual([tuple(x) for x in self.admin.fetchall()],
                         [(1, 7, "dono-1"), (2, 3, "dono-2"), (3, None, "dono-1")])
        self._de_volta()

    def test_a_aplicacao_nao_muda_nao_apaga_e_nao_escolhe_o_instante(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        mudar(self.admin, tenant, "ensaio.dias", 0, 7)
        for sql in (
            f"UPDATE {TABELA} SET valor = '9'",
            f"DELETE FROM {TABELA}",
            f"INSERT INTO {TABELA} (tenant_id, chave, versao, actor_type, actor_id, criado_at) "
            f"VALUES ('{tenant}', 'a.b', 1, 'owner', 'd', '2020-01-01')",
        ):
            with self.subTest(sql=sql[:30]):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self._de_volta()

    def test_a_versao_velha_nao_escreve_e_a_repetida_e_recusada(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 0, 7), 1)
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 0, 9), 0, "leu antes da mudanca")
        self.assertEqual(mudar(self.admin, tenant, "ensaio.dias", 5, 9), 0, "versao que nao existe")
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR,
                           (tenant, "ensaio.dias", 1, "9", "owner", "d"))
        self.admin.execute("SELECT count(*) FROM platform.tenant_settings")
        self.assertEqual(self.admin.fetchone()[0], 1)
        self._de_volta()

    def test_a_versao_nao_salta(self) -> None:
        """Um numero alto trancava a definicao: a aplicacao nao o muda nem apaga."""
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        for versao in (2, 5, 2147483647):
            with self.subTest(versao=versao):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR,
                                   (tenant, "ensaio.dias", versao, "7", "owner", "d"))
        self.admin.execute(INSERIR, (tenant, "ensaio.dias", 1, "7", "owner", "d"))
        # A versao 1 de outra chave nao serve de anterior a esta.
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR,
                           (tenant, "ensaio.modo", 2, "7", "owner", "d"))
        self.admin.execute(INSERIR, (tenant, "ensaio.dias", 2, "8", "owner", "d"))
        self._de_volta()

    # ------------------------------------------------------------ a RLS

    def test_um_tenant_nao_le_nem_escreve_as_definicoes_de_outro(self) -> None:
        a, b = self._tenant(), self._tenant()
        self._como("kamba_app", a)
        mudar(self.admin, a, "ensaio.dias", 0, 7)
        contar = f"SELECT count(*) FROM {TABELA} WHERE tenant_id = %s"
        self.admin.execute(contar, (a,))
        self.assertEqual(self.admin.fetchone()[0], 1)
        for contexto in (b, None):
            factories.contexto(self.admin, contexto)
            self.admin.execute(contar, (a,))
            self.assertEqual(self.admin.fetchone()[0], 0, f"contexto {contexto}")
        factories.contexto(self.admin, a)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, INSERIR, (b, "ensaio.dias", 1, "7", "owner", "d"))
        self._de_volta()

    def test_o_lote_apaga_as_do_tenant_encerrado_e_nao_le_os_valores(self) -> None:
        a, b = self._tenant(), self._tenant()
        for tenant in (a, b):
            self.admin.execute(INSERIR, (tenant, "ensaio.dias", 1, "7", "owner", "d"))
            self.admin.execute(INSERIR, (tenant, "ensaio.dias", 2, None, "owner", "d"))
        self._como("kamba_batch", None)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"SELECT valor FROM {TABELA}")
        self.admin.execute(f"DELETE FROM {TABELA} WHERE tenant_id = %s", (a,))
        self.assertEqual(self.admin.rowcount, 2, "com o historico")
        self._de_volta()
        self.admin.execute(f"SELECT count(*) FROM {TABELA} WHERE tenant_id = %s", (b,))
        self.assertEqual(self.admin.fetchone()[0], 2)

    def test_o_servico_de_pagamentos_le_o_valor_da_loja_e_nao_o_autor(self) -> None:
        a, b = self._tenant(), self._tenant()
        for tenant in (a, b):
            self.admin.execute(INSERIR, (tenant, "ensaio.dias", 1, "7", "owner", "d"))
        self._como("kamba_pay_encomendas", a)
        self.admin.execute(f"SELECT tenant_id::text, valor FROM {TABELA}")
        self.assertEqual([tuple(x) for x in self.admin.fetchall()], [(a, 7)])
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"SELECT actor_id FROM {TABELA}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, INSERIR, (a, "ensaio.dias", 2, "8", "owner", "d"))
        self._de_volta()

    # ------------------------------------------------------------ a auditoria

    def _auditadas(self, tenant: str) -> list[tuple]:
        self.admin.execute(
            "SELECT actor_type, actor_id, entity, entity_id, payload_hash FROM platform.audit_log "
            "WHERE tenant_id = %s AND action = 'settings.update' ORDER BY id", (tenant,))
        return [(*x[:4], bytes(x[4])) for x in self.admin.fetchall()]

    @staticmethod
    def _resumo(chave: str, versao: int, valor: str) -> bytes:
        return hashlib.sha256("\x1f".join((chave, str(versao), valor)).encode()).digest()

    def test_cada_escrita_da_aplicacao_deixa_uma_linha_que_se_confere(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        mudar(self.admin, tenant, "ensaio.modo", 0, "so_total")
        mudar(self.admin, tenant, "ensaio.modo", 1, None, "dono-2")
        # A que perde a corrida nao escreve, e por isso nao se audita.
        mudar(self.admin, tenant, "ensaio.modo", 0, "outro")
        self._de_volta()
        self.assertEqual(self._auditadas(tenant), [
            ("owner", "dono-1", "tenant_settings", "ensaio.modo:1", self._resumo("ensaio.modo", 1, '"so_total"')),
            ("owner", "dono-2", "tenant_settings", "ensaio.modo:2", self._resumo("ensaio.modo", 2, "")),
        ])

    def test_a_chave_mais_comprida_cabe_no_registo(self) -> None:
        tenant = self._tenant()
        chave = "a" * 40 + "." + "b" * 60
        self._como("kamba_app", tenant)
        self.admin.execute(INSERIR, (tenant, chave, 1, "true", "staff", "d" * 120))
        self._de_volta()
        self.assertEqual(self._auditadas(tenant)[0][3], f"{chave}:1")

    def test_a_escrita_desfeita_nao_deixa_registo(self) -> None:
        tenant = self._tenant()
        self.admin.execute("SAVEPOINT s")
        self._como("kamba_app", tenant)
        mudar(self.admin, tenant, "ensaio.dias", 0, 7)
        self._de_volta()
        self.assertEqual(len(self._auditadas(tenant)), 1)
        self.admin.execute("ROLLBACK TO SAVEPOINT s")
        self.assertEqual(self._auditadas(tenant), [])

    def test_a_escrita_do_superutilizador_nao_se_audita(self) -> None:
        tenant = self._tenant()
        self.admin.execute(INSERIR, (tenant, "ensaio.dias", 1, "7", "owner", "d"))
        self.assertEqual(self._auditadas(tenant), [])

    def test_os_dois_triggers_disparam_sempre(self) -> None:
        self.assertEqual(
            self.consultar("SELECT tgname::text, tgenabled::text FROM pg_trigger "
                           "WHERE tgrelid = %s::regclass AND NOT tgisinternal ORDER BY tgname", (TABELA,)),
            [("tenant_settings_auditado", "A"), ("tenant_settings_em_ordem", "A")])


def _anterior() -> str:
    achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
    assert achado is not None
    return achado.group(1)


class _ComLinhasGravadas(unittest.TestCase):
    """Para o que precisa de `COMMIT`: limpa a cadeia do tenant de ensaio no fim."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _ligar(self, papel: str):
        conexao = ligacao.ligar(papel)
        self.addCleanup(conexao.close)
        return conexao

    def _tenant_gravado(self) -> str:
        conexao = self._ligar("admin")
        tenant = factories.tenant(conexao.cursor())
        conexao.commit()
        self.addCleanup(self._limpar, tenant)
        return tenant

    def _limpar(self, tenant: str) -> None:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute("SELECT to_regclass(%s) IS NOT NULL", (TABELA,))
            if c.fetchone()[0]:
                c.execute(f"DELETE FROM {TABELA} WHERE tenant_id = %s", (tenant,))
            c.execute("ALTER TABLE platform.audit_log DISABLE TRIGGER USER")
            c.execute("DELETE FROM platform.audit_log WHERE tenant_id = %s", (tenant,))
            # `ENABLE ALWAYS`, e nao `ENABLE`: os dois da `0006` nasceram assim.
            for gatilho in self._gatilhos:
                c.execute(f"ALTER TABLE platform.audit_log ENABLE ALWAYS TRIGGER {gatilho}")
            c.execute("DELETE FROM platform.audit_heads WHERE tenant_id = %s", (tenant,))
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (tenant,))
            conexao.commit()
        finally:
            conexao.close()

    def setUp(self) -> None:
        c = self._ligar("admin").cursor()
        c.execute("SELECT tgname::text, tgenabled::text FROM pg_trigger "
                  "WHERE tgrelid = 'platform.audit_log'::regclass AND NOT tgisinternal")
        gatilhos = c.fetchall()
        self.assertTrue(gatilhos)
        self.assertEqual({g[1] for g in gatilhos}, {"A"})
        self._gatilhos = [g[0] for g in gatilhos]


class TestConcorrencia(_ComLinhasGravadas):
    def test_duas_ligacoes_com_a_mesma_versao_so_uma_escreve(self) -> None:
        tenant = self._tenant_gravado()
        primeira, segunda = self._ligar("app"), self._ligar("app")
        c1, c2 = primeira.cursor(), segunda.cursor()
        for c in (c1, c2):
            factories.contexto(c, tenant)
        self.assertEqual(mudar(c1, tenant, "ensaio.dias", 0, 7, "dono-1"), 1)
        resultado: list[int] = []
        # A segunda le antes do `COMMIT` da primeira e espera pela chave dela.
        corrida = threading.Thread(target=lambda: resultado.append(mudar(c2, tenant, "ensaio.dias", 0, 9, "dono-2")))
        corrida.start()
        corrida.join(0.5)
        self.assertTrue(corrida.is_alive(), "a segunda devia esperar pela primeira")
        primeira.commit()
        corrida.join(10)
        self.assertEqual(resultado, [0], "conflito, e nao erro nem segunda linha")
        segunda.commit()
        c = self._ligar("admin").cursor()
        c.execute(EM_VIGOR, (tenant, "ensaio.dias"))
        self.assertEqual(tuple(c.fetchone()), (7, 1))
        c.execute("SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s", (tenant,))
        self.assertEqual(c.fetchone()[0], 1)


    def test_duas_instrucoes_na_mesma_transaccao_nao_se_bloqueiam_com_outra(self) -> None:
        """A primeira grava `a` e depois `b`; a segunda grava so `b`, no meio. Era `40P01`."""
        tenant = self._tenant_gravado()
        primeira, segunda = self._ligar("app"), self._ligar("app")
        c1, c2 = primeira.cursor(), segunda.cursor()
        for c in (c1, c2):
            factories.contexto(c, tenant)
        self.assertEqual(mudar(c1, tenant, "ensaio.a", 0, 1), 1)
        resultado: list[object] = []

        def escrever() -> None:
            try:
                resultado.append(mudar(c2, tenant, "ensaio.b", 0, 9, "dono-2"))
            except Exception as erro:  # noqa: BLE001 — um erro aqui e o defeito que se procura
                resultado.append(erro)

        corrida = threading.Thread(target=escrever)
        corrida.start()
        corrida.join(0.5)
        self.assertTrue(corrida.is_alive(), "a segunda devia esperar pela primeira")
        self.assertEqual(mudar(c1, tenant, "ensaio.b", 0, 1), 1)
        primeira.commit()
        corrida.join(10)
        self.assertEqual(resultado, [0])
        segunda.commit()


class TestDowngradeDasDefinicoesDaLoja(_ComLinhasGravadas):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta."""

    def _estado(self) -> tuple[bool, bool, bool]:
        """(ha tabela, ha funcao, o dominio tem a accao)."""
        c = self._ligar("admin").cursor()
        c.execute(
            "SELECT to_regclass(%s) IS NOT NULL, to_regproc('platform.tenant_settings_auditar') IS NOT NULL, "
            "(SELECT pg_get_constraintdef(oid) LIKE '%%''settings.update''%%' FROM pg_constraint "
            " WHERE conname = 'audit_log_action'), "
            "(SELECT relforcerowsecurity FROM pg_class WHERE oid = 'platform.audit_log'::regclass)",
            (TABELA,))
        *estado, forcada = c.fetchone()
        self.assertTrue(forcada, "o `FORCE` do `audit_log` volta sempre")
        return tuple(estado)

    def test_com_registo_recusa_e_sem_ele_desce_e_volta(self) -> None:
        tenant = self._tenant_gravado()
        app = self._ligar("app")
        c = app.cursor()
        factories.contexto(c, tenant)
        mudar(c, tenant, "ensaio.dias", 0, 7)
        app.commit()
        resultado = alembic("downgrade", _anterior())
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        if not em_head():
            alembic_ok("upgrade", "head")
        self.assertEqual(self._estado(), (True, True, True), "a revisao ficou, com a linha")
        self._limpar(tenant)
        alembic_ok("downgrade", _anterior())
        try:
            self.assertEqual(self._estado(), (False, False, False))
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._estado(), (True, True, True))


if __name__ == "__main__":
    unittest.main()
