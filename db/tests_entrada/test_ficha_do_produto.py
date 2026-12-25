"""A ficha do produto, pelo COM contra a base real (KAM-388).

O que so aqui se mede: as escritas pela `kamba_app` com a RLS, os `CHECK` da base iguais aos do COM, e duas
gravacoes ao mesmo tempo. As regras do texto estao em `services/com/tests/ficha.test.ts`.
"""

from __future__ import annotations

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
        return super().lancar_com({"COM_FICHA_DO_PRODUTO": "1", **segredos})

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

    def com_a_ficha_a_mudar(self, gravacao):
        """O que `gravacao` responde, se o dono muda a ficha depois de ela a ler e antes de ela a escrever."""
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        cursor = tranca.cursor()
        cursor.execute(
            "UPDATE platform.offer_terms SET garantia = '1 ano', ficha_origem = 'dono' WHERE tenant_id = %s AND sku = %s",
            (self.tenant, SKU))
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            resposta = fios.submit(gravacao)

            def presa() -> bool:
                self.cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' "
                                    "AND wait_event_type = 'Lock' AND query LIKE '%%ficha_origem%%'")
                return self.cursor.fetchone()[0] == 1

            self.assertTrue(esperar_por(presa, 10, 0.02))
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
