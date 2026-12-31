"""A conversa do Vendedor em `staging` (KAM-363, KAM-364): o guiao montado sobre o do G2, e o veredicto do LLM."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_conversa_e_compila(self) -> None:
        texto = conversa.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    conversa_do_vendedor()\n", texto)
        self.assertLess(texto.index("def conversa_do_vendedor"), texto.index(conversa.ANCORA))
        # A limpeza do G2 continua no fim.
        self.assertIn("limpeza = limpar()", texto)

    def test_o_g2_fica_igual(self) -> None:
        self.assertIn(conversa.LACO_DO_G2, jornada.guiao("staging", ["k"], CONFIGURACAO))

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                conversa.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        opcoes = mock.Mock(ambiente="prod", ssh="x", chave="y")
        with self.assertRaises(aplicar.Recusado):
            conversa.comando(mock.Mock(), opcoes, transporte=["nada"])


class Falhou(Exception):
    pass


class TestVeredicto(unittest.TestCase):
    """A `conversa_do_vendedor` com o no falso: as respostas certas, e o LLM decide o ultimo caso."""

    def correr(self, linhas_do_llm: list[tuple], passagens: tuple = ()) -> list[tuple]:
        emitidos: list[tuple] = []
        resposta = ["r1", "t", "t", "f", "f", "f", "f", "t", "0"]

        class Cliente:
            contacto = "c"
            escritas = ["t0"]

            def consentir(self, _texto: str) -> None:
                pass

            def escrever(self, _texto: str) -> None:
                self.escritas.append("t")

            def exigir_saida(self, _rotulo: str) -> None:
                pass

        def sql(texto: str) -> list:
            if "/*q:passagem*/" in texto:
                return list(passagens)
            return linhas_do_llm if "/*q:llm*/" in texto else [resposta]

        espaco = {
            "um": lambda _t: "agora", "sql": sql, "esperar": lambda f, _s: f(), "Cliente": Cliente,
            "emitir": lambda passo, ok, **_: emitidos.append((passo, ok)), "Falhou": Falhou, "TENANT": "t",
            "time": mock.Mock(),
        }
        exec(conversa.CONVERSA, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["conversa_do_vendedor"]()
        except Falhou:
            pass
        return emitidos

    def test_linhas_ok_do_router_passam(self) -> None:
        emitidos = self.correr([("guard_in", "ok", "m", "3", "1", "1", "0"), ("classify", "ok", "m", "1", "1", "1", "0")])
        self.assertEqual(emitidos[-1], ("dat.llm_call_log (router)", True))

    def test_uma_compra_que_passou_a_uma_pessoa_falha(self) -> None:
        linhas = [("guard_in", "ok", "m", "3", "1", "1", "0")]
        self.assertIn(("uma compra corrente nao passa a uma pessoa", False), self.correr(linhas, (("perigo",),)))
        self.assertIn(("uma compra corrente nao passa a uma pessoa", True), self.correr(linhas))

    def test_um_destino_negado_falha_o_caso_do_llm(self) -> None:
        emitidos = self.correr([("guard_in", "destino_negado", "m", "3", "0", "0", "0")])
        self.assertEqual(emitidos[-1], ("dat.llm_call_log (router)", False))

    def test_sem_chamadas_ao_router_falha(self) -> None:
        self.assertEqual(self.correr([])[-1], ("dat.llm_call_log (router)", False))


if __name__ == "__main__":
    unittest.main()
