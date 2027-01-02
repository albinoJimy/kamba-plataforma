"""A ficha do produto, pelo COM contra a base real (KAM-388).

O que so aqui se mede: as escritas pela `kamba_app` com a RLS, os `CHECK` da base iguais aos do COM, e duas
gravacoes ao mesmo tempo. As regras do texto estao em `services/com/tests/ficha.test.ts`.
"""

from __future__ import annotations

import base64
import concurrent.futures
import unittest

import ligacao
from tests import factories
from tests_entrada.encomendas import SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

DA_IMPORTACAO = {"caracteristicas": [{"nome": "Cor", "valor": "azul"}], "garantia": "6 meses"}
DO_DONO = {"descricao": "Arroz agulha, grão longo.", "caracteristicas": [{"nome": "Peso", "valor": "5 kg"}],
           "garantia": None}
APAGADA = {"descricao": None, "caracteristicas": [], "garantia": None}


class TestFichaDoProduto(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_FICHA_DO_PRODUTO": "1", "COM_STOCK_DO_DONO": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        # Sem classificador neste processo, o `screen` nao aprova nada sozinho: decide-o antes uma pessoa.
        self.aprovar(DA_IMPORTACAO)
        self.aprovar(DO_DONO)

    def aprovar(self, ficha: dict) -> None:
        linhas = "; ".join(f"{c['nome']}: {c['valor']}" for c in ficha["caracteristicas"])
        textos = ["Arroz 5 kg", ficha.get("descricao"), linhas, ficha["garantia"]]
        codigo, _ = self.chamar("screen", {
            "sujeito_tipo": "produto", "sujeito_ref": SKU, "textos": [t for t in textos if t],
            "finalidade": "classificacao_de_catalogo", "prazo_ms": 20_000})
        self.assertEqual(codigo, 200)
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', regras, "
            " versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision "
            " WHERE tenant_id = %s ORDER BY criado_at DESC, id DESC LIMIT 1", (self.tenant,))

    def ler(self, actor: str = "agente") -> dict:
        codigo, resposta = self.chamar("product-details", {"sku": SKU}, actor=actor)
        self.assertEqual(codigo, 200, resposta)
        return resposta["valor"]

    def textos(self) -> dict:
        lida = self.ler()
        return {c: lida[c] for c in APAGADA}

    def gravar(self, ficha: dict, versao: str | None = None) -> tuple[int, dict]:
        corpo = {"sku": SKU, **ficha, "versao": versao or self.ler("dono")["versao"]}
        return self.chamar("save-product-details", corpo, actor="dono")

    def importar(self, ficha: dict = DA_IMPORTACAO) -> tuple[int, str]:
        # O `actor` do ensaio e outro: so o grafo do dono importa.
        codigo, resposta = self.chamar("save-product-details", {
            "sku": SKU, **ficha}, actor="agente", ident="grafo-dono")
        return codigo, resposta.get("valor", {}).get("desfecho", resposta.get("erro"))

    def test_a_importacao_preenche_o_dono_corrige_e_ela_nao_volta_por_cima(self) -> None:
        self.assertEqual(self.importar(), (200, "gravada"))
        self.assertEqual(self.textos(), {"descricao": None, **DA_IMPORTACAO})
        codigo, resposta = self.gravar(DO_DONO)
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (200, "gravada"), resposta)
        self.assertEqual(self.importar(), (200, "do_dono"))
        self.assertEqual(self.textos(), DO_DONO)
        # Apagada pelo dono, continua a ser a dele.
        self.assertEqual(self.gravar(APAGADA)[0], 200)
        self.assertEqual(self.importar(), (200, "do_dono"))
        self.assertEqual(self.textos(), APAGADA)
        self.cursor.execute(
            "SELECT actor_type, count(*) FROM platform.audit_log WHERE tenant_id = %s AND entity_id = %s "
            "AND action = 'settings.update' GROUP BY 1 ORDER BY 1", (self.tenant, SKU))
        self.assertEqual(dict(self.cursor.fetchall()), {"agent": 1, "owner": 2})

    def test_um_texto_por_aprovar_nao_se_grava(self) -> None:
        por_ler = {**DO_DONO, "descricao": "Outro texto."}
        codigo, resposta = self.gravar(por_ler)  # sem categoria da loja, decidem as regras
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (200, "recusada"))
        # Com ela, so o classificador decide, e ninguem leu o texto: nada fica a recusa-lo depois.
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, 'categoria', 'moda', 'permitida', ARRAY['moda'], '1.0.0+m.2', 'regra', %s)",
            (self.tenant, b"x" * 32))
        antes = self.decisoes()
        codigo, resposta = self.gravar(por_ler)
        self.assertEqual((codigo, resposta.get("erro")), (503, "UPSTREAM_DOWN"), resposta)
        self.assertEqual(self.decisoes(), antes)
        self.assertEqual(self.textos(), APAGADA)

    def decisoes(self) -> int:
        self.cursor.execute("SELECT count(*) FROM platform.screening_decision WHERE tenant_id = %s", (self.tenant,))
        return self.cursor.fetchone()[0]

    def test_uma_versao_antiga_nao_escreve_e_uma_venda_nao_a_envelhece(self) -> None:
        lida = self.ler("dono")["versao"]
        self.oferta(preco_minor=1, atualizado_at="2099-01-01T00:00:00Z")
        self.assertEqual(self.gravar(DO_DONO, versao=lida)[0], 200)
        self.assertEqual(self.gravar(APAGADA, versao=lida)[0], 409)
        self.assertEqual(self.textos(), DO_DONO)

    def com_a_ficha_a_mudar(self, gravacao, mudanca: str = "garantia = '1 ano', ficha_origem = 'dono'",
                              decidir=lambda: None):
        """O que `gravacao` responde, se o dono muda a ficha depois de ela a ler e antes de ela a escrever."""
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        cursor = tranca.cursor()
        cursor.execute(
            f"UPDATE platform.offer_terms SET {mudanca} WHERE tenant_id = %s AND sku = %s",
            (self.tenant, SKU))
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            resposta = fios.submit(gravacao)

            def presa() -> bool:
                self.cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' "
                                    "AND wait_event_type = 'Lock' AND query LIKE '%%ficha_origem%%'")
                return self.cursor.fetchone()[0] == 1

            self.assertTrue(esperar_por(presa, 10, 0.02))
            decidir()
            tranca.commit()
            return resposta.result(timeout=20)

    def test_a_importacao_que_espera_pelo_dono_nao_escreve(self) -> None:
        """As duas leram a ficha vazia; a do dono confirma primeiro."""
        self.assertEqual(self.com_a_ficha_a_mudar(self.importar), (200, "do_dono"))
        self.assertEqual(self.textos(), {**APAGADA, "garantia": "1 ano"})

    def test_duas_gravacoes_do_dono_ao_mesmo_tempo_nao_se_perdem(self) -> None:
        """Dois separadores do painel leram a mesma versao: a segunda a chegar sabe que a ficha mudou."""
        lida = self.ler("dono")["versao"]
        self.assertEqual(self.com_a_ficha_a_mudar(lambda: self.gravar(DO_DONO, versao=lida))[0], 409)
        self.assertEqual(self.textos(), {**APAGADA, "garantia": "1 ano"})

    def decidir(self, decisao: str) -> None:
        """A decisao de uma pessoa sobre o que o `DO_DONO` leva, na versao em vigor. E a ultima e vale."""
        self.aprovar(DO_DONO)
        if decisao == "bloqueada":
            self.cursor.execute(
                "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
                " versao_politica, origem, conteudo_sha256) SELECT tenant_id, sujeito_tipo, sujeito_ref, 'bloqueada', "
                " regras, versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision "
                " WHERE tenant_id = %s ORDER BY criado_at DESC, id DESC LIMIT 1", (self.tenant,))

    def calada(self) -> bool:
        self.cursor.execute("SELECT ficha_recusada_at IS NOT NULL FROM platform.offer_terms WHERE tenant_id = %s "
                            "AND sku = %s", (self.tenant, SKU))
        return self.cursor.fetchone()[0]

    def por_corrigir_na_lista(self) -> bool:
        codigo, resposta = self.chamar("list-offers", {}, actor="dono")
        self.assertEqual(codigo, 200, resposta)
        [oferta] = [o for o in resposta["valor"]["itens"] if o["sku"] == SKU]
        return oferta.get("fichaPorCorrigir", False)

    def test_uma_ficha_calada_nao_chega_ao_cliente_e_corrigir_volta_a_mostra_la(self) -> None:
        """KAM-479, depois de a re-analise a marcar."""
        self.assertEqual(self.gravar(DO_DONO)[0], 200)
        self.assertFalse(self.por_corrigir_na_lista())
        self.cursor.execute("UPDATE platform.offer_terms SET ficha_recusada_at = now() WHERE tenant_id = %s "
                            "AND sku = %s", (self.tenant, SKU))
        self.assertEqual(self.textos(), APAGADA)
        dono = self.ler("dono")
        self.assertEqual((dono["descricao"], dono["porCorrigir"]), (DO_DONO["descricao"], True))
        self.assertTrue(self.por_corrigir_na_lista())
        corrigida = {**DO_DONO, "descricao": None}
        self.aprovar(corrigida)
        self.assertEqual(self.gravar(corrigida)[0], 200)
        self.assertEqual(self.textos(), corrigida)
        self.assertFalse(self.por_corrigir_na_lista())

    def test_gravar_outra_vez_o_texto_que_a_politica_recusa_cala_o(self) -> None:
        """KAM-479: a decisao desta versao ja esta gravada, e a re-analise saltava a ficha."""
        self.assertEqual(self.gravar(DO_DONO)[0], 200)
        self.decidir("bloqueada")
        codigo, resposta = self.gravar(DO_DONO)
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (200, "recusada"), resposta)
        self.assertTrue(self.calada())
        self.assertEqual(self.textos(), APAGADA)
        # E outro texto recusado nao cala o que esta aprovado.
        self.decidir("permitida")
        self.assertEqual(self.gravar(DO_DONO)[0], 200)
        self.assertEqual(self.gravar({**DO_DONO, "descricao": "Traz vinho tinto."})[1]["valor"]["desfecho"], "recusada")
        self.assertFalse(self.calada())

    def test_a_re_analise_que_recusa_o_texto_a_meio_de_gravar_vale(self) -> None:
        """KAM-479: o `screen` aprovou-o, e a recusa chegou antes de a gravacao trancar o produto."""
        lida = self.ler("dono")["versao"]
        codigo, resposta = self.com_a_ficha_a_mudar(
            lambda: self.gravar(DO_DONO, versao=lida), "estado = estado", lambda: self.decidir("bloqueada"))
        self.assertEqual((codigo, resposta["valor"]["desfecho"]), (200, "recusada"), resposta)
        self.assertEqual(self.textos(), APAGADA)

    def importar_folha(self, csv: str) -> dict:
        codigo, resposta = self.chamar("import-catalog", {
            "conteudo_base64": base64.b64encode(csv.encode()).decode(), "preco_maximo_minor": "10000000000",
            "publicar": False, "confirmar_variacao": False, "repetir": True}, actor="dono")
        self.assertEqual((codigo, resposta["valor"]["resultado"]), (200, "aceite"), resposta)

        def acabou() -> dict | None:
            valor = self.chamar("get-import", {}, actor="dono")[1]["valor"]
            return valor if valor["estado"] == "concluida" else None

        self.assertTrue(esperar_por(acabou, 60))
        return acabou()

    def test_o_tipo_do_ficheiro_entra_na_ficha_e_o_resto_dela_fica(self) -> None:
        """KAM-668: o texto inteiro passa pelo screening, e a escrita pela base verdadeira."""
        self.assertEqual(self.gravar(DO_DONO)[0], 200)
        com_tipo = {**DO_DONO, "caracteristicas": [{"nome": "Tipo de produto", "valor": "Arroz"}, *DO_DONO["caracteristicas"]]}
        # Ninguem aprovou este texto: a linha recusa-se, com o stock que trazia.
        self.cursor.execute("SELECT stock_quantidade FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s",
                            (self.tenant, SKU))
        antes = self.cursor.fetchone()
        fim = self.importar_folha(f"sku;stock;tipo\n{SKU};77;Arroz\n")
        self.assertEqual(fim["recusadas"], [{"numero": 2, "sku": SKU, "motivo": "tipo_recusado"}])
        self.cursor.execute("SELECT stock_quantidade FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s",
                            (self.tenant, SKU))
        self.assertEqual(self.cursor.fetchone(), antes)
        self.assertEqual(self.textos(), DO_DONO)
        self.aprovar(com_tipo)
        self.cursor.execute("DELETE FROM platform.events_outbox WHERE tenant_id = %s", (self.tenant,))
        fim = self.importar_folha(f"sku;tipo\n{SKU};Arroz\n")
        self.assertEqual((fim["actualizadas"], fim["recusadas"]), (1, []))
        self.assertEqual(self.textos(), com_tipo)
        self.cursor.execute("SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s "
                            "AND tipo = 'catalog.product_changed'", (self.tenant,))
        self.assertGreaterEqual(self.cursor.fetchone()[0], 1, "o indice nao soube do tipo")
        self.assertEqual(self.importar_folha(f"sku;tipo\n{SKU};Arroz\n")["iguais"], 1)
        # Com a categoria da loja decidida, so o classificador decide: sem ele, ninguem leu o texto, e nao se grava.
        self.cursor.execute(
            "INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, "
            " versao_politica, origem, conteudo_sha256) "
            "VALUES (%s, 'categoria', 'moda', 'permitida', ARRAY['moda'], '1.0.0+m.2', 'regra', %s)",
            (self.tenant, b"x" * 32))
        fim = self.importar_folha(f"sku;tipo\n{SKU};Cereal\n")
        self.assertEqual(fim["recusadas"], [{"numero": 2, "sku": SKU, "motivo": "tipo_por_verificar"}])
        self.assertEqual(self.textos(), com_tipo)

    def test_o_cliente_so_le_a_de_um_publicado_e_uma_loja_nao_le_a_de_outra(self) -> None:
        self.assertEqual(self.gravar(DO_DONO)[0], 200)
        dela, self.tenant = self.tenant, factories.tenant(self.cursor)
        self.assertEqual(self.chamar("product-details", {"sku": SKU}, actor="dono")[0], 404)
        self.tenant = dela
        self.oferta(estado="rascunho")
        self.assertEqual(self.chamar("product-details", {"sku": SKU})[0], 404)
        self.assertEqual({c: self.ler("dono")[c] for c in APAGADA}, DO_DONO)


if __name__ == "__main__":
    unittest.main()
