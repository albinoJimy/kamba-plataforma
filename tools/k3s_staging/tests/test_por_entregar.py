"""O limite do que esta por entregar em `staging` (KAM-676): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import contextlib
import json
import re
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, por_entregar

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
TOTAL, TECTO, JA_PRESO = 250_000, "5000000", 7_000_000


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = por_entregar.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_por_entregar()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            por_entregar.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            por_entregar.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: uma loja com encomendas antigas por entregar, e um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1", disputas: int = 0) -> None:
        self.defeito, self.flag, self.disputas = defeito, flag, disputas
        self.confianca, self.estado, self.recebeu = [TECTO, "NULL"], "nenhuma", None
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.stock, self.respondido, self.repostas = 9, False, 0

    @property
    def preso(self) -> int:
        d = self.defeito
        conta = {"paga": d != "nao conta o pago", "entregue": not (self.recebeu is None and d == "o silencio liberta"),
                 "reembolso_pendente": d != "liberta antes de devolver", "reembolsada": d == "nunca liberta"}
        return JA_PRESO + TOTAL * conta.get(self.estado, False)

    def com(self, rota: str, **corpo):
        nome = rota.removeprefix("/internal/")
        if nome == "channel-view":
            if self.confianca[1] == "NULL":
                return {"porEntregar": None}
            return {"porEntregar": {
                "limiteMinor": self.confianca[1], "presoMinor": str(self.preso), "porPagarMinor": "0", "parada": self.defeito == "parada",
                "naoRecebidas": ["PED1"] if self.recebeu is False and self.estado == "entregue" and self.defeito != "lista vazia" else []}}
        if nome == "propose-cart":
            return {"cart_id": "c", "total_minor": str(TOTAL)}
        if nome == "create-order":
            self.estado = "aguarda_pagamento"
            return {"orderId": "e"}
        if nome == "confirm-receipt":
            self.recebeu = corpo["recebeu"]
            return {"feito": True}
        if nome == "refund-undelivered":
            if self.recebeu is None:
                return {"feito": False, "motivo": "nao_se_queixou"}
            self.estado = "reembolso_pendente"
            return {"feito": True}
        return {"stockQuantidade": self.stock, "versao": 0}

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        cabe = self.defeito == ("propoe na mesma" if pedido["rota"].endswith("propose-cart") else "cria na mesma")
        r = {"http": 200, "corpo": {}} if cabe else {"http": 429, "corpo": {"erro": "LIMIT_EXCEEDED"}}
        return mock.Mock(stdout=json.dumps(r), returncode=0)

    def sql(self, texto: str):
        if "q:confianca" in texto:
            return [list(self.confianca)]
        if "q:limitar" in texto:
            self.confianca = list(re.search(r"minor = (\S+), por_entregar_max_minor = (\S+) ", texto).groups())
        if "q:queixa" in texto:
            return [] if self.defeito == "sem caso" else [["k", "em_triagem_automatica"]]
        if "q:responder" in texto:
            self.respondido = self.defeito != "a consola recusa"
            return [["entrega_por_provar" if self.respondido else "caso_mudou"]]
        return []

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c1"

            def __init__(self):
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

        def exigir(passo, ok, _porque="", **_):
            no.emitidos[passo] = bool(ok)
            if not ok:
                raise Falhou(passo)

        def passar_a(estado):
            no.estado = estado

        def entregar(*_, **__):
            no.estado = "entregue"
            # O recalculo que a entrega dispara, com a flag desligada.
            if no.defeito != "nao recalcula":
                no.confianca = [TECTO, "NULL"]

        def repor(*_):
            no.repostas += 1

        espaco = {
            "json": json, "TENANT": "t", "TRACO": "abc", "NODE_COM": "n", "Falhou": Falhou, "Cliente": Cliente, "clientes": self.clientes,
            "sql": self.sql, "um": lambda q: str(no.disputas) if "q:disputas" in q else "PED1", "no_pod": self.no_pod, "no_com": self.com,
            "no_com_como": lambda _tipo, rota, **c: no.com(rota, **c), "exigir": exigir, "esperar": lambda f, _s=0: f(),
            "exigir_estado": lambda rotulo, _e, estado: exigir(rotulo, no.estado == estado), "pagar_pelo_pay": lambda _e: passar_a("paga"),
            "como_esta": lambda _e: (no.estado, "em_preparacao", 1), "ate_pronta": lambda _e: None,
            "marcada": entregar, "caso_novo": lambda *_: "r", "devolver": lambda *_: passar_a("reembolsada"),
            "flag_do_pod": lambda *_: self.flag, "oferta": lambda _s: {"stockQuantidade": self.stock}, "repor": repor,
            "definicoes": lambda: {"encomendas.conferencia": {"versao": 0}}, "repor_as_definicoes": repor,
            "a_repor": contextlib.nullcontext, "emitir": lambda *_, **__: None,
        }
        exec(por_entregar.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_o_por_entregar"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_a_loja_e_nao_deixa_o_contacto_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((no.clientes, no.repostas, no.confianca, no.respondido), ([], 2, [TECTO, "NULL"], True))

    def test_cada_defeito_reprova_no_passo_dele_e_repoe_a_loja(self) -> None:
        for passo, defeito in (
            ("a loja nao esta parada", "parada"),
            ("outra ja nao se propoe", "propoe na mesma"),
            ("nem se cria a que ja estava proposta", "cria na mesma"),
            ("o que esta pago conta", "nao conta o pago"),
            ("o recalculo da entrega passou", "nao recalcula"),
            ("entregue e sem resposta continua a contar", "o silencio liberta"),
            ("o nao recebi prende o dinheiro", "lista vazia"),
            ("a KAMBA ve o caso", "sem caso"),
            ("ate devolver continua a contar", "liberta antes de devolver"),
            ("devolvido, deixa de contar", "nunca liberta"),
            ("a KAMBA responde ao caso", "a consola recusa"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual((no.confianca, no.repostas), ([TECTO, "NULL"], 2))

    def test_sem_a_flag_ou_com_uma_disputa_recente_nao_mexe_na_loja(self) -> None:
        for no in (No(flag=""), No(disputas=1)):
            self.assertFalse(no.correr())
            self.assertEqual((no.estado, no.confianca, no.clientes), ("nenhuma", [TECTO, "NULL"], []))


if __name__ == "__main__":
    unittest.main()
