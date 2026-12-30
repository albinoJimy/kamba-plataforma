"""O dono tira a fotografia de um produto, pelo COM contra a base real (KAM-606)."""

from __future__ import annotations

import unittest
import uuid

from tests import factories
from tests_entrada.encomendas import SKU, EncomendasDoCom


class TestTirarAFotografia(EncomendasDoCom):
    def nova_loja(self) -> None:
        super().nova_loja()
        # Sem classificador neste processo, o nome aprova-o antes uma pessoa: sem isso nao se publica.
        codigo, _ = self.chamar("screen", {"sujeito_tipo": "produto", "sujeito_ref": SKU, "textos": ["Arroz 5 kg"],
                                           "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000})
        self.assertEqual(codigo, 200)
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', regras, "
            " versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision WHERE tenant_id = %s", (self.tenant,))

    def chave(self) -> str:
        return f"t/{self.tenant}/produto/2026/12/{uuid.uuid4()}"

    def tirar(self, actor: str = "dono", **opcoes) -> tuple[int, str | None]:
        codigo, resposta = self.chamar("remove-product-photo", {"sku": SKU}, actor=actor, **opcoes)
        return codigo, resposta.get("erro")

    def publicar(self, foto: str) -> int:
        """O que o botao do WhatsApp faz, da primeira vez e das outras."""
        corpo = {"sku": SKU, "confirmacao": {"actor_id": str(uuid.uuid4()), "em": "2026-12-30T09:00:00Z"}, "foto_ref": foto}
        return self.chamar("publish-product", corpo, actor="agente", ident="grafo-dono")[0]

    def estado(self) -> tuple:
        self.cursor.execute(
            "SELECT v.media_ref, o.fotos_retiradas, o.foto_por_apagar_at FROM platform.offer_terms o "
            "JOIN platform.v_oferta_viva v USING (tenant_id, sku) WHERE o.tenant_id = %s AND o.sku = %s", (self.tenant, SKU))
        return tuple(self.cursor.fetchone())

    def no_painel(self) -> bool:
        codigo, resposta = self.chamar("get-offer", {"sku": SKU}, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"].get("comFotografia", False)

    def auditadas(self) -> int:
        self.cursor.execute("SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity_id = %s "
                            "AND action = 'settings.update' AND actor_type = 'owner'", (self.tenant, SKU))
        return self.cursor.fetchone()[0]

    def test_o_dono_ve_que_ha_uma_tira_a_e_repetir_nao_da_erro(self) -> None:
        self.assertEqual((self.no_painel(), self.tirar()), (False, (200, None)))
        self.assertEqual((self.auditadas(), self.estado()[2]), (0, None))
        foto = self.chave()
        self.assertEqual(self.publicar(foto), 200)
        self.assertEqual((self.no_painel(), self.estado()[0]), (True, foto))
        self.assertEqual(self.tirar(), (200, None))
        na_vista, retiradas, por_apagar = self.estado()
        self.assertEqual((self.no_painel(), na_vista, retiradas), (False, None, [foto]))
        self.assertIsNotNone(por_apagar)
        self.assertEqual(self.tirar(), (200, None))
        self.assertEqual((self.auditadas(), self.estado()), (1, (None, [foto], por_apagar)))

    def test_o_botao_antigo_nao_a_poe_de_volta_e_uma_nova_mostra_se(self) -> None:
        primeira, segunda = self.chave(), self.chave()
        self.publicar(primeira)
        self.tirar()
        # O ficheiro ja se apagou; o botao antigo grava-o outra vez, e volta a haver o que apagar.
        self.cursor.execute("UPDATE platform.offer_terms SET foto_por_apagar_at = NULL WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.publicar(primeira), 200)
        na_vista, _, por_apagar = self.estado()
        self.assertEqual((na_vista, por_apagar is None), (None, False))
        self.publicar(segunda)
        self.assertEqual(self.estado()[0], segunda)
        self.publicar(primeira)
        self.assertEqual(self.estado()[0], segunda)
        self.tirar()
        self.assertEqual(self.estado()[:2], (None, [primeira, segunda]))

    def test_so_o_dono_e_so_na_loja_dele(self) -> None:
        foto = self.chave()
        self.publicar(foto)
        self.assertEqual(self.tirar("agente"), (400, "VALIDATION_ERROR"))
        minha, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertEqual(self.tirar(), (404, "NOT_FOUND"))
        self.tenant = minha
        self.assertEqual(self.estado()[:2], (foto, []))
        self.cursor.execute("UPDATE platform.offer_terms SET deleted_at = now() WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.tirar(), (404, "NOT_FOUND"))


if __name__ == "__main__":
    unittest.main()
