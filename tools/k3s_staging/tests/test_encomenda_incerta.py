"""A encomenda incerta em `staging` (KAM-440): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import threading
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, encomenda_incerta, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
A_CONFIRMAR = "Estou a confirmar se o seu pedido ficou registado, e digo-lhe aqui."


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = encomenda_incerta.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("        medir_a_encomenda_incerta()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                encomenda_incerta.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            encomenda_incerta.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a oferta presa, o COM que espera por ela, e o Assistente. `defeito` e o que se parte."""

    def __init__(self, defeito: str = "", flag: str = "ligada") -> None:
        self.defeito, self.flag = defeito, flag
        self.preso, self.solto = False, threading.Event()
        self.clientes: list = []
        self.todos: list = []
        self.emitidos: dict[str, bool] = {}
        self.actual = None

    def kubectl(self, *_args, entrada: str = "", **_):
        if "q:prender" in entrada and self.defeito != "nao prende":
            self.solto.clear()
            self.preso = True
            self.solto.wait(5)
        return mock.Mock(stdout=self.flag, returncode=0)

    def sql(self, texto: str):
        c = next((c for c in self.todos if f"'{c.contacto}'" in texto), self.actual)
        if "q:cortar" in texto:
            self.actual.pendente = False
            self.actual.ditas.append(("Já confirmei: o seu pedido não ficou registado.", ["confirm:c1"]))
            if self.defeito == "outro botao":
                self.actual.ditas[-1] = (self.actual.ditas[-1][0], ["confirm:c2"])
            return []
        if "q:soltar" in texto:
            self.preso = self.defeito == "nao solta"
            self.solto.set()
            if self.actual is not None and self.actual.pendente:
                self.actual.pendente, self.actual.encomendas = False, 1
                numero = "TROCADO1" if self.defeito == "outro numero" else self.actual.numero
                dita = (f"Já confirmei: o seu pedido ficou registado. O número é {numero}.", [])
                if self.defeito == "so o pagamento":
                    self.actual.ditas.append((f"Pedido n.º {numero}: para pagar, transfira.", []))
                elif self.defeito != "calado":
                    self.actual.ditas += [dita] * (2 if self.defeito == "duas mensagens" else 1)
            return []
        if "q:cobrancas" in texto:
            return [[c.numero, "1", "0"]] if c.encomendas else []
        if "q:verificacao" in texto:
            return [[t.encode().hex(), json.dumps([{"id": i, "titulo": i} for i in b]).encode().hex()] for t, b in c.ditas]
        return [["r", c.texto.encode().hex(), json.dumps([{"id": i, "titulo": i} for i in c.opcoes]).encode().hex()]]

    def um(self, texto: str) -> str:
        if "q:presa" in texto:
            return "1" if self.preso else "0"
        if "q:a-espera" in texto:
            return "1" if self.actual.pendente else "0"
        return str(sum(c.encomendas for c in self.todos if f"'{c.contacto}'" in texto))

    def receber(self, c, mensagem) -> None:
        if mensagem["type"] == "text":
            c.texto, c.opcoes = "O seu pedido.", ["confirm:c1"]
            return
        c.opcoes = []
        if self.preso:
            c.pendente = self.defeito != "nao chega ao COM"
            c.texto = A_CONFIRMAR if self.defeito != "passa a um colega" else "Vou passar a um colega."
        else:
            c.encomendas = 2 if self.defeito == "duplica" else 1
            c.texto = "Pedido registado."

    def correr(self) -> bool:
        no = self

        class Cliente:
            identificado = True

            def __init__(self):
                self.contacto, self.escritas, self.numero = f"c{len(no.todos)}", [], f"K7Q2M9X{len(no.todos)}"
                self.encomendas, self.pendente, self.ditas = 0, False, []
                self.texto, self.opcoes = "", []
                no.clientes.append(self)
                no.todos.append(self)

            def consentir(self, _texto):
                no.actual = self

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(self, mensagem)

            def exigir_saida(self, _rotulo):
                pass

        def esperar(condicao, segundos=0):
            limite = time.monotonic() + (0.5 if segundos == 20 else 0)
            while not (visto := condicao()) and time.monotonic() < limite:
                time.sleep(0.01)
            return visto

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": [], "admin": "a", "base": "b"},
                  "TENANT": "t", "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "kubectl": self.kubectl, "time": time,
                  "pods_de": lambda _: ["pod/agr-0"], "esperar": esperar,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + encomenda_incerta.PECAS, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_a_encomenda_incerta"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_as_duas_falhas_e_solta_a_oferta(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(([c.encomendas for c in no.todos], no.clientes, no.preso), ([1, 1], [], False))

    def test_o_numero_dito_so_pelas_instrucoes_para_pagar_tambem_serve(self) -> None:
        no = No("so o pagamento")
        self.assertTrue(no.correr(), no.emitidos)

    def test_cada_defeito_reprova_no_seu_passo_e_a_oferta_solta_se(self) -> None:
        for defeito, passo in (
            ("passa a um colega", "depois da escrita: a duvida"), ("nao chega ao COM", "depois da escrita: a falha"),
            ("calado", "o numero sem o cliente escrever"), ("duas mensagens", "o numero sem o cliente escrever"),
            ("outro numero", "o numero sem o cliente escrever"), ("outro botao", "nao ficou registado"),
            ("duplica", "o mesmo carrinho confirmado"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertEqual([p for p, ok in no.emitidos.items() if not ok], [passo])
                self.assertFalse(no.preso)

    def test_sem_a_flag_ou_sem_a_tranca_nao_se_confirma_nada(self) -> None:
        for no in (No(flag=""), No("nao prende")):
            self.assertFalse(no.correr())
            self.assertEqual([c.encomendas for c in no.todos if c.encomendas], [])

    def test_uma_oferta_que_nao_se_solta_reprova(self) -> None:
        no = No("nao solta")
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["a oferta solta"])


if __name__ == "__main__":
    unittest.main()
