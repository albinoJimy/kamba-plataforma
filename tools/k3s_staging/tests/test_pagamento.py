"""O meio de pagamento em `staging` (KAM-400): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
LISTA = "transferencia,multicaixa_express,numerario_loja,numerario_entrega"
NUMERO = "K7Q2M9X0"
METODOS = {"transferencia": "manual", "numerario_loja": "cod"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = pagamento.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_meio()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                pagamento.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            pagamento.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a loja de ensaio, um cliente e o Assistente, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, antes=(False, False), agr=("ligada", "ligada")) -> None:
        self.defeito, self.agr = defeito, agr
        self.numerario = {"chave": "pagamento.numerario_loja", "valor": antes[0], "daLoja": antes[1], "versao": 0}
        self.meio, self.cobrancas = "", []
        self.saidas: list[str] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []

    def com(self, rota, **corpo):
        if rota.endswith("store-settings"):
            return {"itens": [dict(self.numerario), {"chave": "atendimento.silencio_dono_min", "valor": 30}]}
        assert corpo["versao"] == self.numerario["versao"], corpo
        valor = corpo["valor"]
        if self.defeito != "nao repoe" or self.numerario["versao"] < 2:
            self.numerario.update(valor=bool(valor), daLoja=valor is not None, versao=corpo["versao"] + 1)
        return self.numerario

    def perguntar(self) -> None:
        self.texto = "Como quer pagar?"
        self.opcoes = ["meio:transferencia:c1", "meio:numerario_loja:c1"]

    def cobrar(self, meio: str) -> None:
        if self.cobrancas and self.defeito != "duas activas":
            self.cobrancas[-1][1] = "cancelada"
        self.meio = meio
        self.cobrancas.append([METODOS[meio], "emitida"])
        if self.defeito != "sem instrucoes":
            self.saidas.append("Pague em numerário na loja, quando for levantar o seu pedido." if meio == "numerario_loja"
                               else f"Transfira para a conta. Pedido {NUMERO}")

    def receber(self, mensagem) -> None:
        self.opcoes = []
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "comprar" in dito:
                um_so = not self.numerario["valor"] and self.defeito != "nao diz o meio"
                self.texto = "Total: 3 000 Kz." + (" Forma de pagamento: transferência bancária." if um_so else "")
                self.opcoes = ["confirm:c1"]
            elif "paguei" in dito:
                self.texto, self.cobrancas[-1][1] = "Obrigado.", "pendente_confirmacao"
            elif self.defeito == "o texto escolhe":
                self.cobrar("transferencia")
            else:
                self.perguntar()
            return
        toque = mensagem["interactive"]
        prefixo, meio, *_ = [*toque[toque["type"]]["id"].split(":"), ""]
        if prefixo == "confirm":
            self.perguntar()
            if self.defeito == "encomenda antes":
                self.cobrar("transferencia")
        elif self.numerario["valor"] or self.defeito == "muda para o desligado":
            self.texto = "A forma de pagamento deste pedido passou a ser transferência bancária."
            self.cobrar(meio)
        else:
            self.texto = "Essa forma de pagamento já não está disponível."

    def sql(self, texto):
        if "q:meios" in texto:
            cobrancas = ",".join(":".join(c) for c in self.cobrancas)
            return [[NUMERO, self.meio, cobrancas]] if self.meio else []
        if "q:saidas" in texto:
            return [[s.encode().hex()] for s in self.saidas]
        if "q:confirmar" in texto:
            if self.defeito == "sem confirmador":
                return []
            self.saidas.append(f"Recebemos o seu pagamento.\nPedido: {NUMERO}\nValor recebido: 3 000 Kz\nO pedido está pago"
                               if self.defeito != "aviso antigo" else "Recebemos o seu pagamento.")
            return [["confirma", ""]]
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        if "q:encomendas" in texto:
            return "1" if self.meio else "0"
        return "300000" if "q:total" in texto else "2026-12-24"

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c1"

            def __init__(self):
                self.escritas = []
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um,
                  "kubectl": lambda *a, **_: mock.Mock(stdout=self.agr[int(a[4][-1])], returncode=0),
                  "pods_de": lambda _: [f"pod/agr-{n}" for n in range(len(self.agr))],
                  "esperar": lambda f, _s=0: f(), "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco.update(no_com=self.com, flag_do_pod=lambda *_: LISTA)
        try:
            espaco["medir_o_meio"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_deixa_uma_encomenda_e_repoe_a_definicao(self) -> None:
        for antes in ((False, False), (True, True)):
            with self.subTest(antes=antes):
                no = No(antes=antes)
                self.assertTrue(no.correr(), no.emitidos)
                self.assertTrue(all(no.emitidos.values()), no.emitidos)
                self.assertEqual((no.numerario["valor"], no.numerario["daLoja"]), antes)
                # O contacto com encomenda nao fica para a limpeza do G2.
                self.assertEqual(no.clientes, [])

    def test_cada_defeito_reprova_no_seu_passo_e_a_definicao_volta(self) -> None:
        for defeito, passo in (("nao diz o meio", "um so meio"), ("encomenda antes", "a pergunta"),
                               ("o texto escolhe", "o meio escrito"), ("sem instrucoes", "as instrucoes do numerario"),
                               ("duas activas", "mudar de meio"), ("muda para o desligado", "o meio desligado"),
                               ("sem confirmador", "o dono confirma"), ("aviso antigo", "o aviso de pago")):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual((no.numerario["valor"], no.numerario["daLoja"]), (False, False))

    def test_uma_definicao_que_nao_volta_reprova(self) -> None:
        no = No("nao repoe")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["reposicao"])

    def test_com_um_pod_sem_a_flag_nao_encomenda_nada(self) -> None:
        no = No(agr=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual((no.meio, no.numerario["versao"]), ("", 0))


if __name__ == "__main__":
    unittest.main()
