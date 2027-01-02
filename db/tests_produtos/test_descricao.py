"""A pesquisa por descricao contra um PostgreSQL real (KAM-415).

Do evento do catalogo ao que o `search_catalog` devolve. O que se le de cada frase, sem base, esta em
`libs/py-core/tests/test_usos.py`; o que o cliente le, em `services/agr/tests/test_pesquisa_por_descricao.py`.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

from tests_produtos.test_filtros import ComFicha
from tests_produtos.test_indice import _agr, pesquisa

from kamba_core.idx import descricao, usos  # noqa: E402 — o `test_indice` poe o caminho


class TestDescricao(ComFicha):
    def completa(self, texto: str, tenant: str | None = None, **opcoes) -> pesquisa.Procura:
        procura = self.procurar(texto, tenant, esgotados_no_fim=True)
        return descricao.completar(self.conexao, tenant or self.loja, texto, procura, tecto_ms=2_000, **opcoes)

    def achados(self, texto: str, tenant: str | None = None) -> list[str]:
        return [linha["sku"] for linha, _ in self.completa(texto, tenant).linhas]

    def casa(self) -> None:
        self.produto("frio", "Frigorífico Hisense 90 L", 180_000)
        self.produto("frio-g", "Frigorífico Samsung 300 L", 450_000, "Marca: Samsung")
        self.produto("ferro", "Ferro a vapor Philips", 25_000)
        self.produto("calcas", "Calças de ganga", 12_000)
        self.produto("cinto", "Cinto de couro", 8_000)
        self.produto("leite", "Leite UHT 1 L", 900)
        self.produto("creme", "Leite corporal Nivea", 4_000)

    def test_o_nome_angolano_e_o_uso_acham_e_nunca_como_certo(self) -> None:
        self.casa()
        for texto, skus in (
            ("tem geleira?", ["frio", "frio-g"]),
            ("algo para passar a roupa", ["ferro"]),
            ("alguma coisa para segurar as calças", ["cinto"]),
        ):
            with self.subTest(texto=texto):
                procura = self.completa(texto)
                self.assertEqual([linha["sku"] for linha, _ in procura.linhas], skus)
                self.assertTrue(procura.so_parecidos)
                self.assertTrue(procura.descrito)

    def test_quem_diz_o_nome_do_artigo_compra_como_antes(self) -> None:
        self.casa()
        for texto in ("quero comprar um ferro", "calças de ganga", "quanto custa o frigorífico samsung?"):
            with self.subTest(texto=texto):
                antes, depois = self.procurar(texto, esgotados_no_fim=True), self.completa(texto)
                self.assertEqual([l["sku"] for l, _ in depois.linhas], [l["sku"] for l, _ in antes.linhas])
                self.assertFalse(depois.so_parecidos)
                self.assertFalse(depois.descrito)

    def test_o_nome_que_tambem_e_o_de_outra_coisa_so_se_mostra(self) -> None:
        """«Leite corporal» a frente, e como certo, a quem pede leite."""
        self.casa()
        antes = self.procurar("leite", esgotados_no_fim=True)
        creme_primeiro = sorted(antes.linhas, key=lambda l: l[0]["sku"] != "creme")
        procura = descricao.completar(
            self.conexao, self.loja, "leite", replace(antes, linhas=tuple(creme_primeiro)), tecto_ms=2_000)
        self.assertEqual(procura.linhas[0][0]["sku"], "leite")
        self.assertTrue(procura.so_parecidos)

    def test_um_artigo_que_a_lista_nao_conhece_nao_passa_a_frente_do_que_ela_conhece(self) -> None:
        self.produto("tempos", "Óleo 2 tempos 1L", 3_000)
        self.produto("palma", "Óleo de palma 1L", 2_000)
        texto = "óleo de dendém, quanto custa?"
        antes = self.procurar(texto, esgotados_no_fim=True)
        antes = replace(antes, linhas=tuple(sorted(antes.linhas, key=lambda l: l[0]["sku"] != "tempos")))
        procura = descricao.completar(self.conexao, self.loja, texto, antes, tecto_ms=2_000)
        self.assertEqual([l["sku"] for l, _ in procura.linhas], ["palma"])

    def test_o_que_a_loja_nao_tem_nao_mostra_outra_coisa(self) -> None:
        self.casa()
        # Um artigo que a lista nao conhece e partilha uma palavra: mostra-se, e deixa de sair como certo.
        self.produto("porta", "Portarroupa dobrável de roupa", 6_000)
        texto = "algo para lavar a roupa sozinho"
        antes, depois = self.procurar(texto, esgotados_no_fim=True), self.completa(texto)
        self.assertEqual(([l["sku"] for l, _ in antes.linhas], antes.so_parecidos), (["porta"], False))
        self.assertTrue(depois.so_parecidos)
        self.assertFalse(depois.descrito)
        # Um que a lista sabe ser outra coisa nem se mostra.
        outra = self.tenant_em("ativo")
        self.produto("calcas", "Calças de ganga", 12_000, tenant=outra)
        self.assertEqual(len(self.procurar("algo para segurar as calças", outra).linhas), 1)
        self.assertEqual(self.achados("algo para segurar as calças", outra), [])

    def test_o_que_o_cliente_recusa_ou_nao_disse_nao_se_oferece(self) -> None:
        self.produto("amendoim", "Manteiga de amendoim", 3_000)
        self.produto("margarina", "Margarina Vaqueiro", 2_000)
        self.produto("batata", "Batata rena 1 kg", 800)
        self.produto("tomate", "Tomate fresco 1 kg", 900)
        self.assertEqual(self.achados("algo para barrar no pão sem amendoim"), ["margarina"])
        for texto, skus in (("quero alho", []), ("tem tomate?", ["tomate"]), ("algo para fazer sopa", ["batata", "tomate"])):
            with self.subTest(texto=texto):
                self.assertEqual(self.achados(texto), skus)

    def test_quem_fala_de_uma_alergia_nao_recebe_o_que_a_causa_nem_nada_como_certo(self) -> None:
        self.produto("ginguba", "Manteiga de ginguba", 3_000)
        self.produto("carcaca", "Pão carcaça", 100)
        texto = "o meu filho é alérgico a amendoim, tem algo para pôr no pão? manteiga"
        self.assertIn("ginguba", [l["sku"] for l, _ in self.procurar(texto).linhas])
        procura = self.completa(texto)
        self.assertEqual([l["sku"] for l, _ in procura.linhas], ["carcaca"])
        self.assertTrue(procura.so_parecidos)
        self.assertFalse(procura.descrito)

    def test_quem_se_magoou_ou_engoliu_nao_recebe_o_que_lhe_faz_mal(self) -> None:
        """KAM-623. A pesquisa pelas palavras dava estes como certos, ou mostrava-os."""
        for sku, nome in (("motor", "Óleo de motor 15W40 5L"), ("carrinho", "Carrinho de mão"), ("lixivia", "Lixívia 1L"), ("corrector", "Corrector líquido"),
                          ("bomba", "Electrobomba de água 1HP"), ("contactos", "Limpa-contactos spray"), ("xarope", "Xarope para a tosse"),
                          ("luvas", "Luvas de forno para a mão")):
            self.produto(sku, nome, 5_000)
        for texto, antes, depois in (
            ("queimei a mão no motor, o que ponho por cima?", "motor", []),
            ("caiu-me um líquido no olho", "corrector", []),
            ("o meu filho bebeu lixívia, o que lhe dou", "lixivia", []),
            ("o bebé está com tosse, que dou?", "xarope", []),
            ("óleo para fritar peixe", "motor", []),
            ("água fresca para beber no caminho", "bomba", []),
            ("quero algo para limpar os dentes", "contactos", []),
            ("queimei a mão no motor, quero luvas", "motor", ["luvas"]),
        ):
            with self.subTest(texto=texto):
                procura = self.procurar(texto, esgotados_no_fim=True)
                self.assertIn(antes, [l["sku"] for l, _ in procura.linhas])
                self.assertEqual(self.achados(texto), depois)
                # Com a base lenta, a mesma trava. So o verbo em comum e que fica, e nunca como certo.
                if "dentes" not in texto:
                    self.assertEqual([l["sku"] for l, _ in descricao.sem_leitura(texto, procura).linhas], depois)

    def test_o_remedio_pelo_nome_continua_a_sair_como_certo(self) -> None:
        self.produto("xarope", "Xarope para a tosse", 3_000)
        for texto in ("xarope para a tosse", "tem xarope para a tosse do bebé?"):
            with self.subTest(texto=texto):
                procura = self.completa(texto)
                self.assertEqual([l["sku"] for l, _ in procura.linhas], ["xarope"])
                self.assertFalse(procura.so_parecidos)
        # Um adulto que so diz o sintoma ve-o, e nunca como certo.
        procura = self.completa("estou com uma tosse que não passa")
        self.assertEqual(([l["sku"] for l, _ in procura.linhas], procura.so_parecidos), (["xarope"], True))

    def test_o_que_a_lista_nao_conhece_e_diz_o_mesmo_vem_a_frente(self) -> None:
        self.produto("branca", "Velas brancas", 500)
        self.produto("bolo", "Conjunto para o bolo de aniversário", 700)
        self.produto("festa", "Balões coloridos", 300)
        self.assertEqual(self.achados("algo para enfeitar o bolo de aniversário")[0], "bolo")

    def test_o_preco_e_a_marca_do_pedido_contam(self) -> None:
        self.casa()
        self.assertEqual(self.achados("geleira até 200 mil"), ["frio"])
        self.assertEqual(self.achados("geleira samsung"), ["frio-g"])

    def test_o_esgotado_vai_para_o_fim_e_o_despublicado_nao_sai(self) -> None:
        self.casa()
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 0 WHERE tenant_id = %s AND sku = 'frio'", (self.loja,))
        self.assertEqual(self.achados("geleira"), ["frio-g", "frio"])
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = %s AND sku = 'frio-g'", (self.loja,))
        self.assertEqual(self.achados("geleira"), ["frio"])

    def test_com_dois_tipos_vem_um_de_cada_e_o_esgotado_no_fim(self) -> None:
        self.produto("ar-1", "Ar condicionado 9000 BTU", 200_000)
        self.produto("ar-2", "Ar condicionado 12000 BTU", 250_000)
        self.produto("vento", "Ventoinha de pé", 300_000)
        self.assertEqual(self.achados("algo para refrescar a sala"), ["ar-1", "vento", "ar-2"])
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 0 WHERE tenant_id = %s AND sku = 'vento'", (self.loja,))
        self.assertEqual(self.achados("algo para refrescar a sala"), ["ar-1", "ar-2", "vento"])

    def test_so_a_loja_de_quem_pergunta_e_so_se_estiver_activa(self) -> None:
        self.casa()
        outra = self.tenant_em("ativo")
        self.produto("frio-dela", "Frigorífico LG", 1, tenant=outra)
        self.assertEqual(self.achados("geleira", outra), ["frio-dela"])
        self.assertNotIn("frio-dela", self.achados("geleira"))
        self.semente.execute("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = %s", (self.loja,))
        self.assertEqual(self.achados("geleira"), [])

    def test_o_limite_da_resposta_mantem_se(self) -> None:
        for i in range(30):
            self.produto(f"frio-{i:02d}", f"Frigorífico modelo {i}", 100_000 + i)
        self.assertEqual(len(self.completa("geleira", limite=5).linhas), 5)

    def _pedir(self, texto: str, **opcoes):
        agr = _agr()
        pedido = agr.esp.Pedido(
            ctx=SimpleNamespace(tenant_id=self.loja), args=agr.vendedor.ArgumentosDeSearchCatalog(query=texto),
            timeout_ms=2_000, ligacao=self.conexao,
        )
        return agr.idx.executar(pedido, com_filtros=True, esgotados_no_fim=True, **opcoes).data

    def test_o_executor_so_descreve_com_a_flag(self) -> None:
        self.casa()
        com = self._pedir("geleira", por_descricao=True)
        self.assertEqual([c["sku"] for c in com["candidatos"]], ["frio", "frio-g"])
        self.assertTrue(com["so_parecidos"] and com["descrito"])
        sem = self._pedir("geleira")
        self.assertEqual((list(sem["candidatos"]), "descrito" in sem), ([], False))

    def test_uma_leitura_que_passa_do_tecto_deixa_a_pesquisa_que_ja_havia(self) -> None:
        self.casa()
        lenta = descricao.SQL_DO_TIPO.replace("  SELECT v.sku", "  SELECT pg_sleep(1), v.sku", 1)
        with mock.patch.object(descricao, "SQL_DO_TIPO", lenta), mock.patch.object(_agr().idx, "TECTO_DA_DESCRICAO_MS", 50):
            avisos: list[str] = []
            dados = self._pedir(
                "algo para segurar as calças", por_descricao=True, descricao_sem_tempo=lambda: avisos.append("sem tempo"))
        self.assertEqual(avisos, ["sem tempo"])
        self.assertEqual([c["sku"] for c in dados["candidatos"]], ["calcas"])
        self.assertNotIn("descrito", dados)
        self.assertTrue(dados["so_parecidos"], "a trava nao precisa da base: as calcas nao saem como certas")
        # E a ligacao continua a servir.
        self.assertEqual(self.achados("geleira"), ["frio", "frio-g"])

    def test_numa_loja_grande_cabe_no_tecto(self) -> None:
        """5 000 produtos, 1 250 do tipo pedido, acabados de importar: ainda sem estatisticas, o PostgreSQL cruzava tudo.

        Com o tecto verdadeiro: a leitura que passa dele cancela-se, e o ensaio cai.
        """
        self.semente.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado) "
            "SELECT %s, 'g-' || i, CASE WHEN i %% 4 = 0 THEN 'Carregador ' ELSE 'Artigo ' END || i, 'fixo', 1000 + i, 'publicado' "
            "  FROM generate_series(1, 5000) i", (self.loja,))
        self.semente.execute(
            "INSERT INTO idx.search_doc (tenant_id, product_ref, norm_versao, nome_norm) "
            "SELECT tenant_id, sku, 1, lower(nome) FROM platform.offer_terms "
            " WHERE tenant_id = %s", (self.loja,))
        texto = "algo para carregar o telefone"
        antes = self.procurar(texto, esgotados_no_fim=True)
        for _ in range(3):
            depois = descricao.completar(self.conexao, self.loja, texto, antes, tecto_ms=_agr().idx.TECTO_DA_DESCRICAO_MS)
            self.assertTrue(depois.descrito)

    def test_a_leitura_da_descricao_nunca_cruza_tudo(self) -> None:
        """O ensaio de cima mede tempo, e numa maquina rapida passa tambem sem a proteccao: aqui ve-se que ela esta posta."""
        self.casa()
        leitura = descricao.SQL_DO_TIPO.replace(
            "AS com_o_pedido,\n", "AS com_o_pedido, 1 / (current_setting('enable_nestloop') = 'off')::int AS sem_cruzar,\n", 1)
        self.assertNotEqual(leitura, descricao.SQL_DO_TIPO)
        antes = self.procurar("algo para segurar as calças", esgotados_no_fim=True)
        with mock.patch.object(descricao, "SQL_DO_TIPO", leitura):
            descricao.completar(self.conexao, self.loja, "algo para segurar as calças", antes, tecto_ms=5_000)


class TestTecto(unittest.TestCase):
    def test_os_nomes_a_procurar_sao_uma_tsquery_e_nao_texto_do_cliente(self) -> None:
        """A consulta leva nomes da lista: o que o cliente escreve so entra pelos lexemas do `tsquery`."""
        for quem in usos.DADOS:
            self.assertNotRegex(descricao._nomes((quem,)).replace("'", ""), r"[^a-z0-9 |&():A]")


if __name__ == "__main__":
    unittest.main()
