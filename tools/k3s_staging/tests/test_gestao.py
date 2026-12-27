"""A gestao das vendas em `staging` (KAM-411): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import (
    aplicar, cancelar_encomenda, carrinho, consulta, conversa, gestao, jornada, pagamento, preparacao, stock,
)

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DEFINICOES = ("pagamento.numerario_loja", "encomendas.conferencia", "encomendas.cancelar_paga")


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = gestao.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_gestao()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                gestao.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            gestao.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.definicoes = {c: {"chave": c, "valor": False, "daLoja": False, "versao": 0} for c in DEFINICOES}
        self.encomendas: list[dict] = []
        self.propostas: dict[str, dict] = {}
        self.saidas: list[str] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def nova(self, contacto: str, qty: int, de: str | None = None) -> dict:
        n = len(self.encomendas) + 1
        e = {"id": f"e{n}", "numero": f"PED0000{n}", "contacto": contacto, "qty": qty, "de": de, "causa": None,
             "estado": "aguarda_pagamento", "reservas": 1, "horas": 24, "auditoria": [], "casos": []}
        self.encomendas.append(e)
        return e

    def com(self, rota, **corpo):
        nome = rota.removeprefix("/internal/")
        if nome == "store-settings":
            return {"itens": [dict(d) for d in self.definicoes.values()]}
        if nome == "update-store-setting":
            d = self.definicoes[corpo["chave"]]
            if self.defeito != "nao repoe" or d["versao"] == 0:
                d.update(valor=bool(corpo["valor"]), daLoja=corpo["valor"] is not None, versao=d["versao"] + 1)
            return d
        if nome == "active-reservations":
            return {"linhas": [{"orderId": e["id"], "naoLiberta": None, "naoProlonga": None, "prazoAt": str(e["horas"])}
                               for e in self.encomendas if e["reservas"] and e["estado"] == "aguarda_pagamento"]}
        if nome == "lost-sales":
            return {"perdidas": {"linhas": [
                {"orderId": e["id"], "causa": e["causa"]} for e in self.encomendas
                if e["estado"] == "cancelada" and (e["causa"] != "correccao_aceite" or self.defeito == "conta a corrigida")]}}
        e = next(x for x in self.encomendas if x["id"] == corpo["order_id"])
        return getattr(self, "_" + nome.replace("-", "_"))(e, corpo)

    def _extend_reservation(self, e, corpo):
        if corpo["prazo"] != str(e["horas"]):
            return {"feito": False, "motivo": "mudou"}
        e["horas"] += 0 if self.defeito == "prazo parado" else corpo["horas"]
        e["auditoria"].append("reservation.extend")
        if self.defeito != "cliente sem o prazo":
            self.saidas.append(f"A loja deu-lhe mais tempo para pagar o seu pedido. Pedido: {e['numero']} Pode pagar até: 10:00")
        return {"feito": True}

    def _propose_correction(self, e, corpo):
        if e["estado"] == "paga" and self.defeito != "corrige a paga":
            return {"feito": False, "motivo": "ja_paga"}
        [linha] = corpo["linhas"]
        qual = f"p{len(self.propostas) + 1}"
        self.propostas[qual] = {"de": e, "qty": linha["qty"]}
        if self.defeito != "proposta sem auditoria":
            e["auditoria"].append("order.correct")
        total = "" if self.defeito == "proposta sem total" else "Novo total: 6 000,00 Kz "
        self.saidas.append(f"A loja propõe uma mudança no seu pedido. {linha['qty']} x Carregador {total}Pedido: {e['numero']}")
        return {"feito": True, "correccaoId": qual}

    def _release_reservation(self, e, _corpo):
        e.update(estado="cancelada", causa="loja_liberta", reservas=1 if self.defeito == "stock preso" else 0)
        e["auditoria"].append("reservation.release")
        self.saidas.append(f"A loja cancelou o seu pedido, e os artigos deixaram de estar reservados. Pedido: {e['numero']}")
        return {"feito": True}

    def _order_corrections(self, _e, _corpo):
        return {"correccoes": [], "naoCorrige": "ja_paga", "maximoMinor": "499900"}

    def _request_partial_refund(self, e, corpo):
        if corpo["maximo_minor"] != "499900":
            return {"feito": False, "motivo": "mudou"}
        e["auditoria"].append("order.correct")
        if self.defeito != "sem caso":
            e["casos"].append(["correccao_da_loja", str(corpo["valor_minor"])])
        if self.defeito == "a parte muda a encomenda":
            e["estado"] = "reembolso_pendente"
        return {"feito": True}

    def _customer_record(self, e, _corpo):
        if self.defeito != "ficha sem auditoria":
            e["auditoria"].append("customer.record_view")
        return {"totais": {"encomendas": 1}, "encomendas": {"linhas": [{"orderId": e["id"]}]}}

    def responder(self, qual: str, aceite: bool) -> None:
        proposta = self.propostas[qual]
        antiga = proposta["de"]
        if not aceite and self.defeito != "recusar aceita":
            self.texto = f"O seu pedido fica como estava. Pedido: {antiga['numero']}"
            return
        nova = proposta.get("nova")
        if nova is None or self.defeito == "faz duas":
            nova = proposta["nova"] = self.nova(antiga["contacto"], proposta["qty"], antiga["id"])
            antiga.update(estado="cancelada", causa="correccao_aceite", reservas=1 if self.defeito == "duas reservas" else 0)
        self.texto = f"Está feito. Pedido: {nova['numero']}"

    def receber(self, contacto, mensagem) -> None:
        self.opcoes = []
        if mensagem["type"] == "text":
            if "comprar" in mensagem["text"]["body"]:
                self.texto, self.opcoes = "Total: 3 000 Kz.", [("confirm:c1", "Confirmar")]
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident.startswith("confirm"):
            self.texto, self.opcoes = "Como quer pagar?", [("meio:transferencia:c1", "Transferência")]
        elif ident.startswith("meio"):
            self.nova(contacto, 1)
        elif ident.startswith("corr:"):
            _, resposta, qual = ident.split(":")
            self.responder(qual, resposta == "aceitar")

    def de(self, texto):
        return next((e for e in self.encomendas if f"'{e['id']}'" in texto or f"'{e['contacto']}'" in texto), None)

    def sql(self, texto):
        e = self.de(texto)
        if "q:como_esta" in texto:
            return [[e["estado"], "", "0"]]
        if "q:encomenda*/" in texto:
            return [[e["id"], e["numero"]]]
        if "q:meios" in texto:
            return [[e["numero"], "transferencia", "manual:emitida"]] if e else []
        if "q:linhas" in texto:
            return [["stg-carregador", str(e["qty"])]]
        if "q:auditoria" in texto:
            return [[a] for a in e["auditoria"]]
        if "q:novas" in texto:
            return [[n["id"], n["numero"]] for n in self.encomendas if n["de"] == e["id"]]
        if "q:casos" in texto:
            return [list(c) for c in e["casos"]]
        if "q:saidas" in texto:
            return [[s.encode().hex()] for s in self.saidas]
        if "q:confirmar" in texto:
            e["estado"] = "paga"
            return [["confirma", ""]]
        opcoes = [{"id": i, "titulo": t} for i, t in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        e = self.de(texto)
        if "q:relogio" in texto:
            self.saidas = []  # as saidas de antes ja nao contam
        if "q:encomendas" in texto:
            return str(sum(x["contacto"] == e["contacto"] for x in self.encomendas)) if e else "0"
        return str(e["reservas"]) if "q:reservas" in texto else "2026-12-27"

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
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO  # noqa: S102 - o guiao e nosso
             + preparacao.MEDICAO + cancelar_encomenda.MEDICAO + gestao.MEDICAO, espaco)
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: self.flag)
        try:
            espaco["medir_a_gestao"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_as_definicoes_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([(e["estado"], e["qty"]) for e in no.encomendas], [("cancelada", 1), ("cancelada", 2), ("paga", 1)])
        self.assertEqual([(d["valor"], d["daLoja"]) for d in no.definicoes.values()], [(False, False)] * 3)
        self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("mais tempo", "prazo parado"),
            ("o cliente sabe do prazo", "cliente sem o prazo"),
            ("o cliente le como fica, a que se recusa", "proposta sem total"),
            ("recusar nao muda nada", "recusar aceita"),
            ("so a nova prende stock", "duas reservas"),
            ("o segundo toque", "faz duas"),
            ("libertar cancela", "stock preso"),
            ("as vendas perdidas", "conta a corrigida"),
            ("a auditoria das reservas", "proposta sem auditoria"),
            ("a paga nao se corrige", "corrige a paga"),
            ("o caso da parte", "sem caso"),
            ("o caso da parte", "a parte muda a encomenda"),
            ("a auditoria da paga", "ficha sem auditoria"),
            ("reposicao", "nao repoe"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.encomendas, [])


if __name__ == "__main__":
    unittest.main()
