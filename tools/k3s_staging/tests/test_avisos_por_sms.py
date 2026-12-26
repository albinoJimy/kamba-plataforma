"""O SMS ao dono em `staging` (KAM-483): o guiao sobre o do G2, e o veredicto com um lote falso.

O guiao inteiro corre contra a pilha no gate G1 (`db/tests_jornadas/test_medicoes.py`).
"""

from __future__ import annotations

import json
import time
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, avisos_por_sms, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DE_ANTES = ["'\\xaa'", "'2026-12-01'", "NULL", "NULL", "'0'", "NULL", "NULL", "'2026-12-01'"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = avisos_por_sms.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_avisos_por_sms()\n", texto)
        self.assertIn("\nA_SERIO = False\n", texto)
        a_serio = avisos_por_sms.guiao("staging", ["k"], CONFIGURACAO, a_serio=True)
        compile(a_serio, "guiao", "exec")
        self.assertIn("\nA_SERIO = True\n", a_serio)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                avisos_por_sms.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            avisos_por_sms.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class Lote:
    def __init__(self, defeito: str = "", numero: list[str] | None = None, hora: int | None = None) -> None:
        self.defeito, self.numero, self.dono = defeito, numero, ["verdadeiro", "ontem"]
        #: A hora de Luanda de uma corrida a serio, ou `None` para o falso.
        self.hora, self.pedidos = hora, []
        self.sms: list[str] = []
        #: O que a volta do proprio lote mandou, a horas de agora.
        self.do_lote: list[str] = []
        self.guardada = False
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def sql(self, texto):
        if "q:numero*/" in texto:
            return [self.numero] if self.numero else []
        if "q:por_numero" in texto:
            self.numero = ["'\\xbb'", *DE_ANTES[1:]]
        if "q:sms" in texto:
            do_lote = [] if "q:sms_da_medicao*/" in texto and "criado_at > now() + interval" in texto else self.do_lote
            return [[e] for e in self.sms + do_lote]
        if "q:repor_numero" in texto and self.defeito != "nao repoe":
            self.sms, self.do_lote = [], []
            self.numero = None if "DELETE FROM platform.owner_contacts" in texto else list(DE_ANTES)
        return []

    def kubectl(self, *argumentos, **_):
        pedido = json.loads(argumentos[-1])
        if self.defeito == "sem chave":
            return SimpleNamespace(returncode=0, stdout='{"ligado": false, "ditos": ["sms_ao_dono_sem_chave"]}\n')
        if "numero" in pedido:
            self.pedidos.append(pedido["numero"])
            verdadeiro = self.hora is not None and self.defeito != "no falso"
            return SimpleNamespace(returncode=0, stdout=json.dumps({
                "ligado": True, "cifrado": "bb", "fornecedor": "kassala" if verdadeiro else "fake", "ditos": []}) + "\n")
        if self.defeito != "nao manda" and (not self.sms or self.defeito == "repete"):
            self.sms.append("entregue")
        return SimpleNamespace(returncode=0, stdout='{"ligado": true, "lojas": 1, "enviados": 1, "falhas": 0}\n')

    def correr(self) -> bool:
        no = self
        self.registos: list[str] = []

        class Cliente:
            def __init__(self):
                self.contacto = f"c{len(no.clientes) + 1}"
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

        def exigir(rotulo, ok, motivo, **_):
            self.emitidos[rotulo] = bool(ok)
            if not ok:
                raise Falhou(motivo)

        def papel(contacto, mudou_at=""):
            self.dono = [contacto, mudou_at]

        espaco = {
            "json": json, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t", "Falhou": Falhou, "Cliente": Cliente,
            "clientes": self.clientes, "sql": self.sql, "kubectl": self.kubectl, "esperar": lambda f, _s: f(),
            "exigir": exigir, "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok)),
            "flag_do_pod": lambda servico, _nome: "" if (self.defeito, servico) == ("so num", "onboarding-lote") else "ligada",
            "quem_e_o_dono": lambda: list(self.dono), "dar_o_papel": papel, "agora": lambda: "agora", "escrever": lambda *_: None,
            "fechar_a_janela": lambda _dono: None, "encomenda_nova": lambda _c: ["e1", "PED1", "300000"],
            "linha_de": lambda _e: ["guardado", "janela_fechada"], "calar_os_ensaiados": lambda _l: True,
            "encomendas": lambda _c: ["e1"], "a_repor": nullcontext,
            "recuperar_o_dono": lambda: None, "registar_o_desvio": lambda verdadeiro, _desde: self.registos.append(verdadeiro),
            "esquecer_o_desvio": lambda: self.registos.append(""),
        }
        exec(avisos_por_sms.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco["A_SERIO"] = self.hora is not None
        espaco["O_NUMERO"] = "autorizado" if espaco["A_SERIO"] else espaco["NUMERO"]
        espaco["time"] = SimpleNamespace(time=lambda: ((self.hora or 0) - 1) * 3600, gmtime=time.gmtime)
        try:
            espaco["medir_os_avisos_por_sms"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_e_repoe_o_dono_e_o_numero_dele(self) -> None:
        for antes in (None, list(DE_ANTES)):
            with self.subTest(antes=antes):
                lote = Lote(numero=antes)
                self.assertTrue(lote.correr(), lote.emitidos)
                self.assertEqual((lote.numero, lote.sms, lote.dono), (antes, [], ["verdadeiro", "ontem"]))
                self.assertEqual(lote.registos, ["verdadeiro", ""])
                # O contacto com a encomenda fica: a base nao o deixa apagar.
                self.assertEqual([c.contacto for c in lote.clientes], ["c1"])

    def test_o_sms_do_proprio_lote_por_um_pagamento_antigo_nao_conta_e_tambem_se_apaga(self) -> None:
        lote = Lote()
        lote.do_lote = ["entregue"]
        self.assertTrue(lote.correr(), lote.emitidos)
        self.assertEqual((lote.sms, lote.do_lote), ([], []))

    def test_a_serio_manda_ao_numero_autorizado_e_repoe(self) -> None:
        lote = Lote(numero=list(DE_ANTES), hora=8)
        self.assertTrue(lote.correr(), lote.emitidos)
        self.assertEqual(set(lote.pedidos), {"autorizado"})
        self.assertEqual((lote.numero, lote.dono), (DE_ANTES, ["verdadeiro", "ontem"]))
        falso = Lote()
        self.assertTrue(falso.correr(), falso.emitidos)
        self.assertEqual(set(falso.pedidos), {"+244900000483"}, "sem a opcao, so o numero ficticio")

    def test_a_serio_para_antes_de_mexer_no_dono(self) -> None:
        for defeito, hora in (("", 7), ("", 20), ("no falso", 12)):
            with self.subTest(defeito=defeito, hora=hora):
                lote = Lote(defeito, hora=hora)
                self.assertFalse(lote.correr())
                self.assertEqual((lote.sms, lote.numero, lote.clientes), ([], None, []))

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (("a flag", "so num"), ("o lote esta ligado", "sem chave"), ("um SMS", "nao manda"),
                               ("e so um", "repete"), ("reposicao", "nao repoe")):
            with self.subTest(passo=passo):
                lote = Lote(defeito)
                self.assertFalse(lote.correr())
                self.assertFalse(lote.emitidos[passo], lote.emitidos)


if __name__ == "__main__":
    unittest.main()
