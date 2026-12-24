"""A revisao dos pontos de levantamento contra a base (KAM-397).

O que so uma base prova:

1. **A forma**: o endereco cabe numa mensagem ao cliente e nao leva telefone,
   preco nem ligacao; o horario sao sete dias, com as horas por ordem.
2. **Dez activos por loja**, tambem com dois pedidos ao mesmo tempo, e um nome
   por loja entre os activos.
3. **Uma versao de cada vez**, e cada escrita da aplicacao no `audit_log`.
4. **Os dias marcados** (KAM-474): datas que existem, por ordem e sem dias em
   comum, e no resumo da auditoria.
5. **O ponto na encomenda**: e da loja da encomenda, so no levantamento, e a
   aplicacao nao o muda depois.
6. **O `downgrade`** recusa com encomendas com ponto, e sem elas desce e volta.
"""

from __future__ import annotations

import threading
import unittest
import uuid

from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic,
    alembic_ok,
    sqlstate,
)
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

TABELA = "platform.pickup_points"
SEMANA = "{08:00-18:00,08:00-18:00,08:00-18:00,08:00-18:00,08:00-18:00,08:00-13:00,\"\"}"
ENDERECO = "Rua Rainha Ginga, 12, em frente ao banco"

INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, nome, endereco, contacto_publico, horario, preparacao_min, activo, actor_type, actor_id) "
    "VALUES (%s, %s, %s, %s, %s::text[], %s, %s, 'owner', 'dono-1') RETURNING id::text"
)
ENCOMENDAR = (
    "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot, "
    " entrega_modo, levantamento_ponto_id, levantamento_ponto_nome) "
    "VALUES (%s, %s, %s, 500000, '[]'::jsonb, %s, %s, %s) RETURNING id::text"
)


def valores(tenant: str, nome: str = "Loja da Maianga", endereco: str = ENDERECO, contacto: str | None = None,
            horario: str = SEMANA, preparacao: int = 60, activo: bool = True) -> tuple:
    return (tenant, nome, endereco, contacto, horario, preparacao, activo)


def ponto(cursor, tenant: str, **campos) -> str:
    cursor.execute(INSERIR, valores(tenant, **campos))
    return cursor.fetchone()[0]


def semana(*dias: str) -> str:
    """Os dias dados, e os que faltam fechados."""
    return "{" + ",".join(f'"{d}"' for d in (*dias, *[""] * (7 - len(dias)))) + "}"


