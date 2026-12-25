"""O que se conta de uma pesquisa, sem base de dados (KAM-412).

O filtro pelo catalogo da loja esta na consulta, e mede-se em
`db/tests_produtos/test_procura_do_dia.py`. Aqui: que palavras la chegam, e que pesquisas contam.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from kamba_core.idx import metricas
from kamba_core.idx import normalizacao as norm
from kamba_core.idx.pesquisa import Procura

from kamba_agr.tls import idx, procura_do_dia
from kamba_agr.tls.vendedor import ArgumentosDeSearchCatalog

TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60"
CONTACTO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a"


def _pedido(paginacao=None, timeout_ms: int = 2_000):
    return SimpleNamespace(
        ctx=SimpleNamespace(tenant_id=TENANT, contact_id=CONTACTO),
        args=ArgumentosDeSearchCatalog(query="arroz", filtros={}),
        timeout_ms=timeout_ms, ligacao=object(), paginacao=paginacao)


class TestPalavras(unittest.TestCase):
    def test_um_numero_um_correio_e_uma_letra_solta_nunca_chegam_a_consulta(self) -> None:
        self.assertEqual(
            procura_do_dia.palavras("arroz 5kg t-shirt arroz 923456789 13 -- a ana@x.ao " + "x" * 25),
            ["5kg", "arroz", "t-shirt"])

    def test_de_um_texto_comprido_ficam_as_primeiras(self) -> None:
        letras = "zyxwvutsrqponmlkjihgfedcba"
        self.assertEqual(procura_do_dia.palavras(" ".join(3 * c for c in letras)), sorted(3 * c for c in letras[:20]))


class TestContar(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(metricas.METRICAS.repor)
        self.avisos: list[str] = []

    def executar(self, pedido, *, ligada: bool = True, texto: str = "arroz"):
        linhas = tuple(({"sku": s, "product_ref": s, "nome": s, "preco_tipo": "fixo"}, bruto / 61)
                       for s, bruto in (("a", 0.5), ("b", 0.05)))
        procura = Procura(norm.normalizar(texto, TENANT, "texto", lexico=norm.Lexico(TENANT), vocabulario=None), linhas)
        with (mock.patch.object(idx.pesquisa, "procurar", return_value=procura),
              mock.patch.object(idx, "contar") as contar):
            idx.executar(pedido, contar_procura=self.avisos.append if ligada else None)
        return contar

    def test_conta_a_pergunta_e_so_o_que_se_mostrou(self) -> None:
        """O «b» fica abaixo do limiar do `retrieve`: o cliente nao o ve."""
        [chamada] = self.executar(_pedido()).call_args_list
        self.assertEqual((chamada.args[1], list(chamada.args[2])), ("arroz", ["a"]))

    def test_quando_o_cliente_so_ve_a_pergunta_da_moeda_nao_ha_produto_encontrado(self) -> None:
        [chamada] = self.executar(_pedido(), texto="quero iphone ate 500 dolares").call_args_list
        self.assertIn("iphone", chamada.args[1])
        self.assertEqual(list(chamada.args[2]), [])

    def test_ver_mais_desligada_ou_sem_tempo_nao_contam(self) -> None:
        for pedido, ligada in (
            (_pedido(paginacao={"cursor": "c", "tamanho": 3}), True), (_pedido(), False),
            (_pedido(timeout_ms=2 * procura_do_dia.TECTO_MS), True),
        ):
            with self.subTest(pedido=pedido, ligada=ligada):
                self.executar(pedido, ligada=ligada).assert_not_called()

    def test_o_que_corre_mal_avisa_e_nao_levanta(self) -> None:
        with mock.patch.object(procura_do_dia.tenant_guard, "tx", side_effect=ValueError("ana 923")):
            procura_do_dia.contar(_pedido(), "arroz", ["a"], self.avisos.append)
        self.assertEqual(self.avisos, ["ValueError"])

    def test_sem_nada_a_contar_nao_vai_a_base(self) -> None:
        with mock.patch.object(procura_do_dia.tenant_guard, "tx") as tx:
            procura_do_dia.contar(_pedido(), "923456789", [], self.avisos.append)
        tx.assert_not_called()


if __name__ == "__main__":
    unittest.main()
