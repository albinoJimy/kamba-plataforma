"""KAM-301: a loja e avisada quando o nome de um artigo faria a guarda de saida recusar a linha de artigo.

* a pergunta (`catalogo/nome_na_saida.py`): faz-se a guarda, sobre a linha que o
  *renderer* escreve, e nao a uma copia da regra;
* os dois caminhos: os dados do `create_product_draft` (a porta do AGR para a
  rota do KAM-043) e a mensagem da vertical do dono (KAM-119);
* os nomes que a guarda deixa sair (o catalogo de ensaio e as *fixtures* do
  golden) nao levam aviso;
* um nome que a `Oferta` ja recusa (`NomeComPrecoError`) tambem leva aviso, por
  decisao do fundador de 2026-12-04.

Os nomes que levam aviso sao escritos aqui a mao, e nao tirados da guarda: um
oraculo importado do alvo trocava a constante e o ensaio ficava verde.
"""

from __future__ import annotations

import dataclasses
import json
import re
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from test_catalogo_dono import A, Mundo, _ate_ao_rascunho, jpeg

from kamba_agr.catalogo import nome_na_saida
from kamba_agr.catalogo.nome_na_saida import nome_nao_sai
from kamba_agr.verticais.dono import catalogo as conversa
from kamba_agr.verticais.vendedor.fakes import CATALOGO

RAIZ = Path(__file__).resolve().parents[3]

#: Nomes que a guarda de saida recusa na linha de artigo desde o KAM-295: dez
#: digitos ligados por barras, e nove ligados por espacos e por um ponto final.
RECUSADO: str = "Sapatilha tamanhos 36/37/38/39/40 azul"
#: Oito digitos no nome: passavam a nove com o stock ao lado («- 5 unidades»).
#: Desde o KAM-358 («Esconder os dois») o stock nao leva numero, e o nome sai.
RECUSADO_SO_COM_O_STOCK: str = "Bloco 12 34 56 78 ."
#: Nomes de catalogo com digitos que continuam a sair (medidos no KAM-295).
QUE_SAEM: tuple[str, ...] = ("Pneu 205/55/16 radial", "Televisor 55 polegadas", "Vestido 2 pecas")


def _nomes_do_golden() -> list[tuple[str, str, str, int | None, int | None]]:
    """(sku, nome, preco_tipo, preco_minor, stock) das *fixtures* dos tres goldens."""
    linhas = []
    for vertical in ("vendedor", "servicos"):
        dados = json.loads((RAIZ / f"golden/{vertical}/v1/fixtures.json").read_text(encoding="utf-8"))
        for p in dados["base"]["catalogo"]:
            linhas.append(
                (str(p.get("sku") or p.get("service_id")), p["nome"], p["preco_tipo"], p.get("preco_minor"), p.get("stock"))
            )
    visao = json.loads((RAIZ / "golden/dono/v1/fixtures.json").read_text(encoding="utf-8"))["visao"]
    for chave, campos in visao.items():
        linhas.append((f"cat-{chave}", campos["nome"]["valor"], "fixo", 1_200_000, 5))
    return linhas


