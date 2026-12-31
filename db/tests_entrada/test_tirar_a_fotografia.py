"""O dono tira, poe e troca a fotografia de um produto, pelo COM contra a base real (KAM-606 e KAM-614)."""

from __future__ import annotations

import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import ligacao
from kamba_agr.tls.fotografia_no_painel import aprovada_por_uma_pessoa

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

    # ---------------------------------------------------------------- KAM-614

    def por(self, foto: str, actor: str = "dono") -> tuple[int, object]:
        codigo, resposta = self.chamar("set-product-photo", {"sku": SKU, "foto_ref": foto}, actor=actor)
        return codigo, resposta["valor"]["posta"] if codigo == 200 else resposta.get("erro")

    def test_poe_num_que_nunca_teve_troca_e_volta_a_por(self) -> None:
        primeira, segunda, terceira = self.chave(), self.chave(), self.chave()
        self.assertEqual(self.por(primeira), (200, True))
        self.assertEqual((self.no_painel(), self.estado()), (True, (primeira, [], None)))
        self.assertEqual(self.por(primeira), (200, True), "repetir nao da erro")
        self.assertEqual((self.auditadas(), self.estado()), (1, (primeira, [], None)))
        self.assertEqual(self.por(segunda), (200, True))
        na_vista, retiradas, por_apagar = self.estado()
        self.assertEqual((na_vista, retiradas, por_apagar is None), (segunda, [primeira], False))
        self.tirar()
        self.assertEqual(self.por(terceira), (200, True))
        self.assertEqual(self.estado()[:2], (terceira, [primeira, segunda]))
        self.assertEqual(self.auditadas(), 4)

    def test_uma_que_ja_saiu_nao_volta_e_o_ficheiro_dela_apaga_se(self) -> None:
        primeira, segunda = self.chave(), self.chave()
        self.por(primeira)
        self.por(segunda)
        self.cursor.execute("UPDATE platform.offer_terms SET foto_por_apagar_at = NULL WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.por(primeira), (200, False))
        na_vista, retiradas, por_apagar = self.estado()
        self.assertEqual((na_vista, retiradas, por_apagar is None), (segunda, [primeira], False))

    def test_o_botao_antigo_do_whatsapp_nao_toma_o_lugar_da_que_o_dono_pos(self) -> None:
        do_painel, do_whatsapp = self.chave(), self.chave()
        self.por(do_painel)
        for _ in range(2):
            self.assertEqual(self.publicar(do_whatsapp), 200)
        na_vista, retiradas, por_apagar = self.estado()
        self.assertEqual((na_vista, retiradas, por_apagar is None), (do_painel, [do_whatsapp], False))

    def test_dois_envios_ao_mesmo_tempo_deixam_uma_e_apagam_a_outra(self) -> None:
        fotos = [self.chave() for _ in range(6)]
        with ThreadPoolExecutor(6) as em_paralelo:
            self.assertEqual(list(em_paralelo.map(self.por, fotos)), [(200, True)] * 6)
        na_vista, retiradas, _ = self.estado()
        self.assertEqual(sorted([na_vista, *retiradas]), sorted(fotos))

    def test_o_mesmo_envio_varias_vezes_ao_mesmo_tempo_nao_da_por_retirada_a_que_esta_a_vista(self) -> None:
        for _ in range(4):
            foto = self.chave()
            with ThreadPoolExecutor(6) as em_paralelo:
                self.assertEqual(list(em_paralelo.map(self.por, [foto] * 6)), [(200, True)] * 6)
            na_vista, retiradas, _ = self.estado()
            self.assertEqual((na_vista, foto in retiradas), (foto, False), "o lote apagava o ficheiro que o cliente ve")

    def test_por_e_so_do_dono_na_loja_dele_e_com_uma_copia_dela(self) -> None:
        foto = self.chave()
        self.assertEqual(self.por(foto, "agente"), (400, "VALIDATION_ERROR"))
        self.assertEqual(self.por(foto.replace("/produto/", "/catalogo/")), (400, "VALIDATION_ERROR"))
        minha, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertEqual(self.por(foto), (400, "VALIDATION_ERROR"), "a chave e de outra loja")
        self.assertEqual(self.por(self.chave()), (404, "NOT_FOUND"))
        self.tenant = minha
        self.assertEqual(self.estado(), (None, [], None))

    def test_so_a_mesma_duvida_de_um_nome_que_uma_pessoa_aprovou_deixa_passar_a_fotografia(self) -> None:
        aprovada = aprovada_por_uma_pessoa(lambda: ligacao.ligar("app"))
        self.cursor.execute("SELECT regras FROM platform.screening_decision WHERE tenant_id = %s AND origem <> 'humano' "
                            "AND sujeito_ref = %s", (self.tenant, SKU))
        regra = self.cursor.fetchone()[0][-1]
        self.assertTrue(aprovada(self.tenant, SKU, regra))
        self.assertFalse(aprovada(self.tenant, SKU, "outra_regra"))
        self.assertFalse(aprovada(self.tenant, "OUTRO", regra))
        self.assertFalse(aprovada(factories.tenant(self.cursor), SKU, regra))
        self.cursor.execute("UPDATE platform.offer_terms SET nome = 'Outro nome' WHERE tenant_id = %s", (self.tenant,))
        self.assertFalse(aprovada(self.tenant, SKU, regra), "aprovou-se outro nome")
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, "
            " origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', %s, versao_politica, 'regra', "
            " platform.conteudo_sha256_do_produto('', 'Outro nome') FROM platform.screening_decision "
            " WHERE tenant_id = %s AND origem = 'humano'", (["alcool"], self.tenant))
        self.cursor.execute("SELECT platform.oferta_publicavel(%s, %s, 'Outro nome')", (self.tenant, SKU))
        self.assertIsNone(self.cursor.fetchone()[0], "este nome vende-se")
        self.assertFalse(aprovada(self.tenant, SKU, "alcool"), "nenhuma pessoa o viu")

    def test_a_copia_de_um_produto_apagado_a_meio_fica_para_apagar(self) -> None:
        foto = self.chave()
        self.cursor.execute("UPDATE platform.offer_terms SET deleted_at = now() WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.por(foto), (404, "NOT_FOUND"))
        self.cursor.execute("SELECT foto_ref, fotos_retiradas, foto_por_apagar_at IS NOT NULL FROM platform.offer_terms "
                            "WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.cursor.fetchone()), (None, [foto], True))


if __name__ == "__main__":
    unittest.main()
