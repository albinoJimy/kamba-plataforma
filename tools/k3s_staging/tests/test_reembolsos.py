"""As devolucoes em `staging` (KAM-404): o guiao sobre o do G2, o veredicto e o stock reposto, com um no falso."""

from __future__ import annotations

import base64
import json
import re
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, reembolsos, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
TIPOS = ["order.refund_requested", "order.refund_resolved"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = reembolsos.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_reembolsos()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                reembolsos.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            reembolsos.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def recusar_um_telemovel(referencia: str) -> None:
    """A regra do telemovel do `referenciaServe` (`services/com/src/devolucoes/extracto.ts`): o COM responde 400."""
    partes = re.split(r"[./_-]+", referencia)
    if any(re.fullmatch(r"(00)?(244)?9\d{8}", p) for p in (*partes, "".join(partes))):
        raise Falhou("o COM recusou (HTTP 400)")


class No:
    pagar_fica_na_fila = False
    """O no falso: uma encomenda, os casos dela e o extracto, com um defeito de cada vez."""

    def __init__(self, *, flag="1", abre=True, fecha=True, reembolsa=True, associa=True, audita=True) -> None:
        self.flag, self.abre, self.fecha, self.reembolsa = flag, abre, fecha, reembolsa
        self.associa, self.audita = associa, audita
        self.stock, self.estado, self.casos, self.entradas, self.auditadas = 9, "nenhuma", [], [], 0
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def abrir(self, motivo: str) -> None:
        if self.abre:
            self.casos.append({"id": f"k{len(self.casos)}", "orderId": "e", "motivo": motivo, "desfecho": None})

    def com(self, rota: str, corpo: dict) -> dict:
        nome = rota.removeprefix("/internal/")
        if nome == "get-offer":
            return {"stockQuantidade": self.stock, "versao": "v"}
        if nome == "update-offer":
            self.stock = corpo["stock"]
            return {"stockQuantidade": self.stock}
        if nome == "propose-cart":
            return {"cart_id": "c", "total_minor": "250000"}
        if nome == "create-order":
            self.estado = "aguarda_pagamento"
            return {"orderId": "e"}
        if nome == "refund-cases":
            return {"casos": self.casos}
        if nome == "resolve-refund":
            recusar_um_telemovel(corpo["prova_ref"])
            caso = next(c for c in self.casos if c["id"] == corpo["refund_case_id"])
            caso["desfecho"] = corpo["desfecho"]
            if caso["motivo"] == "disputa" and self.reembolsa:
                self.estado = "reembolsada"
            return {"feito": True}
        if nome == "transition":
            self.estado = corpo["para"]
            self.abrir("disputa")
            return {}
        if nome == "import-bank-statement":
            linhas = base64.b64decode(corpo["conteudo_base64"]).decode().split("\n")[1:]
            self.entradas = [{"id": str(i), "versao": 1, "referencia": l.split(";")[2], "estado": "por_associar"}
                             for i, l in enumerate(linhas)]
            for entrada in self.entradas:
                recusar_um_telemovel(entrada["referencia"])
            if self.associa:
                self.entradas[0]["estado"] = "pagamento"
                self.auditadas += self.audita
            return {"aceite": True, "novas": 3, "associadas": int(self.associa), "recusadas": []}
        if nome == "bank-entries":
            return {"entradas": self.entradas}
        self.auditadas += self.audita
        if corpo["destino"] == "excedente":
            self.abrir("pagamento_duplicado")
        return {"feito": True}

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        valor = self.com(pedido["rota"], pedido["corpo"])
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def sql(self, texto: str) -> list[list[str]]:
        if "q:subscricoes" in texto:
            return [[t] for t in TIPOS]
        if "q:numero" in texto:
            return [["ABCDEFGH", "3"]]
        if "q:pagar" in texto:
            if self.estado == "paga":
                self.abrir("pagamento_duplicado")
                return []
            if not self.pagar_fica_na_fila:
                self.estado, self.stock = "paga", self.stock - 1
            return [["em_confirmacao"], ["paga"]]
        return []

    def um(self, texto: str) -> str:
        if "q:estado" in texto:
            return self.estado
        if "q:caso" in texto:
            return "concluido" if self.fecha else "aberto"
        return str(self.auditadas) if "q:auditoria" in texto else "24/12/2026"

    def correr(self, traco: str = "abcdef012345") -> bool:
        def novo():
            self.clientes.append(mock.Mock(contacto="c"))
            return self.clientes[-1]

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": traco, "Falhou": Falhou, "Cliente": novo, "clientes": self.clientes,
                  "no_pod": self.no_pod, "kubectl": lambda *_, **__: mock.Mock(stdout=self.flag, returncode=0),
                  "sql": self.sql, "um": self.um, "esperar": lambda condicao, _segundos=0: condicao(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + reembolsos.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_os_reembolsos"]()
        except Falhou:
            return False
        finally:
            self.por_repor = espaco["POR_REPOR"]
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_o_stock_e_nao_deixa_o_contacto_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.estado, no.stock, no.clientes), ("reembolsada", 9, []))
        self.assertEqual([c["desfecho"] for c in no.casos], ["reembolsado"] * 3)

    def test_a_referencia_nunca_parece_um_telemovel(self) -> None:
        """O `3a13988e` do G1 do PR 677 dava `404-974362766`, que o COM recusa; os outros sao os extremos."""
        for traco in ("3a13988e", "35a4e900", "3b9ac9ff", "00000000", "ffffffff"):
            with self.subTest(traco):
                no = No()
                self.assertTrue(no.correr(traco + "0000"), no.emitidos)

    def test_cada_defeito_reprova_no_passo_dele_e_o_stock_volta(self) -> None:
        for passo, no in (("o duplicado abre um caso", No(abre=False)), ("o duplicado devolvido", No(fecha=False)),
                          ("o extracto entra", No(associa=False)), ("a associacao auditada", No(audita=False)),
                          ("a encomenda reembolsada", No(reembolsa=False))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertEqual(no.stock, 9)

    def test_um_pagamento_por_tratar_para_o_lote(self) -> None:
        no = No()
        no.pagar_fica_na_fila = True
        self.assertFalse(no.correr())
        self.assertIn("pagamento", no.por_repor)
        no = No()
        self.assertTrue(no.correr())
        self.assertEqual(no.por_repor, [])

    def test_sem_a_flag_nao_encomenda(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.estado, no.clientes), ("nenhuma", []))


if __name__ == "__main__":
    unittest.main()
