"""A medicao do motivo de uma passagem recuperada (KAM-476): o guiao compila, repoe tudo, e morde."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, passagem_com_motivo as pcm

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_compila_e_corre_com_o_dono_desviado(self) -> None:
        texto = pcm.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertIn("    with dono_desviado():\n        medir_o_motivo()\n", texto)
        self.assertNotIn("ESPEC_REABERTURA", texto)

    def test_o_g2_que_mudou_recusa(self) -> None:
        with mock.patch.object(conversa, "ANCORA", "nao esta la"), self.assertRaises(aplicar.Recusado):
            pcm.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            pcm.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso, com um defeito de cada vez."""

    def __init__(self, defeito: str = "") -> None:
        self.defeito, self.replicas, self.repostas = defeito, 1, 0
        self.passagens: dict[str, list[str]] = {}
        self.registo = ""
        self.emitidos: dict[str, bool] = {}

    def escalar(self, quantas: int) -> None:
        self.replicas = quantas
        if quantas != 1:
            return
        for contacto, linha in self.passagens.items():
            self.passagens[contacto] = ["degraded", "t", "t" if self.defeito == "o texto fica" else "f",
                                        "2" if self.defeito == "dois avisos" else "1"]
            falso = contacto == "c2" and self.defeito != "o que ja nao e verdade sai"
            if falso or self.defeito == "vai sempre o generico":
                self.registo += "texto_da_passagem_ja_nao_vale\n"

    def no_com(self, caminho: str, **corpo):
        if caminho.endswith("report-missing-item"):
            contacto = "c" + corpo["order_id"]
            self.passagens[contacto] = ["degraded", "f", "f" if self.defeito == "o texto perde-se" else "t", "0"]
            return {"feito": True, "faltaId": contacto}
        return {"feito": True}

    def correr(self) -> bool:
        no = self
        clientes: list = []

        class Cliente:
            def __init__(self) -> None:
                clientes.append(self)
                self.contacto = f"c{len(clientes)}"

            def consentir(self, _texto):
                pass

        def exigir(rotulo, ok, motivo, **_):
            self.emitidos[rotulo] = bool(ok)
            if not ok:
                raise Falhou(motivo)

        espaco = {
            "ESPACO": "e", "ARTIGO": "a", "hora": lambda: "agora", "Falhou": Falhou, "Cliente": Cliente, "clientes": clientes,
            "exigir": exigir, "no_com": self.no_com, "esperar": lambda condicao, _s=0: condicao(),
            "sql": lambda texto: [no.passagens[c] for c in no.passagens if f"'{c}'" in texto],
            "definicoes": lambda: {c: {"versao": 0} for c in pcm_definicoes()}, "dar": lambda *_: None,
            "encomenda_de": lambda c, _meio: (c.contacto[1:], "N"), "encomendas": lambda _c: 1,
            "repor_as_definicoes": lambda _a: setattr(no, "repostas", no.repostas + 1),
            "replicas": self.escalar, "prontas": lambda: "0||" if no.replicas == 0 else "1|1|1",
            "pods_de": lambda _s: ["p"], "kubectl": lambda *_, **__: mock.Mock(returncode=0, stdout=no.registo),
            "emitir": lambda passo, ok, **_: no.emitidos.__setitem__(passo, ok),
        }
        exec(jornada.A_REPOR + pcm.MEDICAO.replace("ESPEC_REABERTURA", "1"), espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_o_motivo"]()
        except Falhou:
            return False
        self.restam = len(clientes)
        return True


def pcm_definicoes() -> dict[str, bool]:
    espaco: dict = {}
    exec(pcm.MEDICAO, espaco)  # noqa: S102 - idem
    return espaco["DEFINICOES"]


class TestMedicao(unittest.TestCase):
    def test_passa_e_repoe(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.replicas, no.repostas, no.restam), (1, 1, 0))

    def test_morde_e_repoe_na_mesma(self) -> None:
        for defeito in ("o texto perde-se", "o texto fica", "dois avisos", "o que ja nao e verdade sai", "vai sempre o generico"):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertEqual((no.replicas, no.repostas), (1, 1))


if __name__ == "__main__":
    unittest.main()
