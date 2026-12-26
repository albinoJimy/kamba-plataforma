"""A ajuda na pesquisa em `staging` (KAM-387): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import ajuda_na_pesquisa, aplicar, conversa, jornada, pontos_na_conversa
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
COLEGA = "falar_com_humano"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = ajuda_na_pesquisa.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_a_ajuda()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                ajuda_na_pesquisa.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            ajuda_na_pesquisa.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComAjuda(No):
    """O no falso da `pontos_na_conversa`, com o stock no COM e um Vendedor que ajuda."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada"), reservadas=()) -> None:
        super().__init__(defeito, flags)
        self.stock = {sku: 9 for sku, _, _ in self.artigos()}
        self.reservadas = reservadas

    @staticmethod
    def artigos():
        return (("stg-auriculares", "auriculares", "Auriculares com fio"), ("stg-carregador", "carregador", "Carregador de parede"),
                ("stg-cabo", "cabo", "Cabo USB tipo C"))

    def com(self, _servico, _codigo, entrada):
        corpo = json.loads(entrada)["corpo"]
        if "stock" in corpo:
            self.stock[corpo["sku"]] = corpo["stock"]
        valor = {"versao": "1", "stockQuantidade": self.stock[corpo["sku"]], "stockReservada": int(corpo["sku"] in self.reservadas)}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def receber(self, _contacto, mensagem) -> None:
        if mensagem["type"] != "text":
            toque = mensagem["interactive"]
            ident = toque[toque["type"]]["id"]
            if ident.startswith("cat:"):
                self.texto, self.opcoes = "Encontrei estes produtos: Cabo USB tipo C", ["opt:stg-cabo", "opt:stg-carregador"]
            elif ident == "menu:procurar":
                self.texto, self.opcoes = "Escreva o nome, a marca, a referência ou uma descrição.", []
            else:
                self.texto, self.opcoes = "Película mate: 1 000 Kz", ["art:comprar:x"]
            return
        pedido = mensagem["text"]["body"]
        if "bicicleta" in pedido:
            self.texto = "Escreva-o de outra maneira, ou escolha uma categoria da lista."
            self.opcoes = ["cat:electronica", COLEGA]
            if self.defeito == "colega primeiro":
                self.opcoes.reverse()
        elif "ref." in pedido:
            self.texto, self.opcoes = "Cabo USB tipo C: 2 500 Kz", []
        else:
            sku, _, nome = next(a for a in self.artigos() if a[1] in pedido.lower())
            self.texto = f"{nome}: sem stock. Da mesma categoria, a loja tem: Película mate: 1 000 Kz"
            self.opcoes = ["opt:stg-pelicula-mate", COLEGA]
            if self.defeito == "oferece o esgotado":
                self.opcoes.insert(0, f"opt:{sku}")
            if self.defeito == "diz quantas":
                self.texto += ", 4 unidades"
            if self.defeito == "confirma" and "comprar" in pedido:
                self.opcoes = ["confirm:c1"]

    def correr(self) -> bool:
        partes = ajuda_na_pesquisa.MEDICAO + "\n\nmedir_os_pontos_na_conversa = medir_a_ajuda\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_o_stock(self) -> None:
        for reservadas in ((), ("stg-auriculares",)):
            with self.subTest(reservadas=reservadas):
                no = NoComAjuda(reservadas=reservadas)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((set(no.stock.values()), no.feitas, len(no.clientes)), ({9}, [], 2))

    def test_cada_defeito_reprova_no_seu_passo_e_o_stock_repoe_se(self) -> None:
        for defeito, passo in (("colega primeiro", "as categorias da loja"), ("oferece o esgotado", "as alternativas"),
                               ("diz quantas", "as alternativas: o texto"), ("confirma", "as alternativas numa compra")):
            with self.subTest(defeito):
                no = NoComAjuda(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(set(no.stock.values()), {9})

    def test_sem_a_flag_num_pod_ou_so_com_reservas_nao_mexe_no_stock(self) -> None:
        no = NoComAjuda(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual(no.nascidos, 0)
        no = NoComAjuda(reservadas=tuple(a[0] for a in NoComAjuda.artigos()))
        self.assertFalse(no.correr())
        self.assertNotIn("o dono poe a zero", no.emitidos)


if __name__ == "__main__":
    unittest.main()