class TestAPergunta(unittest.TestCase):
    def test_um_nome_que_a_guarda_recusa_leva_aviso(self) -> None:
        for tipo, preco in (("fixo", 1_200_000), ("a_partir_de", 1_200_000), ("sob_consulta", None)):
            with self.subTest(tipo=tipo):
                self.assertTrue(nome_nao_sai("cat-1", RECUSADO, tipo, preco_minor=preco, stock=5))
                self.assertTrue(nome_nao_sai("cat-1", RECUSADO, tipo, preco_minor=preco))

    def test_cada_forma_da_linha_conta_e_o_stock_tambem(self) -> None:
        # So o nome, ou o nome e o preco: oito digitos, sai. Com o stock ao lado
        # eram nove; desde o KAM-358 o stock sai «em stock» ou «sem stock», sem
        # numero, e o nome sai em todas as formas.
        self.assertFalse(nome_nao_sai("cat-1", RECUSADO_SO_COM_O_STOCK, "fixo", preco_minor=1_200_000))
        self.assertFalse(nome_nao_sai("cat-1", RECUSADO_SO_COM_O_STOCK, "fixo", preco_minor=1_200_000, stock=5))
        self.assertFalse(nome_nao_sai("cat-1", RECUSADO_SO_COM_O_STOCK, "fixo", preco_minor=1_200_000, stock=0))

    def test_a_pergunta_e_feita_a_guarda_e_nao_a_uma_copia(self) -> None:
        # Com a guarda a dizer `ok` a tudo, o aviso desaparece: nao ha outra regra.
        with mock.patch.object(nome_na_saida, "veredicto_de_saida", return_value="ok") as guarda:
            self.assertFalse(nome_nao_sai("cat-1", RECUSADO, "fixo", preco_minor=1_200_000, stock=5))
        # E o que lhe chega e a linha do *renderer* (sem o `sku` nem o numero de
        # stock desde o KAM-358), com o `sku` e o nome como o Vendedor os passa.
        linhas = [c.args[0] for c in guarda.call_args_list]
        self.assertIn(f"{RECUSADO} - 12 000 Kz - em stock", linhas)
        self.assertTrue(all(c.kwargs == {"skus": ("cat-1",), "designacoes": (RECUSADO,)} for c in guarda.call_args_list))

    def test_nomes_que_saem_nao_levam_aviso(self) -> None:
        for nome in QUE_SAEM:
            with self.subTest(nome=nome):
                self.assertFalse(nome_nao_sai("cat-1", nome, "fixo", preco_minor=4_500_000, stock=3))

    def test_o_catalogo_de_ensaio_e_o_golden_nao_levam_aviso(self) -> None:
        produtos = [(p.sku, p.designacao, p.preco_tipo, p.preco_minor, p.stock) for p in CATALOGO]
        produtos += _nomes_do_golden()
        self.assertGreaterEqual(len(produtos), 15)
        for sku, nome, tipo, preco, stock in produtos:
            with self.subTest(nome=nome):
                self.assertFalse(nome_nao_sai(sku, nome, tipo, preco_minor=preco, stock=stock))

    def test_o_nome_que_a_oferta_recusa_tambem_leva_aviso(self) -> None:
        # A `Oferta` recusa-os antes da guarda (`NomeComPrecoError`), e o artigo
        # tambem nao sai. Decisao do fundador de 2026-12-04: leva aviso. Um de
        # cada forma: nove digitos em grupos de tres, cinco soltos, quatro a seguir
        # a uma palavra de preco, e moeda.
        for nome in ("Telemovel 999 123 456 preto", "Camisa 12345 azul", "Camisa a 2500", "Camisa 500 Kz azul"):
            with self.subTest(nome=nome):
                self.assertTrue(nome_nao_sai("cat-1", nome, "fixo", preco_minor=100, stock=1))
        # E pergunta-se a `Oferta`, sem a guarda: com ela a dizer `ok`, o aviso fica.
        with mock.patch.object(nome_na_saida, "veredicto_de_saida", return_value="ok") as guarda:
            self.assertTrue(nome_nao_sai("cat-1", "Camisa 12345 azul", "fixo", preco_minor=100))
        guarda.assert_not_called()

    def test_a_pergunta_e_feita_a_oferta_e_nao_a_uma_copia_do_padrao(self) -> None:
        # Com a `Oferta` a recusar tudo, um nome limpo leva aviso; uma copia do
        # padrao dela nao veria a troca.
        class Recusa:
            def __init__(self, **_kw: Any) -> None:
                raise nome_na_saida.NomeComPrecoError("sonda")

        with mock.patch.object(nome_na_saida, "Oferta", Recusa):
            self.assertTrue(nome_nao_sai("cat-1", "Camisa polo", "fixo", preco_minor=100))


class _ComONome(unittest.TestCase):
    def setUp(self) -> None:
        self.m = Mundo(medias={"m1": jpeg(b"P1")})
        self.addCleanup(self.m.fechar)

    def _por_o_nome(self, ingestao: str, nome: str) -> None:
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None
        campos = dict(linha.campos)
        campos["nome"] = dataclasses.replace(campos["nome"], valor=nome)
        self.m.repo.gravar(linha, dataclasses.replace(linha, campos=campos))


