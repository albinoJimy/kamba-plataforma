"""A revisao das zonas de entrega contra a base (KAM-396).

O que so uma base prova:

1. **A forma**: o nome e os bairros cabem numa linha de lista, e um telefone ou
   uma ligacao nao passam por bairro.
2. **Dez activas por loja**, tambem com dois pedidos ao mesmo tempo, e um nome
   por loja entre as activas.
3. **Uma versao de cada vez**, e cada escrita da aplicacao no `audit_log`.
4. **A taxa na encomenda**: a zona e da loja da encomenda, cabe no total, anda
   com o nome, e a aplicacao nao a muda depois.
5. **O `downgrade`** recusa com encomendas com zona, e sem elas desce e volta.
"""

from __future__ import annotations

import threading
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
    sqlstate,
)

RAIZ = Path(__file__).resolve().parents[2]
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_zonas_de_entrega.py"))
TABELA = "platform.delivery_zones"

INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, nome, provincia, municipio, bairros, preco_minor, activa, actor_type, actor_id) "
    "VALUES (%s, %s, 'Luanda', %s, %s::text[], %s, %s, 'owner', 'dono-1') RETURNING id::text"
)
ENCOMENDAR = (
    "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
    " entrega_modo, entrega_zona_id, entrega_zona_nome, entrega_minor) "
    "VALUES (%s, %s, %s, %s, '[]'::jsonb, %s, %s, %s, %s) RETURNING id::text"
)


def zona(cursor, tenant: str, nome: str = "Kilamba", municipio: str = "Belas", bairros: str = "{}",
         preco: int = 150000, activa: bool = True) -> str:
    cursor.execute(INSERIR, (tenant, nome, municipio, bairros, preco, activa))
    return cursor.fetchone()[0]


