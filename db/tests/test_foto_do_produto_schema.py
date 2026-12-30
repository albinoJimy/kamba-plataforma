"""A revisao da fotografia do produto contra a base (KAM-362).

O que so uma base prova: que chave a oferta e a resposta aceitam, quem a escreve, que a vista a mostra sem a passar as
variantes, e o `downgrade` com fotografias guardadas.
"""

from __future__ import annotations

import unittest
import uuid

from tests import base, factories
from tests.base import VIOLACAO_DE_CHECK, ComBase, alembic_ok
from tests.test_ficha_do_produto_schema import OFERTA, _anterior
from tests.test_zonas_de_entrega_schema import _ComLinhasGravadas

[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_foto_do_produto.py"))
GRAVAR = "UPDATE platform.offer_terms SET foto_ref = %s RETURNING tenant_id::text"
RESPONDER = (
    "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, media_ref) "
    "SELECT tenant_id, gen_random_uuid()::text, contact_id, id, 'whatsapp', 'Camisa Azul', %s FROM platform.conversations "
    "WHERE id = %s RETURNING reply_id"
)


def _conversa(cursor, tenant: str) -> str:
    contacto, canal = factories.contacto(cursor, tenant), factories.canal(cursor, tenant)
    cursor.execute(
        "INSERT INTO platform.conversations (tenant_id, channel_id, contact_id) VALUES (%s, %s, %s) RETURNING id",
        (tenant, canal, contacto),
    )
    return str(cursor.fetchone()[0])


def chave(tenant: str, classe: str = "produto") -> str:
    return f"t/{tenant}/{classe}/2026/12/{uuid.uuid4()}"


class TestAChave(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.a, self.b = factories.tenant(self.admin), factories.tenant(self.admin)
        for tenant in (self.a, self.b):
            self.admin.execute(OFERTA, (tenant,))

    def test_a_oferta_so_aceita_a_fotografia_da_loja_dela(self) -> None:
        gravar = "UPDATE platform.offer_terms SET foto_ref = %s WHERE tenant_id = %s RETURNING foto_ref"
        for boa in (chave(self.a), None):
            self.admin.execute(gravar, (boa, self.a))
            self.assertEqual(self.admin.fetchone()[0], boa)
        for ma in (
            chave(self.b),
            chave(self.a, "catalogo"),
            chave(self.a, "arte"),
            "https://exemplo.invalid/" + chave(self.a),
            chave(self.a) + "?X-Amz-Signature=1",
            "",
        ):
            with self.subTest(ma=ma):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, gravar, (ma, self.a))

    def test_as_que_o_dono_tirou_sao_so_copias(self) -> None:
        """KAM-606. O lote apaga o que aqui estiver: a foto que o dono enviou nunca entra."""
        gravar = "UPDATE platform.offer_terms SET fotos_retiradas = %s::text[] WHERE tenant_id = %s RETURNING cardinality(fotos_retiradas)"
        for boas in ([], [chave(self.a)], [chave(self.a), chave(self.a)]):
            self.admin.execute(gravar, (boas, self.a))
            self.assertEqual(self.admin.fetchone()[0], len(boas))
        for mas in ([chave(self.a, "catalogo")], [chave(self.a), chave(self.a, "comprovativo")], [""], [None]):
            with self.subTest(mas=mas):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, gravar, (mas, self.a))

    def test_a_aplicacao_escreve_so_na_loja_dela(self) -> None:
        self.admin.execute("SET LOCAL ROLE kamba_app")
        factories.contexto(self.admin, self.a)
        self.admin.execute(GRAVAR, (chave(self.a),))
        self.assertEqual([tuple(l) for l in self.admin.fetchall()], [(self.a,)])

    def test_a_resposta_aceita_a_arte_e_a_do_produto_e_nunca_a_foto_do_dono(self) -> None:
        conversa = _conversa(self.admin, self.a)
        for classe in ("arte", "produto"):
            with self.subTest(classe=classe):
                self.admin.execute(RESPONDER, (chave(self.a, classe), conversa))
                self.assertIsNotNone(self.admin.fetchone())
        for ma in (chave(self.a, "catalogo"), chave(self.b)):
            with self.subTest(ma=ma):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, RESPONDER, (ma, conversa))


class TestAVista(ComBase):
    def test_mostra_a_do_produto_e_a_variante_nao_a_herda(self) -> None:
        admin = self.ligar("admin").cursor()
        tenant = factories.tenant(admin)
        admin.execute(OFERTA, (tenant,))
        foto = chave(tenant)
        admin.execute(GRAVAR, (foto,))
        admin.execute(
            "UPDATE platform.offer_terms SET eixos = '[{\"nome\": \"cor\", \"valores\": [\"azul\"]}]' WHERE tenant_id = %s",
            (tenant,),
        )
        admin.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, currency, stock_modo, "
            "estado, variante_de, variante_valores) VALUES (%s, 'camisa-azul', 'Camisa (azul)', 'fixo', 500000, 'AOA', "
            "'indicativo', 'rascunho', 'camisa', '{azul}')",
            (tenant,),
        )
        admin.execute("SELECT sku, media_ref FROM platform.v_oferta_viva WHERE tenant_id = %s ORDER BY sku", (tenant,))
        self.assertEqual([tuple(l) for l in admin.fetchall()], [("camisa", foto), ("camisa-azul", None)])


class TestDowngrade(_ComLinhasGravadas):
    TABELAS = ("agent_replies", "conversations", "contacts", "tenant_channels", "offer_terms")

    def test_desce_com_fotografias_guardadas_e_volta_sem_perder_a_resposta(self) -> None:
        conexao = self._ligar()
        c = conexao.cursor()
        c.execute(OFERTA, (self.tenant,))
        c.execute("UPDATE platform.offer_terms SET foto_ref = %s WHERE tenant_id = %s", (chave(self.tenant), self.tenant))
        conversa = _conversa(c, self.tenant)
        arte, respostas = chave(self.tenant, "arte"), []
        for media in (arte, chave(self.tenant)):
            c.execute(RESPONDER, (media, conversa))
            respostas.append(c.fetchone()[0])
        conexao.commit()
        alembic_ok("downgrade", _anterior(REVISAO))
        try:
            c.execute("SELECT texto, media_ref FROM platform.agent_replies WHERE reply_id = ANY(%s) ORDER BY media_ref NULLS LAST",
                      (respostas,))
            self.assertEqual([tuple(l) for l in c.fetchall()], [("Camisa Azul", arte), ("Camisa Azul", None)])
            c.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'platform' AND "
                      "((table_name = 'offer_terms' AND column_name = 'foto_ref') OR "
                      "(table_name = 'v_oferta_viva' AND column_name = 'media_ref'))")
            self.assertEqual(c.fetchone()[0], 0)
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
