"""A consulta das encomendas em `staging` (KAM-409): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = consulta.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_consulta()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                consulta.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            consulta.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def hexa(texto: str) -> str:
    return texto.encode().hex()


class No:
    """O no falso: um Assistente com a consulta, e uma cobranca por «Confirmar»."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada")) -> None:
        self.defeito, self.flags = defeito, list(flags)
        #: `numero: [contacto, cobrancas, declaracoes]`.
        self.feitas: dict[str, list] = {}
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.nascidos = 0

    def do_contacto(self, contacto) -> list[str]:
        return [n for n, (c, *_) in self.feitas.items() if c == contacto]

    def mostrar(self, numero) -> None:
        self.texto = f"Pedido {numero}\nO seu pedido está à espera do pagamento.\nTotal: 3 000 Kz"
        self.opcoes = [f"pagar:{numero}", "falar_com_humano"]

    def receber(self, contacto, mensagem) -> None:
        meus = self.do_contacto(contacto)
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "comprar" in dito:
                self.texto, self.opcoes = "Carregador\nTotal: 3 000 Kz", ["confirm:c1"]
            elif "paguei" in dito:
                self.texto, self.opcoes = "Qual deles pagou?", [f"pago:{n}" for n in meus]
            elif len(meus) == 1:
                self.mostrar(meus[0])
            elif meus:
                self.texto, self.opcoes = "Qual quer ver?", [f"enc:{n}" for n in meus]
            else:
                self.texto, self.opcoes = "Não tem nenhum pedido por concluir nesta loja.", ["falar_com_humano"]
            return
        toque = mensagem["interactive"]
        prefixo, _, numero = toque[toque["type"]]["id"].partition(":")
        self.opcoes = []
        if prefixo == "confirm":
            self.feitas[f"K7Q2M9X{len(self.feitas)}"] = [contacto, 1, 0]
            self.texto = "Pedido registado."
        elif numero not in meus and self.defeito != f"mostra o {prefixo} de outro":
            self.texto = "Não encontrei nenhum pedido seu com esse número."
        elif prefixo == "enc":
            self.mostrar(numero)
        elif prefixo == "pagar":
            self.texto = f"Transfira para a conta. Total: 3 000 Kz. Pedido {numero}"
            self.opcoes = ["paguei:c1"]
            self.feitas[numero][1] += self.defeito == "outra cobranca"
        else:
            self.texto = "Obrigado."
            for n in meus if self.defeito == "declara todas" else [numero]:
                self.feitas[n][2] += 1

    def sql(self, texto):
        if "q:cobrancas" in texto:
            return [[n, str(c), str(d)] for n, (dono, c, d) in self.feitas.items() if f"'{dono}'" in texto]
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", hexa(self.texto), hexa(json.dumps(opcoes))]]

    def correr(self) -> bool:
        no = self

        class Cliente:
            identificado = True  # KAM-394: os dados do cliente nao sao daqui
            def __init__(self):
                no.nascidos += 1
                self.contacto, self.escritas = f"c{no.nascidos}", []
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
                  "clientes": self.clientes, "sql": self.sql,
                  "kubectl": lambda *a, **_: mock.Mock(stdout=self.flags[int(a[4][-1])], returncode=0),
                  "pods_de": lambda _: [f"pod/agr-{n}" for n in range(len(self.flags))],
                  "um": lambda t: str(sum(f"'{c}'" in t for c, *_ in self.feitas.values())),
                  "esperar": lambda f, _s=0: f(), "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_a_consulta"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_deixa_duas_encomendas_com_uma_declarada(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([d for _, _, d in no.feitas.values()], [0, 1])
        # So o contacto sem encomendas fica para a limpeza do G2: o outro a base nao deixa apagar.
        self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_cada_defeito_reprova_no_seu_passo(self) -> None:
        for defeito, passo in (("outra cobranca", "retomar o pagamento"), ("declara todas", "o pagamento declarado"),
                               ("mostra o enc de outro", "o de outra pessoa (enc)"),
                               ("mostra o pagar de outro", "o de outra pessoa (pagar)"),
                               ("mostra o pago de outro", "o de outra pessoa (pago)")):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_com_um_pod_sem_a_flag_nao_encomenda_nada(self) -> None:
        no = No(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual(no.feitas, {})


if __name__ == "__main__":
    unittest.main()
