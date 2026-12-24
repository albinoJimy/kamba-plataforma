"""A passagem que falhou, com o Chatwoot em baixo (KAM-459): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, passagem_falhada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = passagem_falhada.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertNotIn("ESPEC_REABERTURA", texto)
        self.assertIn("    medir_a_passagem_falhada()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                passagem_falhada.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            passagem_falhada.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O Chatwoot, as passagens e o modo. `cancela` e a correccao do KAM-459."""

    def __init__(self, *, cancela=True) -> None:
        self.cancela = cancela
        self.replicas, self.modo = 1, "bot"
        self.passagens: list[list] = []
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *args, **_):
        if args[2] == "scale":
            self.replicas = int(args[-1].split("=")[1])
            if self.replicas and self.modo == "pausada":
                for p in [p for p in self.passagens if p[1] == "degraded"][-1:]:
                    p[2:] = ["t", "1"]
                    self.modo = "humano"
        return mock.Mock(returncode=0, stdout="1|1|1" if self.replicas else "0||")

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c"

            def consentir(self, _texto):
                pass

            def escrever(self, _texto):
                no.passagens.append(["h%d" % len(no.passagens), "degraded", "f", "0"])
                no.modo = "pausada"

            def tocar(self, _botao):
                no.modo = "bot"
                for p in no.passagens:
                    p[1] = "cancelled" if no.cancela else p[1]

            def modo(self):
                return no.modo

            def exigir_modo(self, rotulo, esperado):
                if no.modo != esperado:
                    raise Falhou(rotulo)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"ESPACO": "e", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl,
                  "sql": lambda _t: [list(p) for p in no.passagens], "esperar": lambda condicao, _s=0: condicao(),
                  "time": mock.Mock(), "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        medicao = passagem_falhada.MEDICAO.replace("ESPEC_REABERTURA", "1")
        exec(jornada.A_REPOR + medicao, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_a_passagem_falhada"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_passa_e_repoe_o_chatwoot(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(no.replicas, 1)

    def test_a_passagem_por_fechar_reprova_e_o_chatwoot_volta(self) -> None:
        no = No(cancela=False)
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["o Continuar fecha a passagem"])
        self.assertEqual(no.replicas, 1)

    def test_um_aviso_a_mais_reprova(self) -> None:
        no = No()
        original = no.kubectl

        def com_aviso_a_mais(*args, **resto):
            r = original(*args, **resto)
            if no.modo == "humano":
                no.passagens[0][3] = "1"
            return r

        no.kubectl = com_aviso_a_mais
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["so a segunda se reabre"])


if __name__ == "__main__":
    unittest.main()
