"""A revisao das moradas de entrega contra a base (KAM-395).

O que so uma base prova: uma morada por usar por contacto, a que da encomenda nunca vai
vazia, quem le as cifras, o pedido de localizacao sozinho, e a descida. O percurso com os
processos esta em `db/tests_entrada/test_morada_de_entrega.py`.
"""

from __future__ import annotations

import re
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
)

TABELA = "platform.delivery_addresses"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_moradas_de_entrega.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)

ZONA = (
    "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, bairros, preco_minor, activa, "
    " actor_type, actor_id) "
    "VALUES (%s, 'Viana', 'Luanda', 'Viana', '{Zango}', 150000, true, 'owner', 'dono-1') RETURNING id::text"
)
INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, contact_id, zona_id, referencia_enc, dek_id, order_id, expira_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, now() + interval '1 day') RETURNING address_id::text"
)
ENCOMENDA = (
    "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
    "VALUES (%s, %s, %s, 0, '[]'::jsonb) RETURNING id::text"
)


def semear(cursor) -> tuple[str, str, str, str]:
    """`(loja, contacto, chave, zona)`."""
    tenant = factories.tenant(cursor)
    contacto = factories.contacto(cursor, tenant)
    dek = factories.dek(cursor, tenant, contacto)
    cursor.execute(ZONA, (tenant,))
    return tenant, contacto, dek, cursor.fetchone()[0]


class TestMoradasDeEntrega(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.c = self.ligar("admin").cursor()
        self.tenant, self.contacto, self.dek, self.zona = semear(self.c)

    def morada(self, cifra: bytes | None = b"\x01", encomenda: str | None = None) -> tuple:
        return (self.tenant, self.contacto, self.zona, cifra, None if cifra is None else self.dek, encomenda)

    def encomenda(self) -> str:
        self.c.execute(ENCOMENDA, (self.tenant, self.contacto, uuid.uuid4().hex))
        return self.c.fetchone()[0]

    def test_uma_por_usar_por_contacto_e_uma_por_encomenda(self) -> None:
        self.c.execute(INSERIR, self.morada())
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.c, INSERIR, self.morada())
        encomenda = self.encomenda()
        self.c.execute(INSERIR, self.morada(encomenda=encomenda))
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.c, INSERIR, self.morada(encomenda=encomenda))

    def test_a_de_uma_encomenda_tem_referencia_ou_pin(self) -> None:
        self.assertErroSql(VIOLACAO_DE_CHECK, self.c, INSERIR, self.morada(None, self.encomenda()))
        self.c.execute(INSERIR, self.morada(None))

    def test_uma_cifra_diz_sempre_a_chave(self) -> None:
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.c, INSERIR, (self.tenant, self.contacto, self.zona, b"\x01", None, None))
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.c, INSERIR, (self.tenant, self.contacto, self.zona, None, self.dek, None))

    def test_o_contacto_a_zona_e_a_encomenda_sao_da_mesma_loja(self) -> None:
        outra, contacto, dek, zona = semear(self.c)
        self.c.execute(ENCOMENDA, (outra, contacto, uuid.uuid4().hex))
        encomenda = self.c.fetchone()[0]
        for nome, linha in {
            "contacto": (self.tenant, contacto, self.zona, b"\x01", self.dek, None),
            "zona": (self.tenant, self.contacto, zona, b"\x01", self.dek, None),
            "chave": (self.tenant, self.contacto, self.zona, b"\x01", dek, None),
            "encomenda": (self.tenant, self.contacto, self.zona, b"\x01", self.dek, encomenda),
        }.items():
            with self.subTest(de_outra_loja=nome):
                self.assertErroSql(VIOLACAO_DE_FK, self.c, INSERIR, linha)

    def test_a_aplicacao_ve_o_que_ja_ha_e_nunca_a_cifra(self) -> None:
        self.c.execute(INSERIR, self.morada())
        self.c.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.c, self.tenant)
        self.c.execute(f"SELECT tem_bairro, tem_referencia, tem_pin FROM {TABELA}")
        self.assertEqual(self.c.fetchall(), ([False, True, False],))
        for coluna in ("bairro_enc", "referencia_enc", "pin_enc"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.c, f"SELECT {coluna} FROM {TABELA}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.c, f"DELETE FROM {TABELA}")
        factories.contexto(self.c, str(uuid.uuid4()))
        self.c.execute(f"SELECT count(*) FROM {TABELA}")
        self.assertEqual(self.c.fetchone()[0], 0)

    def test_o_pedido_de_localizacao_vai_sozinho_e_curto(self) -> None:
        canal = factories.canal(self.c, self.tenant)
        self.c.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) "
            "RETURNING id::text", (self.tenant, self.contacto, canal))
        conversa = self.c.fetchone()[0]
        inserir = (
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, "
            " pede_localizacao, lista, lista_titulo) VALUES (%s, %s, %s, %s, 'whatsapp', %s, %s::jsonb, true, %s::jsonb, %s)"
        )

        def linha(texto: str = "Onde fica?", botoes: str = "[]", lista: str | None = None) -> tuple:
            return (self.tenant, uuid.uuid4().hex, self.contacto, conversa, texto, botoes, lista, lista and "Ver")

        self.c.execute(inserir, linha())
        for nome, errada in {
            "botoes": linha(botoes='[{"id": "a", "titulo": "A"}]'),
            "lista": linha(lista='[{"id": "a", "titulo": "A"}]'),
            "comprido": linha(texto="a" * 1025),
        }.items():
            with self.subTest(nome):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.c, inserir, errada)


class TestDowngrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    def setUp(self) -> None:
        self.conexao = ligacao.ligar("admin")
        self.addCleanup(self.conexao.close)
        self.c = self.conexao.cursor()

    def test_desce_e_volta(self) -> None:
        alembic_ok("downgrade", ANTES)
        try:
            self.c.execute("SELECT to_regclass(%s) IS NULL", (TABELA,))
            self.assertTrue(self.c.fetchone()[0])
            self.conexao.commit()
        finally:
            alembic_ok("upgrade", "head")

    def test_nao_desce_com_uma_entrega_por_fazer(self) -> None:
        tenant, contacto, dek, zona = semear(self.c)
        self.c.execute(ENCOMENDA, (tenant, contacto, uuid.uuid4().hex))
        self.c.execute(INSERIR, (tenant, contacto, zona, b"\x01", dek, self.c.fetchone()[0]))
        self.conexao.commit()
        try:
            r = alembic("downgrade", ANTES)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("encomendas por entregar com morada", r.stdout + r.stderr)
        finally:
            if not em_head():
                alembic_ok("upgrade", "head")
            for tabela in ("delivery_addresses", "orders_mirror", "delivery_zones", "contact_deks", "contacts"):
                self.c.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
            self.c.execute("DELETE FROM platform.tenants WHERE id = %s", (tenant,))
            self.conexao.commit()


if __name__ == "__main__":
    unittest.main()
