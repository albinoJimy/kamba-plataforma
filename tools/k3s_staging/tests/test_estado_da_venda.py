"""O estado da venda em `staging` (KAM-416): o guiao sobre o do G2 e o veredicto, com um no falso."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, conversa, estado_da_venda, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = estado_da_venda.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_estado()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                estado_da_venda.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            estado_da_venda.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um Assistente que guarda o passo. `defeito` e o texto cujo turno grava o que nao devia."""

    def __init__(self, defeito: str = "", *, flag: str = "ligada", sem_historia: bool = False) -> None:
        self.defeito, self.flag = defeito, flag
        self.estados: dict[str, str] = {}
        self.passos: list[str] = []
        self.sem_historia = sem_historia
        self.feitas: list[str] = []
        self.opcoes: list[str] = []
        self.clientes: list = []
        self.emitidos: dict[str, bool] = {}

    def receber(self, contacto: str, mensagem) -> None:
        self.opcoes = []
        if mensagem["type"] != "text":
            dito = mensagem["interactive"]["button_reply"]["id"]
            self.feitas.append(contacto)
            passo = "pagamento_pendente"
        else:
            dito = mensagem["text"]["body"]
            passo = {"quero comprar carregador": "revisao_da_encomenda", "cancelar": "cancelamento",
                     "ja paguei": "pagamento_em_verificacao"}.get(dito)
            if passo == "revisao_da_encomenda":
                self.opcoes = ["confirm:c1"]
        if dito == self.defeito:
            passo = "atendimento_inicial"
        if passo:
            self.estados[contacto] = passo
            # O `confirm:` guarda a confirmacao; que se esta a espera do pagamento di-lo a encomenda.
            self.passos.append("confirmacao_da_encomenda" if passo == "pagamento_pendente" else passo)

    def sql(self, _texto):
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", "", json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        if "q:abandono" in texto:
            return "0"
        if "q:passos" in texto:
            return self.passos[-1] if self.sem_historia else ",".join(self.passos)
        contacto = texto.split("contact_id = '")[1].split("'")[0]
        return self.estados[contacto] if "q:estado" in texto or "q:guardado" in texto else str(self.feitas.count(contacto))

    def correr(self) -> bool:
        no = self

        class Cliente:
            identificado = True  # KAM-394: os dados do cliente nao sao daqui

            def __init__(self):
                self.contacto, self.escritas = f"c{len(no.estados) + 1}", []
                no.estados[self.contacto] = "atendimento_inicial"
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(self.contacto, mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t", "TRACO": "x",
                  "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente, "clientes": self.clientes,
                  "sql": self.sql, "um": self.um, "kubectl": lambda *_, **__: mock.Mock(stdout=self.flag, returncode=0),
                  "esperar": lambda f, _s=0: f(), "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + estado_da_venda.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_o_estado"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_so_o_da_encomenda_fica(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_cada_turno_que_grava_o_errado_reprova_no_seu_passo(self) -> None:
        for defeito, passo in (
            ("quero comprar carregador", "o resumo da encomenda"),
            ("cancelar", "a venda cancelada"),
            ("a que horas abrem?", "uma pergunta sobre a loja nao mexe na venda"),
            ("confirm:c1", "a encomenda espera o pagamento"),
            ("ola", "um ola nao apaga a encomenda"),
            ("ja paguei", "o cliente disse que pagou"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_so_o_ultimo_passo_guardado_reprova(self) -> None:
        no = No(sem_historia=True)
        self.assertFalse(no.correr())
        self.assertFalse(no.emitidos["os passos da compra por ordem"], no.emitidos)

    def test_com_a_flag_desligada_nao_encomenda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual(no.feitas, [])


if __name__ == "__main__":
    unittest.main()
