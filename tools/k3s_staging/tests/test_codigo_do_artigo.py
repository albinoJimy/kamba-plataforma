"""O codigo de barras e a referencia em `staging` (KAM-385): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, codigo_do_artigo, conversa, jornada, pontos_na_conversa
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
CODIGO = "2000000003856"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = codigo_do_artigo.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_o_codigo()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                codigo_do_artigo.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            codigo_do_artigo.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComCodigo(No):
    """O no falso da `pontos_na_conversa`, com o codigo no COM e um Vendedor que o encontra."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada"), antes: str | None = None) -> None:
        super().__init__(defeito, flags)
        self.codigos: dict[str, str | None] = {"stg-cabo": antes, "stg-carregador": None}

    def com(self, _servico, _codigo, entrada):
        corpo = json.loads(entrada)["corpo"]
        sku = corpo["sku"]
        if "codigo_barras" in corpo:
            novo = corpo["codigo_barras"]
            if novo in [c for s, c in self.codigos.items() if s != sku and c] and self.defeito != "repetido":
                return mock.Mock(stdout=json.dumps({"http": 503 if self.defeito == "em baixo" else 400, "corpo": {}}), returncode=0)
            self.codigos[sku] = novo
        valor = {"versao": "1", "codigoBarras": self.codigos[sku], "precoTipo": "fixo", "precoMinor": "250000"}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def receber(self, _contacto, mensagem) -> None:
        pedido = mensagem["text"]["body"]
        self.texto, self.opcoes = "Cabo USB tipo C: 2 500 Kz", []
        if pedido.startswith("quero 2"):
            self.texto = "Total: " + ("2 500 Kz" if self.defeito == "uma so" else "5 000 Kz")
            self.opcoes = ["confirm:c1"]
        elif pedido == CODIGO:
            if self.defeito == "mostra o codigo":
                self.texto += " " + CODIGO
        elif pedido == "ref. STGCABO":
            if self.defeito == "hifen":
                self.texto = "Não encontrei."
        elif self.defeito != "qualquer codigo":
            self.texto = "Não encontrei."

    def correr(self) -> bool:
        partes = codigo_do_artigo.MEDICAO + "\n\nmedir_os_pontos_na_conversa = medir_o_codigo\n"
        partes += "flag_do_pod = lambda *_: '1'\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_o_codigo(self) -> None:
        for posto, antes in ((None, None), ("4006381333931", "4006381333931"), (CODIGO, None)):
            with self.subTest(posto=posto):
                no = NoComCodigo(antes=posto)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((no.codigos["stg-cabo"], no.feitas, len(no.clientes)), (antes, [], 1))

    def test_cada_defeito_reprova_no_seu_passo_e_o_codigo_repoe_se(self) -> None:
        for defeito, passo in (("repetido", "um codigo, um artigo"), ("em baixo", "um codigo, um artigo"),
                               ("mostra o codigo", "o codigo de barras: o texto"),
                               ("hifen", "a referencia sem o hifen"), ("qualquer codigo", "um codigo que ninguem tem"),
                               ("uma so", "comprar pelo codigo")):
            with self.subTest(defeito):
                no = NoComCodigo(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(set(no.codigos.values()), {None})

    def test_sem_a_flag_num_pod_nao_escreve_nada(self) -> None:
        no = NoComCodigo(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual((no.nascidos, no.codigos["stg-cabo"]), (0, None))


if __name__ == "__main__":
    unittest.main()
