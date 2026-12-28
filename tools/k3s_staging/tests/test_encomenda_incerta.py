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
    """O no falso: a falha posta na base, o COM que ela para, e o Assistente. `defeito` e o que se parte."""

    def __init__(self, defeito: str = "", flag: str = "ligada") -> None:
        self.defeito, self.flag = defeito, flag
        self.preso, self.demora, self.solto = False, False, threading.Event()
        self.clientes: list = []
        self.todos: list = []
        self.emitidos: dict[str, bool] = {}
        self.actual = None

    def kubectl(self, *_args, entrada: str = "", **_):
        if "q:prender" in entrada and self.defeito != "nao prende":
            self.solto.clear()
            self.demora = "medicao_440()" in entrada
            self.preso = True
            self.solto.wait(5)
        return mock.Mock(stdout=self.flag, returncode=0)

    def sql(self, texto: str):
        c = next((c for c in self.todos if f"'{c.contacto}'" in texto), self.actual)
        if "q:soltar" in texto:
            self.preso = self.defeito == "nao solta"
            self.solto.set()
            return []
        if "q:cobrancas" in texto:
            return [[c.numero, "1", "0"]] if c.encomendas else []
        if "q:verificacao" in texto:
            return [[t.encode().hex(), json.dumps([{"id": i, "titulo": i} for i in b]).encode().hex()] for t, b in c.ditas]
        return [["r", c.texto.encode().hex(), json.dumps([{"id": i, "titulo": i} for i in c.opcoes]).encode().hex()]]

    def um(self, texto: str) -> str:
        if "q:presa" in texto:
            return "1" if self.preso else "0"
        if "q:restos" in texto:
            return "3" if self.defeito == "deixa os trigger" else "0"
        if "q:a-meio" in texto or "q:cortar" in texto:
            a_meio = self.actual.pendente
            if a_meio and "q:cortar" in texto:
                self.actual.pendente = False
                self.nao_ficou(self.actual)
            return "1" if a_meio else "0"
        if "q:a-espera" in texto:
            # So se pergunta depois do toque: a encomenda que ninguem cortou fecha-se.
            self.fechar(self.actual)
            return "0"
        if "interval" in texto:
            return "2026-12-27 21:00:00+00"
        return str(sum(c.encomendas for c in self.todos if f"'{c.contacto}'" in texto))

    def fechar(self, c) -> None:
        if c.pendente:
            c.pendente = False
            self.ficou(c)

    def ficou(self, c) -> None:
        c.encomendas = 1
        numero = "TROCADO1" if self.defeito == "outro numero" else c.numero
        dita = (f"Já confirmei: o seu pedido ficou registado. O número é {numero}.", [])
        if self.defeito == "so o pagamento":
            c.ditas.append((f"Pedido n.º {numero}: para pagar, transfira.", []))
        elif self.defeito != "calado":
            c.ditas += [dita] * (2 if self.defeito == "duas mensagens" else 1)

    def nao_ficou(self, c) -> None:
        botao = "confirm:c2" if self.defeito == "outro botao" else "confirm:c1"
        c.ditas.append(("Já confirmei: o seu pedido não ficou registado.", [botao]))

    def receber(self, c, mensagem) -> None:
        if mensagem["type"] == "text":
            c.texto, c.opcoes = "O seu pedido.", ["confirm:c1"]
            return
        c.opcoes = []
        if self.preso:
            if self.demora:
                c.pendente = self.defeito != "nao chega ao COM"
            elif self.defeito == "grava com a base presa":
                c.encomendas = 1
            elif self.defeito != "calado com a base presa":
                self.nao_ficou(c)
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
                if no.defeito == "responde devagar" and self.pendente:
                    # Como em `staging` a 2026-12-28: a resposta chega com a encomenda ja fechada, se ninguem a cortou.
                    time.sleep(0.2)
                    no.fechar(self)

        def esperar(condicao, segundos=0):
            limite = time.monotonic() + (0.5 if segundos in (20, 75) else 0)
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
    def test_mede_as_tres_falhas_e_tira_as(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(([c.encomendas for c in no.todos], no.clientes, no.preso), ([1, 1, 1], [], False))

    def test_o_numero_dito_so_pelas_instrucoes_para_pagar_tambem_serve(self) -> None:
        no = No("so o pagamento")
        self.assertTrue(no.correr(), no.emitidos)

    def test_um_assistente_lento_nao_tira_o_tempo_ao_corte(self) -> None:
        no = No("responde devagar")
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual([c.encomendas for c in no.todos], [1, 1, 1])

    def test_cada_defeito_reprova_no_seu_passo_e_a_falha_tira_se(self) -> None:
        for defeito, passo in (
            ("passa a um colega", "a base presa: a duvida"), ("nao chega ao COM", "cortada a meio: a falha"),
            ("calado", "o numero sem o cliente escrever"), ("duas mensagens", "o numero sem o cliente escrever"),
            ("outro numero", "o numero sem o cliente escrever"), ("outro botao", "a base presa: nao ficou registado"),
            ("duplica", "a base presa: o mesmo carrinho confirmado"),
            ("grava com a base presa", "a base presa: o COM desistiu"),
            ("calado com a base presa", "a base presa: nao ficou registado"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertEqual([p for p, ok in no.emitidos.items() if not ok], [passo])
                self.assertFalse(no.preso)

    def test_sem_a_flag_ou_sem_a_falha_nao_se_confirma_nada(self) -> None:
        for no in (No(flag=""), No("nao prende")):
            self.assertFalse(no.correr())
            self.assertEqual([c.encomendas for c in no.todos if c.encomendas], [])

    def test_uma_falha_que_nao_se_tira_reprova(self) -> None:
        for defeito in ("nao solta", "deixa os trigger"):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos["a falha tirada"])


if __name__ == "__main__":
    unittest.main()