class TestPelaTool(_ComONome):
    """O `create_product_draft`, que escreve no COM pela rota do KAM-043."""

    def _rascunho(self, nome: str) -> Any:
        ingestao = self.m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        self._por_o_nome(ingestao, nome)
        return ingestao, _ate_ao_rascunho(self.m, ingestao)

    def test_um_nome_recusado_leva_o_aviso_e_o_rascunho_grava_se(self) -> None:
        _ingestao, r = self._rascunho(RECUSADO)
        self.assertEqual(r.data["estado"], "rascunho")
        self.assertIs(r.data["nome_nao_sai"], True)
        # So avisa: o botao de publicar nasce, e o Registo recebe o rascunho.
        self.assertTrue(r.data["action_id"])
        self.assertTrue(self.m.registo.rascunhos)

    def test_editar_o_nome_volta_a_perguntar(self) -> None:
        # A edicao e a correccao pela tool, que reescreve o mesmo rascunho; nos
        # dois sentidos.
        ingestao, r = self._rascunho("Camisa polo")
        self.assertIs(r.data["nome_nao_sai"], False)
        r = self.m.invocar("create_product_draft", {"ingestao": ingestao, "respostas": {"nome": RECUSADO}})
        self.assertEqual((r.data["estado"], r.data["nome_nao_sai"]), ("rascunho", True))
        r = self.m.invocar("create_product_draft", {"ingestao": ingestao, "respostas": {"nome": "Sapatilha azul"}})
        self.assertEqual((r.data["estado"], r.data["nome_nao_sai"]), ("rascunho", False))

    def test_um_nome_que_sai_nao_leva_aviso(self) -> None:
        _ingestao, r = self._rascunho("Camisa polo")
        self.assertIs(r.data["nome_nao_sai"], False)

    def test_o_preco_e_o_stock_do_rascunho_chegam_a_pergunta(self) -> None:
        # Este nome so nao saia com o numero de stock ao lado; desde o KAM-358 o
        # stock nao leva numero, e o nome sai. O stock do rascunho continua a
        # chegar a pergunta (cinco unidades, de `_ate_ao_rascunho`).
        ingestao, r = self._rascunho(RECUSADO_SO_COM_O_STOCK)
        self.assertIs(r.data["nome_nao_sai"], False)
        self.assertEqual(self.m.repo.ler(A, ingestao).campos["stock"].valor, "5")  # type: ignore[union-attr]


class TestPelaVerticalDoDono(_ComONome):
    """A vertical do dono do KAM-119, de ponta a ponta pelo grafo."""

    def _ate_ao_resumo(self, nome: str) -> tuple[str, tuple]:
        ingestao = self.m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        self._por_o_nome(ingestao, nome)
        self.m.turno("e fixo")
        _f, _t, botoes = self.m.turno("12 mil")
        self.m.turno(botao=botoes[0])
        self.m.turno("garantido")
        _f, _t, botoes = self.m.turno("5")
        self.m.turno(botao=botoes[0])
        _f, texto, botoes = self.m.turno("entrega em Luanda")
        return texto, botoes

    def test_um_nome_recusado_leva_o_aviso_e_o_botao(self) -> None:
        texto, botoes = self._ate_ao_resumo(RECUSADO)
        self.assertIn(conversa.MSG_RESUMO, texto)
        self.assertIn(conversa.MSG_REVER_NOME, texto)
        self.assertEqual(len(botoes), 1)
        self.assertTrue(botoes[0].startswith("confirm:"))

    def test_um_nome_que_sai_nao_leva_aviso(self) -> None:
        texto, _botoes = self._ate_ao_resumo("Camisa polo")
        self.assertIn(conversa.MSG_RESUMO, texto)
        self.assertNotIn(conversa.MSG_REVER_NOME, texto)

    def test_o_aviso_diz_o_que_fazer_e_nao_repete_o_numero(self) -> None:
        self.assertIn("Reveja o nome", conversa.MSG_REVER_NOME)
        self.assertIsNone(re.search(r"\d", conversa.MSG_REVER_NOME))


if __name__ == "__main__":
    unittest.main()
