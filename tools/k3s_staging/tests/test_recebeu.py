"""O «Nao recebi» em `staging` (KAM-675): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import contextlib
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, recebeu, saida_e_entrega

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = recebeu.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_recebeu()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            recebeu.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            recebeu.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.encomenda = {"estado": "aguarda_pagamento", "entrega": "", "versao": 0}
        self.resposta = ["", ""]
        self.motivos: list[str] = []
        self.modo, self.comprou, self.repostas = "bot", False, 0

    def com(self, rota, **corpo):
        if rota.endswith("transition"):
            self.encomenda.update(entrega=corpo["entrega"], versao=self.encomenda["versao"] + 1)
            if corpo["entrega"] == "entregue" and self.defeito == "conta sem o cliente falar":
                self.resposta = ["true", "10:00"]
            if corpo["entrega"] == "falhada" and self.defeito != "a resposta sobrevive":
                self.resposta = ["", ""]
        return {"feito": True}

    def sql(self, texto):
        if "q:passagem" in texto:
            return [[m] for m in self.motivos]
        if "q:desfeita" in texto:
            return [["" if self.defeito == "a loja apaga-a" else "false"]]
        if "q:resposta" in texto:
            return [list(self.resposta)]
        return [[self.encomenda["estado"], self.encomenda["entrega"], str(self.encomenda["versao"]), ""]]

    def enviar(self, mensagem) -> None:
        assert mensagem["interactive"]["button_reply"]["id"] == "recebi:nao:PED1"
        if self.defeito != "ninguem atende":
            self.motivos, self.modo = [
                "entrega_falhada" if self.defeito == "outro motivo" else "reclamacao_grave"], "humano"
        if self.defeito != "a resposta perde-se":
            self.resposta = ["false", "10:00"]
        if self.defeito == "a encomenda muda":
            self.encomenda["estado"] = "em_disputa"

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c1"

            def __init__(self):
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                no.enviar(mensagem)

            def exigir_saida(self, rotulo):
                exigir("saida: " + rotulo, True)

            def exigir_modo(self, rotulo, modo):
                exigir("modo: " + rotulo, no.modo == modo)

        def exigir(passo, ok, _porque="", **_):
            no.emitidos[passo] = bool(ok)
            if not ok:
                raise Falhou(passo)

        def repor(_antes):
            no.repostas += 1

        espaco = {
            "sql": self.sql, "no_com": self.com, "exigir": exigir, "Cliente": Cliente, "clientes": self.clientes,
            "esperar": lambda f, _s: f(), "agora": lambda: "2027-01-02", "avisado": lambda rotulo, *_: exigir(rotulo, True),
            "flag_do_pod": lambda *_: self.flag, "MUNICIPIO": "m", "ZONAS": {"norte": ("Bairro", 1)},
            "as_nossas": lambda: {"norte": {"id": "z"}}, "gravar_zona": lambda *_, **__: None,
            "definicoes": lambda: {c: {"versao": 0} for c in (
                "pagamento.numerario_loja", "pagamento.numerario_entrega", "encomendas.conferencia")},
            "a_repor": contextlib.nullcontext, "desligar": lambda: None, "repor_as_definicoes": repor,
            "encomendas": lambda _c: int(self.comprou), "emitir": lambda *_, **__: None,
        }

        def encomendar(_cliente, _norte):
            no.comprou = True
            return ["PED1", "PED1", "", "cobranca", "emitida", 300000, 1]

        exec(saida_e_entrega.MEDICAO + recebeu.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco.update(encomendar_para_entregar=encomendar, ate_pronta=lambda _e: None)
        try:
            espaco["medir_o_recebeu"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_a_loja_e_nao_deixa_o_contacto_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((no.clientes, no.repostas, no.encomenda["entrega"]), ([], 1, "falhada"))

    def test_cada_defeito_reprova_no_passo_dele_e_repoe_a_loja(self) -> None:
        for passo, defeito in (
            ("sem resposta nada fica escrito", "conta sem o cliente falar"),
            ("nao recebeu, e passa a uma pessoa", "ninguem atende"),
            ("nao recebeu, e passa a uma pessoa", "outro motivo"),
            ("nao recebeu, e fica escrito", "a resposta perde-se"),
            ("a encomenda nao muda", "a encomenda muda"),
            ("a resposta era da outra entrega", "a resposta sobrevive"),
            ("o que o cliente disse nao se apaga", "a loja apaga-a"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(no.repostas, 1)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertFalse(no.comprou)


if __name__ == "__main__":
    unittest.main()
