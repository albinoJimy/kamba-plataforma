"""Os dados do cliente em `staging` (KAM-394): o guiao sobre o do G2 e o veredicto, com um no falso."""

from __future__ import annotations

import base64
import json
import secrets
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, conversa, dados_do_cliente, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = dados_do_cliente.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_dados()\n", texto)
        self.assertIn("contact_details", jornada.LIMPEZA)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                dados_do_cliente.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            dados_do_cliente.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


BOTOES_DO_NUMERO = [("Usar este número", "dados:numero:whatsapp"), ("Outro número", "dados:numero:outro")]


class No:
    """O no falso: um Assistente que pergunta e um COM que guarda. `falha` e o que se parte."""

    def __init__(self, falha: str = "", *, flag: str = "ligada") -> None:
        self.falha, self.flag = falha, flag
        self.dados: dict[str, list] = {}
        self.escrito: list[str] = []
        self.texto, self.opcoes = "", []
        self.pedidos = self.encomendas = 0
        self.guardados: list[dict] = []
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *args, **__):
        if "logs" in args:
            return mock.Mock(stdout="linha " + (self.escrito[-1] if self.falha == "registos" and "p2" in args else ""), returncode=0)
        return mock.Mock(stdout=self.flag, returncode=0)

    def no_pod(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        if pedido["rota"].endswith("save-customer-detail"):
            self.guardados.append(pedido["corpo"])
            return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": {"guardado": True}}}), returncode=0)
        falta = ["nome"] if self.falha == "falta" else [c for c in ("nome", "numero") if c not in self.dados]
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": {"falta": falta}}}), returncode=0)

    def diz(self, texto: str, *opcoes) -> None:
        self.texto, self.opcoes = texto, list(opcoes)

    def receber(self, mensagem) -> None:
        carrinho_a_vista = ("Total: 6 000 Kz", ("Confirmar", "confirm:1"), ("Cancelar", "cancelar"))
        if mensagem["type"] == "interactive":
            ident = mensagem["interactive"]["button_reply"]["id"]
            if ident == "dados:apagar:sim":
                self.pedidos += self.falha != "pedido"
                if self.falha == "apagar":
                    self.dados = {}
                return self.diz("Ficou registado.")
            self.dados["numero"] = ["numero", "whatsapp", "f"]
            return self.diz(*carrinho_a_vista)
        dito = mensagem["text"]["body"]
        self.escrito.append(dito)
        if "comprar" in dito:
            self.encomendas += self.falha == "encomenda"
            if self.falha == "com o botao":
                return self.diz(*carrinho_a_vista)
            return self.diz("Total: 6 000 Kz\nPreciso do seu nome. Como se chama?", ("Alterar", "cart:rever:1"), ("Cancelar", "cancelar"))
        if dito == "12345":
            if self.falha == "validar":
                self.dados["nome"] = ["nome", "dado", "t"]
            return self.diz("Preciso do nome por letras. Como se chama?")
        if dito.startswith("Teste "):
            self.dados["nome"] = ["nome", "dado", "f" if self.falha == "claro" else "t"]
            return self.diz("Este número?", *BOTOES_DO_NUMERO)
        if dito.startswith("apaguem"):
            return self.diz("Quer apagar?", ("Apagar os dados", "dados:apagar:sim"), ("Não apagar", "dados:apagar:nao"))
        return self.diz("Está bem.")

    def sql(self, texto: str):
        if "q:ficha" in texto:
            return sorted(self.dados.values())
        if "q:carrinho" in texto:
            opcoes = [{"id": i, "titulo": t} for t, i in self.opcoes]
            return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]
        return []

    def um(self, texto: str) -> str:
        if "q:conversa" in texto:
            return "1" if "[dados do cliente]" in texto else str(int(self.falha == "conversa"))
        if "q:direitos" in texto:
            return str(self.pedidos)
        return str(self.encomendas)

    def espaco(self) -> dict:
        no = self

        class Cliente:
            contacto = "c"

            def __init__(self):
                self.escritas = []

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "time": time, "secrets": secrets, "ESPACO": "e",
                  "ESPEC": {"lancador": []}, "TENANT": "t", "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente,
                  "kubectl": self.kubectl, "pods_de": lambda _: ["p1", "p2"], "no_pod": self.no_pod, "sql": self.sql, "um": self.um,
                  "esperar": lambda f, _s=0: f(), "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + dados_do_cliente.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        return espaco

    def correr(self) -> bool:
        try:
            self.espaco()["medir_os_dados"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertIn("regista o pedido", no.emitidos)
        self.assertEqual(no.guardados, [], "aqui e o cliente que da os dados")

    def test_cada_defeito_reprova(self) -> None:
        for falha, passo in (
            ("encomenda", "pergunta o nome antes de encomendar"), ("com o botao", "pergunta o nome antes de encomendar"), ("validar", "um nome so com numeros nao serve"),
            ("claro", "guarda o nome cifrado e pergunta pelo numero"), ("conversa", "o nome nao fica na conversa"),
            ("registos", "o nome nao sai nos registos"), ("falta", "nao se pergunta outra vez"),
            ("apagar", "regista o pedido"), ("pedido", "regista o pedido"),
        ):
            with self.subTest(falha):
                no = No(falha)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_sem_a_flag_nao_muda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.dados, {})

    def test_as_outras_medicoes_dao_os_dados_antes_uma_vez(self) -> None:
        """Sem isto, a `pagamento` e a `consulta` tocavam em «Confirmar» e recebiam a pergunta do nome."""
        for flag, campos in (("ligada", ["nome", "numero"]), ("", [])):
            with self.subTest(flag=flag):
                no = No(flag=flag)
                espaco = no.espaco()
                cliente = espaco["Cliente"]()
                for _ in range(2):
                    espaco["escrever"](cliente, "quero comprar carregador")
                self.assertEqual([g["campo"] for g in no.guardados], campos)


if __name__ == "__main__":
    unittest.main()
