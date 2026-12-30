"""A entrega ao domicilio em `staging` (KAM-395): o guiao sobre o do G2 e o veredicto, com um no falso."""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, dados_do_cliente, entrega_ao_domicilio, entregas, jornada, pagamento, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = entrega_ao_domicilio.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_entrega()\n", texto)
        self.assertIn("delivery_addresses", jornada.LIMPEZA)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                entrega_ao_domicilio.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            entrega_ao_domicilio.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


CONFIRMAR = ("Confirmar", "confirm:1")
ALTERAR = ("Alterar", "cart:rever:1")
MARCA = "Entrega ao domicílio: [morada de entrega]"
ENCOMENDA = "0000000e-0000-4000-8000-000000000001"


class No:
    """O no falso: o Assistente que pergunta, e o COM com zonas, moradas e encomendas. `falha` e o que se parte."""

    def __init__(self, falha: str = "", *, flag: str = "1") -> None:
        self.falha, self.flag = falha, flag
        self.zonas: dict[str, dict] = {}
        self.moradas: list[dict] = []
        self.encomenda: dict | None = None
        self.auditadas = 0
        self.estado = "aguarda_pagamento"
        self.escolhida = ""
        self.texto, self.opcoes = "", []
        self.clientes: list = []
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *args, **__):
        if "logs" in args:
            rua = self.moradas[-1]["referencia"] if self.falha == "registos" and self.moradas else ""
            return mock.Mock(stdout=f"linha {rua}", returncode=0)
        if "KAMBA_ENTREGA" in args[-1] or "KAMBA_REVISAO" in args[-1]:
            return mock.Mock(stdout="ligada", returncode=0)
        return mock.Mock(stdout="" if "IDENTIFICACAO" in args[-1] else self.flag, returncode=0)

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        rota, corpo = pedido["rota"], pedido["corpo"]
        if rota.endswith("save-delivery-zone"):
            z = {k: corpo[k] for k in ("nome", "provincia", "municipio", "bairros", "activa")}
            z.update(id="zona-" + corpo["nome"][-5:], versao=corpo["versao"] + 1, precoMinor=corpo["preco_minor"])
            self.zonas[z["nome"]] = z
            valor = z
        elif rota.endswith("delivery-zones"):
            valor = {"zonas": [dict(z) for z in self.zonas.values()]}
        else:
            assert rota.endswith("order-address"), rota
            if self.estado != "paga":
                return mock.Mock(stdout=json.dumps({"http": 404, "corpo": {"erro": "NOT_FOUND"}}), returncode=0)
            self.auditadas += self.falha != "auditoria"
            m = self.moradas[-1]
            valor = {"bairro": None, "referencia": m["referencia"], "pin": m["pin"]}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def diz(self, texto: str, *opcoes) -> None:
        self.texto, self.opcoes = texto, list(opcoes)

    def resumo(self, marca: bool = True) -> None:
        self.diz("Total: 7 500 Kz" + f"\n{MARCA}" * (marca and self.falha != "sem_marca"), CONFIRMAR, ALTERAR)

    def receber(self, mensagem) -> None:
        modos = [("Levantar na loja", "modo:levantamento"), ("Entrega ao domicílio", "modo:entrega")]
        if mensagem["type"] == "location":
            self.moradas[-1]["pin"] = None if self.falha == "pin" else mensagem["location"]
            return self.resumo()
        if mensagem["type"] == "interactive":
            toque = mensagem["interactive"]
            ident = toque[toque["type"]]["id"]
            if ident == "modo:entrega":
                return self.diz("Onde é a entrega?", *((n, z["id"] if z["id"].startswith("zona:") else "zona:" + z["id"])
                                for n, z in self.zonas.items()), ("Outra zona", "zona:outra"))
            if ident.startswith("zona:"):
                self.moradas.append({"zona": ident.removeprefix("zona:"), "referencia": "", "pin": None})
                return self.diz("Entrega: 1 500 Kz\nEscreva a rua e um ponto de referência.")
            if ident == ALTERAR[1]:
                return self.diz("O que quer alterar?", *([("Mudar a entrega", "modo:mudar")] if self.falha != "alterar" else []))
            if ident == "modo:mudar":
                return self.diz("Como quer receber?", *modos)
            if ident == "modo:levantamento":
                if self.falha != "fica_a_velha":
                    self.moradas.clear()
                return self.resumo(marca=self.falha == "marca_a_mais")
            if ident == "morada:certa":
                return self.resumo()
            assert ident == "confirm:1", ident
            self.encomenda = {"taxa": 0 if self.falha == "taxa" else 150000}
            return self.diz("Pedido registado.")
        dito = mensagem["text"]["body"]
        if dito == "ja paguei":
            return self.diz("Vamos confirmar.")
        if "comprar" in dito:
            return self.diz("Como quer receber?", *modos, *([CONFIRMAR] if self.falha == "modalidade" else []))
        if "Nenhum" in dito:
            return self.diz("Não percebi." if self.falha == "fora" else "Esse sítio não está nas zonas de entrega da loja.", *modos[:1])
        if "nao consigo ver" in dito:
            self.moradas[-1]["referencia"] = dito if self.falha == "nao_ve" else ""
            return self.diz("Escreva a rua e um ponto de referência.")
        if "hospital" in dito:
            if self.falha == "calado":
                return self.resumo()
            return self.diz("É esta a morada?", ("Sim, é esta", "morada:certa"), ("Escrever outra", "morada:outra"))
        if dito.startswith("Rua") and self.falha == "so_a_rua" and not self.moradas[-1]["pin"]:
            self.moradas[-1]["referencia"] = dito
            return self.diz("Envie a localização.")
        if dito.startswith("Rua"):
            if self.falha == "outra_morada":
                self.moradas.append(dict(self.moradas[-1], pin=None))
            self.moradas[-1]["referencia"] = dito
            return self.resumo()
        return self.diz("Está bem.")

    def sql(self, texto: str):
        if "q:moradas" in texto:
            presa = ENCOMENDA if self.encomenda and self.falha != "solta" else ""
            return [[m["zona"], "t" if m["referencia"] else "f", "t" if m["pin"] else "f", presa] for m in self.moradas]
        if "q:entrega" in texto:
            return [[ENCOMENDA, "entrega", str(self.encomenda["taxa"]), "750000", "ES1"]] if self.encomenda else []
        if "q:confirmar" in texto:
            self.estado = self.estado if self.falha == "por_pagar" else "paga"
            return [["confirma", ""]]
        assert "q:carrinho" in texto, texto
        opcoes = [{"id": i, "titulo": t} for t, i in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto: str) -> str:
        if "q:estado" in texto:
            return self.estado
        if "q:conversa" in texto:
            return "1" if "[MORADA]" in texto else str(int(self.falha == "conversa"))
        if "q:auditoria" in texto:
            return str(self.auditadas)
        return str(int(self.encomenda is not None))

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c"

            def __init__(self):
                self.escritas = []
                no.clientes.append(self)

            def consentir(self, _texto):
                self.escritas.append("t")

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "time": time, "secrets": secrets, "re": re, "ESPACO": "e",
                  "ESPEC": {"lancador": []}, "TENANT": "t", "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "kubectl": self.kubectl, "pods_de": lambda _: ["p1"], "no_pod": self.no_pod,
                  "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR, espaco)  # noqa: S102 - o guiao e nosso
        for parte in (stock, carrinho, consulta, pagamento, dados_do_cliente, entregas, entrega_ao_domicilio):
            exec(parte.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_a_entrega"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_desliga_as_zonas(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertIn("o dono le a morada, com auditoria", no.emitidos)
        self.assertEqual({z["activa"] for z in no.zonas.values()}, {False})
        self.assertEqual(len(no.clientes), 1, "so o contacto da duvida, sem encomenda, entra na limpeza")

    def test_cada_defeito_reprova_e_as_zonas_desligam_se(self) -> None:
        for falha, passo in (
            ("modalidade", "pergunta levantar ou receber"), ("fora", "fora das zonas"),
            ("nao_ve", "quem nao ve ouve outra vez"), ("so_a_rua", "so a rua escrita chega"), ("pin", "a localizacao guarda-se"),
            ("outra_morada", "a rua junta-se ao pin"), ("conversa", "a rua nao fica na conversa"),
            ("calado", "na duvida pergunta (KAM-598)"),
            ("registos", "a rua nao sai nos registos"), ("taxa", "uma encomenda de entrega com a taxa"),
            ("sem_marca", "a morada no resumo, so a marca"), ("alterar", "o Alterar tem a entrega"),
            ("marca_a_mais", "a levantar, sem morada"), ("fica_a_velha", "a morada fica presa a encomenda"),
            ("solta", "a morada fica presa a encomenda"), ("por_pagar", "a encomenda fica paga"), ("auditoria", "o dono le a morada, com auditoria"),
        ):
            with self.subTest(falha):
                no = No(falha)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual({z["activa"] for z in no.zonas.values()}, {False})

    def test_sem_as_flags_nao_muda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.zonas, no.clientes), ({}, []))


if __name__ == "__main__":
    unittest.main()
