"""Os filtros da pesquisa em `staging` (KAM-386): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, ficha, filtros, jornada, pontos_na_conversa
from k3s_staging.tests.test_ficha import DA_LOJA, VAZIA, NoComFicha
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = filtros.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_filtros()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                filtros.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            filtros.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComFiltros(NoComFicha):
    """O no falso da `ficha`, com o indice e um Vendedor que filtra."""

    def sql(self, texto):
        if "q:indice" in texto:
            chegou = self.ficha != VAZIA and self.defeito != "indice parado"
            return [["cor:branco,material:plastico" if chegou else ""]]
        return super().sql(texto)

    def receber(self, _contacto, mensagem) -> None:
        pedido = mensagem["text"]["body"]
        self.texto, self.opcoes = "Carregador de parede: 6 000 Kz", []
        if "2 mil" in pedido and self.defeito != "sem aviso":
            self.texto = "Não encontrei nada dentro desse preço. O mais parecido que a loja tem: " + self.texto
        elif "películas" in pedido:
            self.texto = "Não encontrei nada com tudo o que pediu. O mais parecido que a loja tem: Película mate"
        elif "10 mil" in pedido and self.defeito == "nao filtra":
            self.texto += " Cabo USB tipo C: 2 500 Kz"

    def correr(self) -> bool:
        partes = (f"SKU = {ficha.SKU!r}\nDETALHES = {ficha.DETALHES!r}\n" + ficha.MEDICAO + filtros.MEDICAO
                  + "\n\nflag_do_pod = lambda *_: 'ligada'\nmedir_os_pontos_na_conversa = medir_os_filtros\n")
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return No.correr(self)


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_a_ficha_da_loja(self) -> None:
        for antes in (VAZIA, DA_LOJA):
            with self.subTest(antes=antes):
                no = NoComFiltros(antes=antes)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((no.ficha, no.feitas, len(no.clientes)), (antes, [], 4))

    def test_cada_defeito_reprova_no_seu_passo_e_a_ficha_repoe_se(self) -> None:
        for defeito, passo in (("indice parado", "a ficha no indice"), ("nao filtra", "cabe no preco"),
                               ("sem aviso", "fora do preco")):
            with self.subTest(defeito):
                no = NoComFiltros(defeito, antes=DA_LOJA)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(no.ficha, DA_LOJA)

    def test_sem_a_flag_num_pod_nao_comeca(self) -> None:
        no = NoComFiltros(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual((no.nascidos, no.versao), (0, 1))


if __name__ == "__main__":
    unittest.main()