class TestPontosDeLevantamento(ComBase):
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

    def _recusa(self, codigo: str = VIOLACAO_DE_CHECK, **campos) -> None:
        self.assertErroSql(codigo, self.admin, INSERIR, valores(**campos))

    # ------------------------------------------------------------ a forma

    def test_enderecos_reais_cabem(self) -> None:
        tenant = self._tenant()
        for endereco in (ENDERECO, "Av. 21 de Janeiro, n.º 1234, 2º andar", "Km 14, Estrada de Catete",
                         "Bairro N'gola Kiluanje, Rua 5/6", "Largo 1º de Maio (junto ao Kero)", "a" * 120):
            with self.subTest(endereco=endereco):
                ponto(self.admin, tenant, endereco=endereco, activo=False)

    def test_recusa_o_que_nao_e_um_endereco(self) -> None:
        tenant = self._tenant()
        for endereco in ("", "Rua", " Rua Direita", "Rua Direita ", "Rua  Direita", "a" * 121,
                         "Rua Direita, ligue 999 000 397", "Rua Direita 9-2-3-4-5-6-7-8-9", "loja.ao, Rua Direita",
                         "https://loja.ao/x", "Rua Direita\nTotal", "Rua Direita, 5000 Kz", "Rua Direita, 50kwanzas",
                         "geral@loja.ao", "Rua Direita 🛵", "Rua <b>Direita"):
            with self.subTest(endereco=endereco):
                self._recusa(tenant=tenant, endereco=endereco)
        for nome in ("", "a" * 25, "999 000 397", "Loja, centro", "Loja "):
            with self.subTest(nome=nome):
                self._recusa(tenant=tenant, nome=nome)

    def test_o_contacto_e_um_numero_de_angola_ou_nada(self) -> None:
        tenant = self._tenant()
        ponto(self.admin, tenant, contacto="+244" + "999000397", activo=False)
        ponto(self.admin, tenant, contacto="+244" + "222345678", activo=False)
        for contacto in ("", "999000397", "+244 999000397", "+351912345678", "+244823456789", "loja@loja.ao"):
            with self.subTest(contacto=contacto):
                self._recusa(tenant=tenant, contacto=contacto)

    def test_o_horario_sao_sete_dias_com_as_horas_por_ordem(self) -> None:
        tenant = self._tenant()
        for horario in (semana("08:00-12:30,14:00-18:00"), semana("00:00-24:00"), semana("", "", "", "", "", "", "09:00-09:01")):
            with self.subTest(aceite=horario):
                ponto(self.admin, tenant, horario=horario, activo=False)
        for horario in (
            "{}", semana(), "{08:00-18:00}", semana("8:00-18:00"), semana("08:00-25:00"), semana("08:00-18:60"),
            semana("24:00-24:00"), semana("08:00"), semana("08:00-10:00,11:00-12:00,13:00-14:00"),
            semana("08:00-18:00;09:00-10:00"), "{NULL,08:00-18:00,08:00-18:00,08:00-18:00,08:00-18:00,08:00-18:00,08:00-18:00}",
            # As horas trocadas, iguais ou sobrepostas: o `CHECK` nao as ve, o trigger ve.
            semana("18:00-08:00"), semana("08:00-08:00"), semana("08:00-13:00,12:00-18:00"),
            semana("08:00-12:00,12:00-18:00"),
        ):
            with self.subTest(recusado=horario):
                self._recusa(tenant=tenant, horario=horario)

    def test_a_preparacao_tem_limites(self) -> None:
        tenant = self._tenant()
        ponto(self.admin, tenant, preparacao=0, activo=False)
        ponto(self.admin, tenant, preparacao=2880, activo=False)
        for minutos in (-1, 2881):
            with self.subTest(minutos=minutos):
                self._recusa(tenant=tenant, preparacao=minutos)

    # ------------------------------------------------------------ os dias marcados

    def _marcar(self, ident: str, *dias: str | None) -> tuple:
        return (f"UPDATE {TABELA} SET dias_marcados = %s::text[] WHERE id = %s", (list(dias), ident))

    def test_os_dias_marcados_tem_forma_ordem_e_limite(self) -> None:
        ident = ponto(self.admin, self._tenant())
        quarenta = [f"2027-{1 + n // 20:02d}-{1 + n % 20:02d}" for n in range(41)]
        for dias in (
            [], ["2026-12-25/2026-12-25="], ["2028-02-29/2028-02-29=00:00-24:00"], ["2026-12-01/2027-01-29="],
            ["2026-12-24/2026-12-24=08:00-12:00,14:00-16:00", "2026-12-25/2026-12-26="],
            [f"{d}/{d}=" for d in quarenta[:40]],
        ):
            with self.subTest(aceite=dias):
                self.admin.execute(*self._marcar(ident, *dias))
        for dias in (
            ["2026-12-25"], ["2026-12-25/2026-12-25"], ["25-12-2026/25-12-2026="], ["2026-12-25/2026-12-25=8:00-12:00"],
            ["2026-12-25/2026-12-25=;"], [None], ["2027-02-29/2027-03-01="], ["2026-13-01/2026-13-01="],
            ["2026-12-25/2026-12-24="], ["2026-12-01/2027-01-30="], ["2026-12-25/2026-12-25=12:00-08:00"],
            ["2026-12-25/2026-12-26=", "2026-12-26/2026-12-27="], ["2026-12-26/2026-12-26=", "2026-12-25/2026-12-25="],
            [f"{d}/{d}=" for d in quarenta],
        ):
            with self.subTest(recusado=dias):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, *self._marcar(ident, *dias))

    def test_a_aplicacao_marca_so_na_sua_loja_e_a_auditoria_ve_a_diferenca(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        alheio = ponto(self.admin, outra)
        self.admin.execute(*self._marcar(alheio, "2026-12-25/2026-12-25="))
        self._como("kamba_app", tenant)
        ident = ponto(self.admin, tenant)
        for dias in (["2026-12-25/2026-12-25="], ["2026-12-25/2026-12-25=08:00-12:00"]):
            self.admin.execute(*self._marcar(ident, *dias))
        self.admin.execute(f"UPDATE {TABELA} SET dias_marcados = '{{}}' WHERE id = %s RETURNING id", (alheio,))
        self.assertEqual(self.admin.fetchall(), ())
        self.admin.execute(f"SELECT id::text, dias_marcados FROM {TABELA}")
        self.assertEqual([tuple(x) for x in self.admin.fetchall()], [(ident, dias)])
        self._de_volta()
        self.admin.execute(
            "SELECT l.payload_hash, encode(sha256(convert_to(concat_ws(chr(31), p.id::text, p.versao::text, p.nome, "
            "p.endereco, '', array_to_string(p.horario, ';'), p.preparacao_min::text, p.activo::text, "
            "array_to_string(p.dias_marcados, ';')), 'UTF8')), 'hex') "
            f"FROM platform.audit_log l JOIN {TABELA} p ON l.entity_id = p.id::text || ':' || p.versao::text "
            "WHERE p.id = %s", (ident,))
        [(guardado, esperado)] = [tuple(x) for x in self.admin.fetchall()]
        self.assertEqual(bytes(guardado).hex() if not isinstance(guardado, str) else guardado, esperado)

    # ------------------------------------------------------------ os activos

    def test_o_decimo_primeiro_activo_e_recusado_e_o_desligado_nao_conta(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        ids = [ponto(self.admin, tenant, nome=f"Loja {n}") for n in range(10)]
        self._recusa(tenant=tenant, nome="Loja 11")
        ponto(self.admin, outra, nome="Loja 11")
        desligado = ponto(self.admin, tenant, nome="Loja 11", activo=False)
        ligar = f"UPDATE {TABELA} SET activo = %s WHERE id = %s"
        self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ligar, (True, desligado))
        self.admin.execute(ligar, (False, ids[0]))
        self.admin.execute(ligar, (True, desligado))
        self.admin.execute(f"UPDATE {TABELA} SET preparacao_min = 5 WHERE id = %s", (ids[1],))

    def test_um_nome_por_loja_entre_os_activos(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        ponto(self.admin, tenant)
        self._recusa(VIOLACAO_DE_UNICIDADE, tenant=tenant, nome="LOJA DA MAIANGA")
        ponto(self.admin, tenant, activo=False)
        ponto(self.admin, outra)

    # ------------------------------------------------------------ a aplicacao

    def test_a_versao_e_da_base_e_cada_escrita_audita_se(self) -> None:
        tenant = self._tenant()
        self._como("kamba_app", tenant)
        ident = ponto(self.admin, tenant)
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {TABELA} SET versao = 7")
        self.admin.execute(
            f"UPDATE {TABELA} SET preparacao_min = 1, actor_id = 'dono-2' WHERE id = %s", (ident,))
        self._de_volta()
        self.admin.execute(
            "SELECT actor_id, action, entity, entity_id, payload_hash FROM platform.audit_log "
            "WHERE tenant_id = %s ORDER BY id", (tenant,))
        linhas = [tuple(x) for x in self.admin.fetchall()]
        self.assertEqual([x[:4] for x in linhas],
                         [("dono-1", "settings.update", "pickup_points", f"{ident}:1"),
                          ("dono-2", "settings.update", "pickup_points", f"{ident}:2")])
        self.assertNotEqual(linhas[0][4], linhas[1][4])

    def test_a_aplicacao_nao_apaga_nem_muda_a_loja(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        alheio = ponto(self.admin, outra)
        self._como("kamba_app", tenant)
        ponto(self.admin, tenant)
        for sql in (f"DELETE FROM {TABELA}", f"UPDATE {TABELA} SET tenant_id = tenant_id"):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, sql)
        self._recusa(PRIVILEGIO_INSUFICIENTE, tenant=outra)
        self.admin.execute(f"SELECT count(*) FROM {TABELA} WHERE id = %s", (alheio,))
        self.assertEqual(self.admin.fetchone()[0], 0)
        self._de_volta()

    # ------------------------------------------------------------ a encomenda

    def _encomenda(self, tenant: str, modo: str, ident: str | None, nome: str | None) -> tuple:
        return (tenant, factories.contacto(self.admin, tenant), uuid.uuid4().hex, modo, ident, nome)

    def test_a_encomenda_leva_o_ponto_da_loja_e_a_aplicacao_nao_o_muda(self) -> None:
        tenant, outra = self._tenant(), self._tenant()
        proprio, alheio = ponto(self.admin, tenant), ponto(self.admin, outra)
        self.admin.execute(ENCOMENDAR, self._encomenda(tenant, "levantamento", proprio, "Loja da Maianga"))
        self.admin.execute(ENCOMENDAR, self._encomenda(tenant, "levantamento", None, None))
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, ENCOMENDAR,
                           self._encomenda(tenant, "levantamento", alheio, "Loja da Maianga"))
        for caso, argumentos in {
            "nome sem ponto": ("levantamento", None, "Loja da Maianga"),
            "ponto sem nome": ("levantamento", proprio, None),
            "ponto numa entrega": ("entrega", proprio, "Loja da Maianga"),
        }.items():
            with self.subTest(caso=caso):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, ENCOMENDAR, self._encomenda(tenant, *argumentos))
        self._como("kamba_app", tenant)
        for coluna in ("levantamento_ponto_id = NULL", "levantamento_ponto_nome = 'Outra'"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE platform.orders_mirror SET {coluna}")
        self._de_volta()

    def test_os_tres_triggers_disparam_sempre(self) -> None:
        self.assertEqual(
            self.consultar("SELECT tgname::text, tgenabled::text FROM pg_trigger "
                           "WHERE tgrelid = %s::regclass AND NOT tgisinternal ORDER BY tgname", (TABELA,)),
            [("pickup_points_auditado", "A"), ("pickup_points_dias_guardados", "A"), ("pickup_points_guardado", "A")])


class _ComPontosGravados(_ComLinhasGravadas):
    TABELAS = ("orders_mirror", "contacts", "pickup_points")


class TestConcorrenciaDosPontos(_ComPontosGravados):
    def test_dois_pedidos_ao_mesmo_tempo_nao_passam_dos_dez(self) -> None:
        primeira, segunda = self._ligar(), self._ligar()
        c1, c2 = primeira.cursor(), segunda.cursor()
        for n in range(9):
            ponto(c1, self.tenant, nome=f"Loja {n}")
        primeira.commit()
        ponto(c1, self.tenant, nome="Loja 9")
        resultado: list[str | None] = []

        def escrever() -> None:
            try:
                ponto(c2, self.tenant, nome="Loja 10")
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


class TestDowngradeDosPontos(_ComPontosGravados):
    def test_os_dias_marcados_descem_sem_levar_o_ponto(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        ident = ponto(c, self.tenant)
        c.execute(f"UPDATE {TABELA} SET dias_marcados = ARRAY['2026-12-25/2026-12-25='] WHERE id = %s", (ident,))
        conexao.commit()
        alembic_ok("downgrade", "0115")
        try:
            c.execute(f"UPDATE {TABELA} SET preparacao_min = 5 WHERE id = %s RETURNING versao", (ident,))
            self.assertEqual(c.fetchone()[0], 3)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")
        c.execute(f"SELECT dias_marcados FROM {TABELA} WHERE id = %s", (ident,))
        self.assertEqual(c.fetchone()[0], [])
        conexao.commit()

    def test_com_encomendas_recusa_e_sem_elas_desce_e_volta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        ident = ponto(c, self.tenant)
        contacto = factories.contacto(c, self.tenant)
        c.execute(ENCOMENDAR, (self.tenant, contacto, uuid.uuid4().hex, "levantamento", ident, "Loja da Maianga"))
        conexao.commit()
        resultado = alembic("downgrade", "0109")
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn("downgrade da 0110 recusado", resultado.stderr)
        # As revisoes acima desta desceram antes de ela recusar: a tabela continua ca.
        alembic_ok("upgrade", "head")
        c.execute("SELECT to_regclass(%s) IS NOT NULL", (TABELA,))
        self.assertTrue(c.fetchone()[0])
        conexao.commit()
        c.execute("DELETE FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        conexao.commit()
        alembic_ok("downgrade", "0109")
        try:
            c.execute("SELECT to_regclass(%s) IS NULL, NOT EXISTS (SELECT 1 FROM information_schema.columns "
                      "WHERE table_name = 'orders_mirror' AND column_name LIKE 'levantamento_%%')", (TABELA,))
            self.assertEqual(tuple(c.fetchone()), (True, True))
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
