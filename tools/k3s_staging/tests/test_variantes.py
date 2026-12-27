"""Um produto com variantes em `staging` (KAM-389): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, pontos_na_conversa, variantes
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
SKU = "med-389-camisola"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = variantes.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_as_variantes()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                variantes.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            variantes.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComVariantes(No):
    """O no falso da `pontos_na_conversa`, com as combinacoes no COM e um Vendedor que as pergunta."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada"), estado: str = "", com_as_flags: str = "1") -> None:
        super().__init__(defeito, flags)
        self.estado, self.com_as_flags = estado, com_as_flags
        #: `(cor, tamanho): (stock, preco)`.
        self.combinacoes: dict[tuple[str, str], tuple[int, int]] = {}
        self.cor: dict[str, str] = {}
        self.gravacoes = 0

    def com(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        rota, corpo = pedido["rota"].rpartition("/")[2], pedido["corpo"]
        valor = {"versao": "1"}
        if rota == "upsert-product-draft":
            self.estado = "rascunho"
        elif rota == "screen":
            valor = {"publicavel": self.defeito != "nao deixa publicar", "regras": []}
        elif rota == "publish-product":
            self.estado = "publicado"
            return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"tipo": "ok"}}), returncode=0)
        elif rota == "save-product-variants":
            self.gravacoes += 1
            recusa = self.defeito == "nao grava" or (self.defeito == "nao repoe" and not corpo["eixos"])
            if not recusa:
                self.combinacoes = {tuple(v.lower() for v in c["valores"]): (c["stock"], int(c["precoMinor"] or 150000))
                                    for c in corpo["combinacoes"]}
            valor = {"desfecho": "recusada" if recusa else "gravada"}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def sql(self, texto):
        if "q:camisola" in texto:
            return [[self.estado]] if self.estado else []
        return super().sql(texto)

    def ha(self, cor: str) -> list[str]:
        return [t for (c, t), (stock, _) in self.combinacoes.items() if c == cor and stock]

    def valores(self, eixo: str, quais: list[str]) -> list[str]:
        return [f"var:{SKU}:{eixo}:{v}" for v in quais]

    def escolhida(self, cor: str, tamanho: str) -> None:
        stock, _ = self.combinacoes[(cor, tamanho)]
        self.texto = f"Camisola de algodao ({cor.capitalize()}, {tamanho.upper()})"
        self.opcoes = [f"qty:{SKU}-{cor}-{tamanho}:{n}" for n in range(1, stock + 1)]

    def receber(self, contacto, mensagem) -> None:
        self.texto, self.opcoes = "Camisola de algodao", []
        if mensagem["type"] == "text":
            if mensagem["text"]["body"] == "42":
                self.escolhida(self.cor[contacto], "m" if self.defeito == "le mal" else "42")
            elif self.defeito == "tudo na pesquisa":
                self.texto = "Camisola de algodao\nCamisola de algodao (Azul, M)"
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident.startswith("art:comprar:"):
            self.opcoes = self.valores("cor", ["azul", "preto"]) + (["qty:x:1"] if self.defeito == "salta a cor" else [])
        elif ":cor:" in ident:
            cor = self.cor[contacto] = ident.rpartition(":")[2]
            self.texto = f"Cor: {cor.capitalize()}"
            if len(self.ha(cor)) == 1 and self.defeito != "pergunta sempre":
                self.escolhida(cor, self.ha(cor)[0])
            else:
                self.opcoes = self.valores("tamanho", self.ha(cor))
        elif ":tamanho:" in ident:
            self.texto = "Tamanho: 42"
            self.opcoes = self.valores("cor", ["azul", "preto"] if self.defeito == "oferece a que nao ha" else ["azul"])
        else:
            stock, preco = self.combinacoes[("azul", "42")]
            if stock or self.defeito == "vende a esgotada":
                preco = 150000 if self.defeito == "outro preco" else preco
                self.texto, self.opcoes = f"(Azul, 42) Total: 1 {preco // 100 - 1000} Kz", ["confirm:c1"]
            else:
                self.texto = "Que tamanho quer?" if self.defeito == "cala o porque" else "Não há unidades suficientes."
                self.opcoes = self.valores("tamanho", self.ha("azul"))

    def correr(self) -> bool:
        partes = variantes.MEDICAO + "\n\nmedir_os_pontos_na_conversa = medir_as_variantes\n"
        partes += f"flag_do_pod = lambda *_: {self.com_as_flags!r}\n"
        partes += "import time\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_o_produto_volta_a_simples(self) -> None:
        for estado in ("", "rascunho", "publicado"):
            with self.subTest(estado=estado):
                no = NoComVariantes(estado=estado)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((no.estado, no.combinacoes, no.feitas, len(no.clientes)), ("publicado", {}, [], 2))

    def test_cada_defeito_reprova_no_seu_passo_e_o_produto_repoe_se(self) -> None:
        for defeito, passo in (("nao grava", "o dono grava as combinacoes"), ("salta a cor", "a cor"),
                               ("le mal", "a quantidade da combinacao"), ("outro preco", "o resumo"),
                               ("pergunta sempre", "um so tamanho"), ("oferece a que nao ha", "a troca"), ("cala o porque", "esgotou entretanto"),
                               ("vende a esgotada", "esgotou entretanto"), ("tudo na pesquisa", "aparece uma vez"),
                               ("nao repoe", "reposicao")):
            with self.subTest(defeito):
                no = NoComVariantes(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(bool(no.combinacoes), defeito == "nao repoe")

    def test_com_o_nome_recusado_nao_se_publica(self) -> None:
        no = NoComVariantes("nao deixa publicar")
        self.assertFalse(no.correr())
        self.assertEqual((no.emitidos["o nome do produto"], no.estado, no.gravacoes), (False, "rascunho", 0))

    def test_sem_as_flags_nao_escreve_nada(self) -> None:
        for no in (NoComVariantes(flags=("ligada", "")), NoComVariantes(com_as_flags="")):
            self.assertFalse(no.correr())
            self.assertEqual((no.nascidos, no.gravacoes, no.estado), (0, 0, ""))


if __name__ == "__main__":
    unittest.main()
