"""Um valor solto depois do painel, em `staging` (KAM-525): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import contextlib
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import (
    aplicar, carrinho, consulta, conversa, incompletos, jornada, numerario, pagamento, resposta_no_painel, stock,
)

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = resposta_no_painel.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_resposta_no_painel()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                resposta_no_painel.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            resposta_no_painel.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class Pessoa:
    contacto = "c"

    def __init__(self, nome: str = "dono") -> None:
        self.nome = nome

    def consentir(self, _texto: str) -> None: ...


class No:
    """A loja falsa, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", flag: str = "ligada") -> None:
        self.defeito, self.flag = defeito, flag
        self.pessoas: list[Pessoa] = []
        self.cobrancas: dict[str, list[str]] = {}
        self.ditos: list[str] = []
        self.emitidos: dict[str, bool] = {}

    def nova_pessoa(self) -> Pessoa:
        self.pessoas.append(Pessoa(str(len(self.pessoas) + 1)))
        return self.pessoas[-1]

    def encomendar(self, pessoa: Pessoa, _quantas: int) -> list[str]:
        n = pessoa.nome
        valor = "600100" if self.defeito == "outro valor" and n == "2" else "600000"
        self.cobrancas[n] = [f"e{n}", f"PED0000{n}", "aguarda_pagamento", f"c{n}", "emitida", valor, "1"]
        return list(self.cobrancas[n])

    def pagar(self, n: str) -> None:
        self.cobrancas[n][2] = self.cobrancas[n][4] = "paga"

    def escrever(self, pessoa: Pessoa, texto: str) -> dict:
        if texto == "ja paguei":
            self.cobrancas[pessoa.nome][4] = "pendente_confirmacao"
            if not (self.defeito == "uma pergunta" and pessoa.nome == "2"):
                self.ditos.append(f"O cliente declara ter pago o pedido PED0000{pessoa.nome}.")
            return {"id": "r", "texto": ""}
        dito = ""
        if texto == "6000":
            espera = self.cobrancas["2"][4] == "pendente_confirmacao"
            dito = "Já respondeu no painel ao pagamento do pedido PED00001." + (" PED00002 <valor>" if espera else "")
            if self.defeito == "confirma o outro":
                self.pagar("2")
            if self.defeito == "mudo no fim" and not espera:
                dito = "Não sei a que pedido se refere."
        elif texto == "PED00002 6000" and self.defeito != "o numero nao serve":
            self.pagar("2")
            dito = "Pagamento do pedido PED00002 confirmado."
        return {"id": "r", "texto": dito}

    def painel(self, _servico: str, _codigo: str, entrada: str) -> mock.Mock:
        pedido = json.loads(entrada)
        decisao = "rejeita" if self.defeito == "o painel recusa" else "confirma"
        if decisao == "confirma":
            self.pagar(pedido["numero_publico"][-1])
            if self.defeito != "a conversa nao sabe":
                self.ditos.append(f"Confirmou no painel o pagamento do pedido {pedido['numero_publico']}.")
        corpo = {"outcome": "decidido", "decisao": decisao}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": corpo}), returncode=0)

    def correr(self) -> bool:
        @contextlib.contextmanager
        def desviado():
            yield mock.Mock(ficticio=Pessoa())

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t", "TRACO": "x",
                  "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": self.nova_pessoa, "clientes": self.pessoas,
                  "time": mock.Mock(monotonic=time.monotonic), "dono_desviado": desviado, "no_pod": self.painel,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO  # noqa: S102 - o guiao e nosso
             + numerario.MEDICAO + incompletos.MEDICAO + resposta_no_painel.MEDICAO, espaco)
        espaco.update(
            flag_do_pod=lambda *_: self.flag, agora=lambda: "", escrever=self.escrever,
            encomendar_por_transferencia=self.encomendar, a_ultima=lambda p: list(self.cobrancas[p.nome]),
            esperar_pela_ultima=lambda p, certa: (certa(self.cobrancas[p.nome]), list(self.cobrancas[p.nome])),
            saida_com=lambda _p, trecho, _d: [d for d in self.ditos if trecho in d],
            encomendas=lambda p: int(p.nome in self.cobrancas),
            sql=lambda _q: [["ANTIGO01"]] if self.defeito == "um por confirmar" else [],
        )
        try:
            espaco["medir_a_resposta_no_painel"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_nao_deixa_os_contactos_a_limpeza(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(no.pessoas, [])

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("o mesmo valor", "outro valor"),
            ("as duas perguntas", "uma pergunta"),
            ("confirma no painel", "o painel recusa"),
            ("a conversa sabe", "a conversa nao sabe"),
            ("o valor solto nao confirma o outro", "confirma o outro"),
            ("com o numero confirma", "o numero nao serve"),
            ("sem nada a espera", "mudo no fim"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertIs(no.emitidos[passo], False)

    def test_com_um_pagamento_por_confirmar_na_loja_nao_compra(self) -> None:
        no = No("um por confirmar")
        self.assertFalse(no.correr())
        self.assertIs(no.emitidos["a loja sem pagamentos por confirmar"], False)
        self.assertEqual(no.cobrancas, {})

    def test_a_regra_do_que_espera_e_a_do_agr(self) -> None:
        raiz = Path(__file__).resolve().parents[3]
        agr = (raiz / "services/agr/src/kamba_agr/tls/pagamento_manual.py").read_text(encoding="utf-8")
        for pedaco in ("c.estado = 'pendente_confirmacao'", "a.estado = 'pendente'",
                       "(SELECT s.situacao FROM platform.cobranca_situacao(c.id) s) = 'sem_resposta'"):
            self.assertIn(pedaco, agr)
            self.assertIn(pedaco, resposta_no_painel.MEDICAO)

    def test_sem_a_flag_nao_compra(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.cobrancas, {})
