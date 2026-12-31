"""A preparacao da encomenda em `staging` (KAM-406): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
MORADA = "Rua de Ensaio, 1, Luanda"
SEGUINTE = {"": "em_preparacao", "em_preparacao": "em_conferencia", "em_conferencia": "pronta"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = preparacao.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_preparacao()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                preparacao.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            preparacao.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a loja de ensaio e uma encomenda por cliente, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.definicoes = {c: {"chave": c, "valor": False, "daLoja": False, "versao": 0} for c in preparacao_definicoes()}
        self.encomendas: dict[str, dict] = {}
        self.saidas: list[str] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def avisar(self, defeito: str, texto: str) -> None:
        if self.defeito != defeito:
            self.saidas.append(texto)

    def pagar(self, e: dict) -> None:
        e["estado"] = "paga"
        if not e["preparacao"] and self.defeito != "nao comeca":
            e.update(preparacao="em_preparacao", versao=1)
        elif self.defeito == "o pagamento volta atras":
            e.update(preparacao="em_preparacao", versao=e["versao"] + 1)

    def com(self, rota, **corpo):
        nome = rota.removeprefix("/internal/")
        if nome == "pickup-points":
            return {"pontos": [{"endereco": MORADA}]}
        if nome == "store-settings":
            return {"itens": [dict(d) for d in self.definicoes.values()] + [{"chave": "outra", "valor": 1}]}
        if nome == "update-store-setting":
            d = self.definicoes[corpo["chave"]]
            assert corpo["versao"] == d["versao"], corpo
            if self.defeito != "nao repoe" or d["versao"] == 0:
                d.update(valor=bool(corpo["valor"]), daLoja=corpo["valor"] is not None, versao=d["versao"] + 1)
            return d
        e = next(x for x in self.encomendas.values() if corpo.get("order_id") == x["id"] or corpo.get("falta_id") == x["falta"])
        if nome == "report-missing-item":
            e.update(falta="f-" + e["id"], resolucao=None)
            self.avisar("sem aviso da falta", f"falta isto: 1 x Carregador. Pedido: {e['numero']} Como prefere fazer?")
            return {"feito": True, "faltaId": e["falta"]}
        if nome == "resolve-missing-item":
            e["resolucao"] = "loja_resolveu"
            return {"feito": True}
        return self.transitar(e, corpo["preparacao"], corpo["expected_version"])

    def transitar(self, e, para, versao):
        assert versao == e["versao"], (versao, e)
        if e["meio"] != "numerario_loja" and e["estado"] != "paga" and self.defeito != "prepara por pagar":
            return {"feito": False, "motivo": "encomenda_nao_prepara"}
        if e["preparacao"] == "em_preparacao" and para == "pronta":
            return {"feito": False, "motivo": "conferencia_em_falta"}
        if para == "pronta" and e["resolucao"] != "loja_resolveu" and e["falta"] and self.defeito != "pronta com falta":
            return {"feito": False, "motivo": "artigo_em_falta"}
        assert SEGUINTE[e["preparacao"]] == para
        e.update(preparacao=para, versao=versao + 1)
        if para == "em_preparacao":
            self.avisar("sem aviso", f"O seu pedido está a ser preparado. Pedido: {e['numero']}")
        if para == "pronta":
            onde = "" if self.defeito == "sem morada" else f" Morada: {MORADA} Horário: 08:00"
            nota = " O pagamento faz-se em numerário, quando o for levantar." if e["estado"] != "paga" else ""
            self.saidas.append(f"O seu pedido está pronto para levantar. Pedido: {e['numero']}{onde}{nota}")
        return {"feito": True}

    def receber(self, contacto, mensagem) -> None:
        self.opcoes = []
        e = self.encomendas.get(contacto)
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "comprar" in dito:
                self.texto, self.opcoes = "Total: 3 000 Kz.", ["confirm:c1"]
            elif "minha encomenda" in dito:
                self.texto = f"Pedido {e['numero']}. O seu pedido está pronto para levantar. Morada: {MORADA}"
            return
        toque = mensagem["interactive"]
        prefixo, valor, *_ = [*toque[toque["type"]]["id"].split(":"), ""]
        if prefixo == "confirm":
            self.texto, self.opcoes = "Como quer pagar?", ["meio:transferencia:c1", "meio:numerario_loja:c1"]
        elif prefixo == "meio":
            n = len(self.encomendas) + 1
            self.encomendas[contacto] = {"id": f"e{n}", "numero": f"PED0000{n}", "meio": valor, "contacto": contacto,
                                         "estado": "aguarda_pagamento", "preparacao": "", "versao": 0, "falta": None,
                                         "resolucao": None}
        elif prefixo == "falta":
            e["resolucao"] = valor
            self.texto = f"O seu pedido de reembolso ficou registado, e é a loja que decide. Pedido: {e['numero']}"

    def sql(self, texto):
        por_id = {e["id"]: e for e in self.encomendas.values()}
        e = next((x for i, x in por_id.items() if f"'{i}'" in texto),
                 next((x for c, x in self.encomendas.items() if f"'{c}'" in texto), None))
        if "q:como_esta" in texto:
            return [[e["estado"], e["preparacao"], str(e["versao"])]]
        if "q:encomenda*/" in texto:
            return [[e["id"], e["numero"]]]
        if "q:meios" in texto:
            return [[e["numero"], e["meio"], "manual:emitida"]] if e else []
        if "q:falta" in texto:
            quem = "outro" if self.defeito == "toque sem autor" else "cliente:" + e["contacto"]
            return [[e["resolucao"], e["resolucao"], quem]]
        if "q:saidas" in texto:
            return [[s.encode().hex()] for s in self.saidas]
        if "q:confirmar" in texto:
            self.pagar(e)
            self.saidas.append(f"Recebemos o seu pagamento. Pedido: {e['numero']} Valor recebido: 3 000 Kz "
                               "O pedido está pago, e já está a ser preparado.")
            return [["confirma", ""]]
        if "q:pagar" in texto:
            self.pagar(e)
            return [["confirma", ""]]
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        if "q:relogio" in texto:
            self.saidas = []  # as saidas de antes ja nao contam
        if "q:encomendas" in texto:
            return "1" if any(f"'{c}'" in texto for c in self.encomendas) else "0"
        return "300000" if "q:total" in texto else "2026-12-24"

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self):
                self.escritas = []
                self.contacto = f"c{len(no.clientes) + 1}"
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(self.contacto, mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: self.flag)
        try:
            espaco["medir_a_preparacao"]()
        except Falhou:
            return False
        return True


def preparacao_definicoes() -> list[str]:
    return ["pagamento.numerario_loja", "encomendas.conferencia", "encomendas.falta_reembolso"]


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_as_definicoes_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([(e["estado"], e["preparacao"]) for e in no.encomendas.values()], [("paga", "pronta")] * 2)
        self.assertEqual([(d["valor"], d["daLoja"]) for d in no.definicoes.values()], [(False, False)] * 3)
        self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("por pagar nao se prepara", "prepara por pagar"),
            ("o pagamento comeca a preparacao", "nao comeca"),
            ("o aviso do artigo em falta", "sem aviso da falta"),
            ("o cliente pede o reembolso", "toque sem autor"),
            ("com artigo em falta nao fica pronta", "pronta com falta"),
            ("o aviso de pronta", "sem morada"),
            ("o aviso de que se prepara", "sem aviso"),
            ("paga depois de pronta", "o pagamento volta atras"),
            ("reposicao", "nao repoe"),
        ):
            with self.subTest(passo):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.encomendas, {})


if __name__ == "__main__":
    unittest.main()
