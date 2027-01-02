"""A saida e a entrega em `staging` (KAM-408): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import contextlib
import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, saida_e_entrega

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DIAS = [f"dia:PED1:2026-12-{d}:{p}" for d in (26, 27, 28) for p in ("manha", "tarde")]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = saida_e_entrega.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_saida()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                saida_e_entrega.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            saida_e_entrega.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso ao nivel das pecas que a medicao reusa, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.encomendas = {n: {"estado": "aguarda_pagamento", "preparacao": "", "entrega": "", "versao": 0, "dia": "",
                               "resposta": ["", ""]}
                           for n in ("PED1", "PED2", "PED3")}
        self.com_encomenda: set[str] = set()
        self.avisos: list[str] = []
        self.venda = "atendimento_inicial"
        self.repostas = self.desligadas = 0

    def com(self, rota, **corpo):
        if rota.endswith("pickup-points"):
            return {"pontos": [{}]}
        if rota.endswith("update-store-setting"):
            return {}
        if rota.endswith("order-address"):
            return {} if self.defeito == "a morada nao chega" else {"referencia": "Rua x, casa azul"}
        e, entrega = self.encomendas[corpo["order_id"]], corpo["entrega"]
        assert corpo["expected_version"] == e["versao"], corpo
        if e["preparacao"] != "pronta" and self.defeito != "sai por preparar":
            return {"feito": False, "motivo": "ainda_nao_pronta"}
        e.update(entrega=entrega, versao=e["versao"] + 1)
        if e["estado"] in ("paga", "em_entrega"):
            e["estado"] = "em_entrega" if entrega == "em_transito" else "entregue"
        if self.defeito != "cliente sem aviso":
            self.avisos.append(entrega)
        return {"feito": True}

    def escrever(self, _cliente, texto):
        if texto == "ja paguei":
            self.venda = "pagamento_em_verificacao"
        dito = "Quer cancelar?" if self.defeito == "cancela-se a caminho" else "O pedido PED1 já saiu para entrega."
        return {"texto": dito if texto == "cancelar" else "", "id": "r",
                "opcoes": {"colega": "falar_com_humano", "sim": "confirm:c1"}}

    def tocar(self, _cliente, ident, _tipo="button_reply"):
        if ident.startswith("recebi:sim:"):
            if self.defeito != "a resposta perde-se":
                resposta = self.encomendas[ident.rsplit(":", 1)[1]]["resposta"]
                resposta[:] = ["true", resposta[1] + "." if self.defeito == "repetir escreve outra vez" else "10:00"]
            return {"texto": "Ficou registado que recebeu o seu pedido.", "opcoes": {}, "id": "r"}
        e = self.encomendas["PED1"]
        if ident.startswith("dia:"):
            if e["dia"] and self.defeito != "o segundo toque muda":
                return {"texto": "Já tinha escolhido outro dia.", "opcoes": {}, "id": "r"}
            e["dia"] = "" if self.defeito == "o dia perde-se" else ident.split(":", 2)[2]
        return {"texto": "Fica combinado. Pedido: PED1", "id": "r", "opcoes": {
            "a": "confirm:c1", "b": "meio:numerario_loja:c1", "c": "meio:numerario_entrega:c1",
            "d": "meio:transferencia:c1"}}

    def sql(self, texto):
        if "q:dias" in texto:
            dias = DIAS[:2] if self.defeito == "faltam dias" else DIAS
            return [[json.dumps([{"id": i} for i in (*dias, "falar_com_humano")])]]
        e = next(e for n, e in self.encomendas.items() if f"'{n}'" in texto)
        if "q:a_taxa" in texto:
            return [["entrega", "150000", "150000" if self.defeito == "a taxa perde-se" else "300000"]]
        if "q:resposta" in texto:
            return [list(e["resposta"])]
        return [[e["estado"], e["entrega"], str(e["versao"]), e["dia"]]]

    def estado(self, _texto):
        """A `platform.estado_da_venda` da segunda compra: o turno diz ate se pagar, e depois a encomenda."""
        e = self.encomendas["PED2"]
        if self.defeito == "a preparacao nao se ve" and e["estado"] == "paga":
            return "pagamento_confirmado"
        if e["estado"] == "entregue":
            return "venda_concluida"
        if e["estado"] == "paga":
            return "expedicao_ou_levantamento" if e["preparacao"] == "pronta" else "preparacao_da_encomenda"
        return self.venda

    def dinheiro(self, *_):
        if self.defeito != "o dinheiro nao fecha":
            self.encomendas["PED1"]["estado"] = "entregue"
        return [["paga", "confirma", ""]]

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self):
                self.contacto = f"c{len(no.clientes) + 1}"
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

        def exigir(passo, ok, _porque="", **_):
            no.emitidos[passo] = bool(ok)
            if not ok:
                raise Falhou(passo)

        def encomenda_de(cliente, _meio):
            no.com_encomenda.add(cliente.contacto)
            # Pelos nomes do guiao, que e onde a medicao poe a nota: o `encomenda_de` verdadeiro fala por eles.
            no.venda = "revisao_da_encomenda"
            espaco["escrever"](cliente, "quero comprar carregador")
            no.venda = "pagamento_pendente"
            espaco["tocar_no_id"](cliente, "confirm:c1")
            return "PED2", "PED2"

        def a_ultima(cliente):
            no.com_encomenda.add(cliente.contacto)
            numero = "PED3" if cliente.contacto == "c3" else "PED1"
            return [numero, numero, "", "cobranca", "emitida", 300000, 1]

        def saida_com(_cliente, _trecho, _desde):
            no.avisos.pop()
            return ["O seu pedido está a caminho. PED3" + (" Valor a pagar: 3 000 Kz" if no.defeito == "pede outra vez" else "")]

        def confirmar(cliente):
            no.encomendas["PED3" if cliente.contacto == "c3" else "PED2"]["estado"] = "paga"

        def dar(_rotulo, encomenda, para):
            no.encomendas[encomenda]["preparacao"] = para

        def avisado(rotulo, *_):
            exigir(rotulo, no.avisos and no.avisos.pop())

        def repor(_antes):
            no.repostas += 1

        def desligar():
            no.desligadas += 1

        espaco = {
            "json": json, "sql": self.sql, "um": self.estado, "no_com": self.com, "exigir": exigir, "Cliente": Cliente, "clientes": self.clientes,
            "escrever": self.escrever, "tocar_no_id": self.tocar, "pedir_o_carregador": lambda _c: {},
            "ids_de": lambda r, p: [i for i in r["opcoes"].values() if i.startswith(p)], "a_ultima": a_ultima,
            "como_esta": lambda e: (self.encomendas[e]["estado"], self.encomendas[e]["preparacao"], 0), "dar": dar,
            "esperar": lambda f, _s: f(), "agora": lambda: "2026-12-25", "avisado": avisado, "encomenda_de": encomenda_de,
            "confirmar_como_o_dono": confirmar, "saida_com": saida_com,
            "confirmar_o_dinheiro": self.dinheiro, "kz": str, "flag_do_pod": lambda *_: self.flag, "RUA": "x", "MUNICIPIO": "m",
            "ZONAS": {"norte": ("Bairro", 1)}, "as_nossas": lambda: {"norte": {"id": "z", "precoMinor": 150000}}, "gravar_zona": lambda *_, **__: None,
            "definicoes": lambda: {c: {"versao": 0} for c in (
                "pagamento.numerario_loja", "pagamento.numerario_entrega", "encomendas.conferencia",
                "entregas.periodo_manha", "entregas.periodo_tarde")},
            "a_repor": contextlib.nullcontext, "desligar": desligar, "repor_as_definicoes": repor,
            "encomendas": lambda c: int(c.contacto in self.com_encomenda), "emitir": lambda *_, **__: None,
        }
        exec(saida_e_entrega.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_a_saida"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_a_loja_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual([(e["estado"], e["entrega"]) for e in no.encomendas.values()], [("entregue", "entregue")] * 3)
        self.assertEqual((no.clientes, no.repostas, no.desligadas), ([], 1, 1))

    def test_cada_defeito_reprova_no_passo_dele_e_repoe_a_loja(self) -> None:
        for passo, defeito in (
            ("por preparar nao sai", "sai por preparar"),
            ("o aviso de levantada", "cliente sem aviso"),
            ("o cliente diz que recebeu", "a resposta perde-se"),
            ("repetir nao muda a hora", "repetir escreve outra vez"),
            ("a caminho nao se cancela", "cancela-se a caminho"),
            ("os dias a escolher", "faltam dias"),
            ("fica combinado", "o dia perde-se"),
            ("o segundo toque", "o segundo toque muda"),
            ("o dinheiro fecha a encomenda", "o dinheiro nao fecha"),
            ("a taxa entra no que se paga", "a taxa perde-se"),
            ("o dono le a morada da paga", "a morada nao chega"),
            ("vai a caminho, sem nada a pagar", "pede outra vez"),
            ("a sequencia dos estados da venda", "a preparacao nao se ve"),
        ):
            with self.subTest(passo):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual((no.repostas, no.desligadas), (1, 1))

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.com_encomenda, set())


if __name__ == "__main__":
    unittest.main()
