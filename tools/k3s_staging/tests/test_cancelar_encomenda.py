"""O cancelamento de uma encomenda em `staging` (KAM-399): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, cancelar_encomenda, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DEFINICOES = ("pagamento.numerario_loja", "encomendas.conferencia", "encomendas.cancelar_paga")
TOTAL = "3 000,00 Kz"


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = cancelar_encomenda.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_cancelamento()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                cancelar_encomenda.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            cancelar_encomenda.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: uma encomenda por cliente, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "1") -> None:
        self.defeito, self.flag = defeito, flag
        self.definicoes = {c: {"chave": c, "valor": False, "daLoja": False, "versao": 0} for c in DEFINICOES}
        self.encomendas: dict[str, dict] = {}
        self.saidas: list[str] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def com(self, rota, **corpo):
        nome = rota.removeprefix("/internal/")
        if nome == "pickup-points":
            return {"pontos": [{"endereco": "Rua de Ensaio"}]}
        if nome == "store-settings":
            return {"itens": [dict(d) for d in self.definicoes.values()]}
        if nome == "update-store-setting":
            d = self.definicoes[corpo["chave"]]
            assert corpo["versao"] == d["versao"], corpo
            if self.defeito != "nao repoe" or d["versao"] == 0:
                d.update(valor=bool(corpo["valor"]), daLoja=corpo["valor"] is not None, versao=d["versao"] + 1)
            return d
        if nome == "transition":
            e = next(x for x in self.encomendas.values() if x["id"] == corpo["order_id"])
            e.update(preparacao=corpo["preparacao"], versao=e["versao"] + 1)
            return {"feito": True}
        assert nome == "resolve-cancellation", nome
        e = next(x for x in self.encomendas.values() if any(p[0] == corpo["cancelamento_id"] for p in x["pedidos"]))
        aberto = next(p for p in e["pedidos"] if p[0] == corpo["cancelamento_id"])
        aberto[1] = "aceite" if corpo["aceite"] else "recusado"
        if corpo["aceite"]:
            e.update(estado="reembolso_pendente", casos=0 if self.defeito == "sem caso" else 1)
        if self.defeito != "cliente sem resposta":
            dito = "A loja aceitou" if corpo["aceite"] else "A loja não aceitou"
            self.saidas.append(f"{dito} cancelar o seu pedido. Pedido: {e['numero']}")
        return {"feito": True}

    def cancelar(self, e) -> None:
        if e["estado"] == "paga":
            if self.defeito != "o pedido perde-se" and not any(not p[1] for p in e["pedidos"]):
                e["pedidos"].append([f"p{len(e['pedidos'])}", ""])
                e["ao_dono"]["order.exception"] = e["ao_dono"].get("order.exception", 0) + 1
            self.texto = f"Pedi à loja que cancele o pedido {e['numero']}."
            return
        if e["estado"] != "cancelada" or self.defeito == "cancela duas vezes":
            e["cancelamentos"] += 1
        e["estado"] = "cancelada"
        e["reservas"] = 1 if self.defeito == "stock preso" else 0
        e["cobranca"] = "emitida" if self.defeito == "cobranca de pe" else "cancelada"
        e["ao_dono"]["order.cancelled"] = 0 if self.defeito == "loja sem aviso" else 1
        self.texto = f"O pedido {e['numero']} ficou cancelado."

    def receber(self, contacto, mensagem) -> None:
        self.opcoes = []
        e = self.encomendas.get(contacto)
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "comprar" in dito:
                self.texto, self.opcoes = "Total: 3 000 Kz.", [("confirm:c1", "Confirmar")]
            elif dito == "cancelar" and self.defeito == "cancela sem perguntar":
                self.cancelar(e)
            elif dito == "cancelar":
                ponto = "já está pago" if e["estado"] == "paga" else "não está pago"
                self.texto = f"Este pedido, no valor de {TOTAL}, {ponto}. Quer cancelar o pedido {e['numero']}?"
                self.opcoes = [(f"desistir:sim:{e['numero']}", "Sim, cancelar"),
                               (f"desistir:nao:{e['numero']}", "Manter pedido")]
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident.startswith("confirm"):
            self.texto = "Como quer pagar?"
            self.opcoes = [("meio:transferencia:c1", "Transferência"), ("meio:numerario_loja:c1", "Numerário")]
        elif ident.startswith("meio"):
            n = len(self.encomendas) + 1
            self.encomendas[contacto] = {
                "id": f"e{n}", "numero": f"PED0000{n}", "meio": ident.split(":")[1], "estado": "aguarda_pagamento",
                "preparacao": "", "versao": 0, "reservas": 1, "cobranca": "emitida", "cancelamentos": 0,
                "pedidos": [], "ao_dono": {}, "casos": 0}
        elif ident.startswith("desistir:sim:") or self.defeito == "manter cancela":
            self.cancelar(e)
        else:
            self.texto = f"Está bem, não cancelei nada. O pedido {e['numero']} continua registado."

    def sql(self, texto):
        e = self.de(texto)
        if "q:como_esta" in texto:
            return [[e["estado"], e["preparacao"], str(e["versao"])]]
        if "q:encomenda*/" in texto:
            return [[e["id"], e["numero"]]]
        if "q:meios" in texto:
            return [[e["numero"], e["meio"], "manual:" + e["cobranca"]]] if e else []
        if "q:pedidos" in texto:
            return [list(p) for p in e["pedidos"]]
        if "q:saidas" in texto:
            return [[s.encode().hex()] for s in self.saidas]
        if "q:pagar" in texto:
            e["casos"] = 0 if self.defeito == "dinheiro sem caso" else 1
            if self.defeito != "dinheiro calado":
                self.saidas.append("Recebemos um pagamento de um pedido que já estava cancelado. Pedido: "
                                   f"{e['numero']} Para tratar da devolução do dinheiro, fale com um colega da loja.")
            return []
        if "q:confirmar" in texto:
            e["estado"] = "paga"
            return [["confirma", ""]]
        opcoes = [{"id": i, "titulo": t} for i, t in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def de(self, texto):
        return next((x for c, x in self.encomendas.items() if f"'{x['id']}'" in texto or f"'{c}'" in texto), None)

    def um(self, texto):
        e = self.de(texto)
        if "q:relogio" in texto:
            self.saidas = []  # as saidas de antes ja nao contam
        if "q:encomendas" in texto:
            return "1" if e else "0"
        if "q:avisos" in texto:
            return str(next((n for t, n in e["ao_dono"].items() if f"'{t}'" in texto), 0))
        for marca, chave in (("q:reservas", "reservas"), ("q:passos", "cancelamentos"), ("q:casos", "casos")):
            if marca in texto:
                return str(e[chave])
        return "300000" if "q:total" in texto else "2026-12-25"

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
             + preparacao.MEDICAO + cancelar_encomenda.MEDICAO, espaco)
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: self.flag, kz=lambda _m: TOTAL)
        try:
            espaco["medir_o_cancelamento"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_as_definicoes_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([e["estado"] for e in no.encomendas.values()], ["cancelada", "reembolso_pendente"])
        self.assertEqual([(d["valor"], d["daLoja"]) for d in no.definicoes.values()], [(False, False)] * 3)
        self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("a pergunta", "cancela sem perguntar"),
            ("manter nao muda nada", "manter cancela"),
            ("a reserva volta", "stock preso"),
            ("a cobranca anula-se", "cobranca de pe"),
            ("a loja e avisada", "loja sem aviso"),
            ("o segundo toque", "cancela duas vezes"),
            ("o cliente sabe do dinheiro que chegou depois", "dinheiro calado"),
            ("continua cancelada, e ha o que devolver", "dinheiro sem caso"),
            ("o pedido vai a loja, recusado", "o pedido perde-se"),
            ("o cliente ouve a decisao, recusado", "cliente sem resposta"),
            ("o caso de devolucao", "sem caso"),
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