class TestZonasDeEntrega(ComBase):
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

    def test_os_nomes_de_lugares_reais_cabem(self) -> None:
        tenant = self._tenant()
        for nome in ("Zango 8.000", "1º de Maio", "Sapú", "N'dalatando", "Ilha (Cabo)", "Bairro 28 de Agosto",
                     "a" * 24):
            with self.subTest(nome=nome):
                zona(self.admin, tenant, nome, bairros='{"Golf 2","Kilamba Kiaxi"}', activa=False)

    def test_recusa_o_que_nao_e_nome_de_lugar(self) -> None:
        tenant = self._tenant()
        recusados = ("", " Kilamba", "Kilamba ", "Kilamba  Sul", "a" * 25, "923 456 789", "999000000101",
                     "Viana 923-456", "site.ao/loja", "a@b.ao", "Zango, Viana", "Zango\nViana", "Viana 🛵", "<b>x")
        for nome in recusados:
            with self.subTest(nome=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR,
                                   (tenant, nome, "Viana", "{}", 1, True))
                # O municipio aceita 40 caracteres, e o nome 24.
                municipio = nome if len(nome) < 25 else "a" * 41
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR,
                                   (tenant, "Zona", municipio, "{}", 1, True))
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin,
                                   f"INSERT INTO {TABELA} (tenant_id, nome, provincia, municipio, bairros, preco_minor, "
                                   "actor_type, actor_id) VALUES (%s, 'Zona', 'Luanda', 'Viana', "
                                   "ARRAY['Golf 2', %s], 1, 'owner', 'd')", (tenant, nome))

    def test_os_bairros_e_o_preco_tem_limites(self) -> None:
        tenant = self._tenant()
        muitos = "{" + ",".join(f"Bairro {n}" for n in range(51)) + "}"
        for bairros, preco in ((muitos, 1), ("{Golf,NULL}", 1), ("{}", -1), ("{}", 9007199254740992)):
            with self.subTest(bairros=bairros[:12], preco=preco):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (tenant, "Zona", "Viana", bairros, preco, True))
        # Digitos espalhados por bairros diferentes nao sao um telefone.
        zona(self.admin, tenant, "Zango", bairros='{"Zango 1000","Zango 2000","Zango 3000"}', preco=0)

    # ------------------------------------------------------------ as activas

    def test_a_decima_primeira_activa_e_recusada_e_a_desligada_nao_conta(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        ids = [zona(self.admin, tenant, f"Zona {n}") for n in range(10)]
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (tenant, "Zona 11", "Viana", "{}", 1, True))
        zona(self.admin, outra, "Zona 11")
        desligada = zona(self.admin, tenant, "Zona 11", activa=False)
        ligar = f"UPDATE {TABELA} SET activa = %s WHERE id = %s"
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ligar, (True, desligada))
        self.admin.execute(ligar, (False, ids[0]))
        self.admin.execute(ligar, (True, desligada))
        # Mudar o preco de uma das dez nao conta como mais uma.
        self.admin.execute(f"UPDATE {TABELA} SET preco_minor = 5 WHERE id = %s", (ids[1],))

    def test_um_nome_por_loja_entre_as_activas(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        zona(self.admin, tenant, "Kilamba")
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR, (tenant, "KILAMBA", "Belas", "{}", 1, True))
        zona(self.admin, tenant, "kilamba", activa=False)
        zona(self.admin, outra, "Kilamba")

    # ------------------------------------------------------------ a aplicacao

    def test_a_versao_e_da_base_e_cada_escrita_audita_se(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        ident = zona(self.admin, tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {TABELA} SET versao = 7")
        self.admin.execute(
            f"UPDATE {TABELA} SET preco_minor = 1, actor_id = 'dono-2' WHERE id = %s", (ident,))
        self._de_volta()
        self.admin.execute(
            "SELECT actor_id, action, entity, entity_id, payload_hash FROM platform.audit_log "
            "WHERE tenant_id = %s ORDER BY id", (tenant,))
        linhas = [tuple(x) for x in self.admin.fetchall()]
        self.assertEqual([x[:4] for x in linhas],
                         [("dono-1", "settings.update", "delivery_zones", f"{ident}:1"),
                          ("dono-2", "settings.update", "delivery_zones", f"{ident}:2")])
        self.assertNotEqual(linhas[0][4], linhas[1][4])

    def test_a_aplicacao_nao_apaga_nem_muda_a_loja(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        alheia = zona(self.admin, outra)
        self._como("kamba_app", tenant)
        zona(self.admin, tenant)
        for sql in (f"DELETE FROM {TABELA}", f"UPDATE {TABELA} SET tenant_id = tenant_id",
                    f"UPDATE {TABELA} SET currency = 'AOA'"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, INSERIR, (outra, "Zona", "Viana", "{}", 1, True))
        self.admin.execute(f"SELECT count(*) FROM {TABELA} WHERE id = %s", (alheia,))
        self.assertEqual(self.admin.fetchone()[0], 0)
        self._de_volta()

    # ------------------------------------------------------------ a encomenda

    def _encomenda(self, tenant: str, modo: str, ident: str | None, nome: str | None, taxa: int,
                   total: int = 500000) -> tuple:
        contacto = factories.contacto(self.admin, tenant)
        return (tenant, contacto, uuid.uuid4().hex, total, modo, ident, nome, taxa)

    def test_a_encomenda_leva_a_zona_da_loja_e_a_taxa_no_total(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        propria, alheia = zona(self.admin, tenant), zona(self.admin, outra)
        self.admin.execute(ENCOMENDAR, self._encomenda(tenant, "entrega", propria, "Kilamba", 150000))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, ENCOMENDAR,
                           self._encomenda(tenant, "entrega", alheia, "Kilamba", 150000))
        for nome, argumentos in {
            "taxa maior do que o total": ("entrega", propria, "Kilamba", 500001),
            "taxa negativa": ("entrega", propria, "Kilamba", -1),
            "taxa sem zona": ("entrega", None, None, 150000),
            "nome sem zona": ("entrega", None, "Kilamba", 0),
            "zona sem nome": ("entrega", propria, None, 150000),
            "zona no levantamento": ("levantamento", propria, "Kilamba", 150000),
        }.items():
            with self.subTest(caso=nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENCOMENDAR, self._encomenda(tenant, *argumentos))

    def test_a_aplicacao_nao_muda_a_taxa_de_uma_encomenda(self) -> None:
        tenant = self._tenant()
        ident = zona(self.admin, tenant)
        self.admin.execute(ENCOMENDAR, self._encomenda(tenant, "entrega", ident, "Kilamba", 150000))
        self._como("kamba_app", tenant)
        for coluna in ("entrega_minor = 0", "entrega_zona_id = NULL", "entrega_zona_nome = 'Viana'"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin,
                                   f"UPDATE platform.orders_mirror SET {coluna}")
        self._de_volta()

    def test_os_dois_triggers_disparam_sempre(self) -> None:
        self.assertEqual(
            self.consultar("SELECT tgname::text, tgenabled::text FROM pg_trigger "
                           "WHERE tgrelid = %s::regclass AND NOT tgisinternal ORDER BY tgname", (TABELA,)),
            [("delivery_zones_auditada", "A"), ("delivery_zones_guardada", "A")])


class _ComLinhasGravadas(unittest.TestCase):
    """Para o que precisa de `COMMIT`. Escreve so o administrador, que nao se audita."""

    TABELAS = ("orders_mirror", "contacts", "delivery_zones")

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

    def _ligar(self):
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        return conexao

    def setUp(self) -> None:
        conexao = self._ligar()
        self.tenant = factories.tenant(conexao.cursor())
        conexao.commit()
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            for tabela in self.TABELAS:
                c.execute("SELECT to_regclass(%s) IS NOT NULL", (f"platform.{tabela}",))
                if c.fetchone()[0]:
                    c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))
            c.execute("DELETE FROM platform.tenants WHERE id = %s", (self.tenant,))
            conexao.commit()
        finally:
            conexao.close()


class TestConcorrencia(_ComLinhasGravadas):
    def test_dois_pedidos_ao_mesmo_tempo_nao_passam_das_dez(self) -> None:
        primeira, segunda = self._ligar(), self._ligar()
        c1, c2 = primeira.cursor(), segunda.cursor()
        for n in range(9):
            zona(c1, self.tenant, f"Zona {n}")
        primeira.commit()
        zona(c1, self.tenant, "Zona 9")
        resultado: list[str | None] = []

        def escrever() -> None:
            try:
                zona(c2, self.tenant, "Zona 10")
                resultado.append(None)
            except Exception as erro:  # noqa: BLE001 — o codigo confere-se abaixo
                resultado.append(sqlstate(erro))

        corrida = threading.Thread(target=escrever)
        corrida.start()
        corrida.join(0.5)
        self.assertTrue(corrida.is_alive(), "a segunda devia esperar pela primeira")
        primeira.commit()
        corrida.join(10)
        self.assertEqual(resultado, [VIOLACAO_DE_CHECK])


class TestDowngradeDasZonas(_ComLinhasGravadas):
    def test_com_encomendas_recusa_e_sem_elas_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        ident = zona(c, self.tenant)
        contacto = factories.contacto(c, self.tenant)
        c.execute(ENCOMENDAR, (self.tenant, contacto, uuid.uuid4().hex, 500000, "entrega", ident, "Kilamba", 150000))
        conexao.commit()
        resultado = alembic("downgrade", "0108")
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        # As revisoes acima desta desceram antes de ela recusar: a tabela continua ca.
        alembic_ok("upgrade", "head")
        c.execute("SELECT to_regclass(%s) IS NOT NULL", (TABELA,))
        self.assertTrue(c.fetchone()[0])
        conexao.commit()
        c.execute("DELETE FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        alembic_ok("downgrade", "0108")
        try:
            c.execute("SELECT to_regclass(%s) IS NULL, NOT EXISTS (SELECT 1 FROM information_schema.columns "
                      "WHERE table_name = 'orders_mirror' AND column_name LIKE 'entrega_%%' "
                      "AND column_name IN ('entrega_minor', 'entrega_zona_id', 'entrega_zona_nome'))", (TABELA,))
            self.assertEqual(tuple(c.fetchone()), (True, True))
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
