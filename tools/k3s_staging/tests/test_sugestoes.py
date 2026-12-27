"""O que se sugere em `staging` (KAM-413): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, pontos_na_conversa, sugestoes
from k3s_staging.tests.test_pontos_na_conversa import No, hexa

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
SUGERIDOS = ("stg-cabo", "stg-auriculares", "stg-pelicula-mate")
NOMES = {"stg-carregador": "Carregador de parede", "stg-cabo": "Cabo USB tipo C"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = sugestoes.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_as_sugestoes()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                sugestoes.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            sugestoes.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComSugestoes(No):
    """O no falso da `pontos_na_conversa`, com a definicao no COM e um Vendedor que sugere."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada"), no_painel: str = "ligada", valor: bool = True) -> None:
        super().__init__(defeito, flags)
        self.no_painel, self.versoes = no_painel, [(valor, False)]
        self.carrinhos: dict[str, list[str]] = {}
        self.sugeriu: set[str] = set()
        self.lista: list[dict] = []

    def com(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        if pedido["rota"].endswith("update-store-setting"):
            valor = pedido["corpo"]["valor"]
            if valor is False or self.defeito != "nao repoe":
                self.versoes.append((True if valor is None else valor, valor is not None))
        valor, da_loja = self.versoes[-1]
        item = {"chave": sugestoes.MEDICAO.split('CHAVE = "')[1].split('"')[0], "valor": valor, "daLoja": da_loja,
                "versao": len(self.versoes) - 1}
        lido = item if pedido["rota"].endswith("update-store-setting") else {"itens": [item]}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": lido}}), returncode=0)

    def sql(self, texto):
        if "q:lista" in texto:
            return [[hexa(json.dumps(self.lista))]]
        return super().sql(texto)

    def resumo(self, contacto) -> None:
        self.texto = " ".join(NOMES[s] for s in self.carrinhos[contacto]) + " Total: 1 Kz"
        self.opcoes, self.lista = ["confirm:c1"], []

    def receber(self, contacto, mensagem) -> None:
        if mensagem["type"] == "text":
            corpo = mensagem["text"]["body"]
            if "obrigado" in corpo:
                if self.defeito == "o nao cancela":
                    self.texto, self.opcoes = "Cancelado.", []
                    return
            else:
                self.carrinhos.setdefault(contacto, []).append("stg-cabo" if "cabos" in corpo else "stg-carregador")
            self.resumo(contacto)
            novo = "obrigado" not in corpo and (contacto not in self.sugeriu or self.defeito == "repete")
            if novo and (self.versoes[-1][0] or self.defeito == "nao le a definicao"):
                self.sugeriu.add(contacto)
                skus = (*SUGERIDOS, "stg-pelicula-vidro") if self.defeito == "quatro" else SUGERIDOS
                skus = ("stg-carregador",) if self.defeito == "sugere o que ja tem" else skus
                self.opcoes = [f"opt:{s}" for s in skus] + ["cart:seguir:c1"]
                preco = "" if self.defeito == "sem preco" else "1 000 Kz"
                self.lista = [{"id": i, "titulo": i, "descricao": preco} for i in self.opcoes]
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident.startswith("opt:"):
            if self.defeito == "o toque troca o carrinho":
                self.carrinhos[contacto] = ["stg-cabo"]
            self.opcoes = [f"art:comprar:{ident[4:]}", "x:outro" if self.defeito == "sem volta" else "cart:abrir:c1"]
        else:
            self.resumo(contacto)

    def correr(self) -> bool:
        partes = sugestoes.MEDICAO + "\n\nmedir_os_pontos_na_conversa = medir_as_sugestoes\n"
        partes += f"flag_do_pod = lambda *_: {self.no_painel!r}\num = lambda t: sql(t)[0][0] if 'q:lista' in t else '0'\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_a_definicao_volta_a_omissao(self) -> None:
        no = NoComSugestoes()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.versoes, no.feitas), ([(True, False), (False, True), (True, False)], []))

    def test_cada_defeito_reprova_no_seu_passo(self) -> None:
        for defeito, passo in (("nao le a definicao", "desligada pela loja"), ("nao repoe", "reposicao"),
                               ("quatro", "a sugestao"), ("sem preco", "a sugestao"), ("sugere o que ja tem", "a sugestao"),
                               ("sem volta", "o produto tocado"), ("o toque troca o carrinho", "o carrinho mantem-se"),
                               ("repete", "uma por carrinho"), ("o nao cancela", "nao, obrigado")):
            with self.subTest(defeito):
                no = NoComSugestoes(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(no.versoes[-1][0], defeito != "nao repoe")

    def test_sem_as_flags_ou_com_a_loja_desligada_nao_escreve_nada(self) -> None:
        for no in (NoComSugestoes(flags=("ligada", "")), NoComSugestoes(no_painel=""), NoComSugestoes(valor=False)):
            self.assertFalse(no.correr())
            self.assertEqual((no.nascidos, len(no.versoes)), (0, 1))
