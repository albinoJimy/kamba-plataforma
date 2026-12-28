"""A pesquisa por descricao em `staging` (KAM-415): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, pesquisa_por_descricao, pontos_na_conversa
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = pesquisa_por_descricao.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_descricao()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                pesquisa_por_descricao.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            pesquisa_por_descricao.comando(
                mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoQueDescreve(No):
    def receber(self, _contacto, mensagem) -> None:
        pedido = mensagem["text"]["body"]
        self.opcoes = []
        if "aspirar" in pedido:
            self.texto = "Cabo USB tipo C: 2 500 Kz" if self.defeito == "mostra outra coisa" else "Não encontrei."
        elif "cabo" in pedido:
            self.texto = "Cabo USB tipo C: 2 500 Kz"
        elif self.defeito == "nao chega" and "algo" in pedido:
            self.texto = "Só posso ajudar com os produtos da loja."
        else:
            self.texto = "Auriculares com fio: 3 000 Kz"
            if self.defeito != "sem a frase":
                self.texto = "Pelo que escreveu, pode ser isto:\n" + self.texto
            if self.defeito == "compra" and "comprar" in pedido:
                self.opcoes = ["confirm:c1"]

    def correr(self) -> bool:
        partes = pesquisa_por_descricao.MEDICAO + "\n\nmedir_os_pontos_na_conversa = medir_a_descricao\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo(self) -> None:
        no = NoQueDescreve(flags=("ligada", "ligada"))
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(len(no.clientes), 5)

    def test_cada_defeito_reprova_no_seu_passo(self) -> None:
        for defeito, passo in (("sem a frase", "o outro nome"), ("nao chega", "o uso"),
                               ("mostra outra coisa", "o que a loja nao tem"), ("compra", "nada no carrinho")):
            with self.subTest(defeito):
                no = NoQueDescreve(defeito, ("ligada", "ligada"))
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_sem_a_flag_num_pod_nao_pergunta_nada(self) -> None:
        no = NoQueDescreve(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual(no.nascidos, 0)


if __name__ == "__main__":
    unittest.main()
