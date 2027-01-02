"""O menu de entrada em `staging` (KAM-383): o guiao sobre o do G2 e o veredicto, com um no falso."""

from __future__ import annotations

import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, menu, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
CINCO = ["menu:comprar", "menu:procurar", "menu:pedido", "menu:loja", "menu:humano"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = menu.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_menu()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                menu.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            menu.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um Assistente com um carrinho e um pedido por cliente. `defeito` e o que se parte."""

    def __init__(self, defeito: str = "", *, flag: str = "ligada") -> None:
        self.defeito, self.flag = defeito, flag
        self.carrinho: set[str] = set()
        self.pedidos: dict[str, list[int]] = {}
        self.texto, self.opcoes = "", []
        self.a_vista = False
        self.clientes: list = []
        self.emitidos: dict[str, bool] = {}

    def responder(self, texto: str, *opcoes: str) -> None:
        # Como em `staging`: o numero e ficticio, a entrega recusa-se, e a lista so conta depois do `a_vista`.
        self.texto, self.opcoes, self.a_vista = texto, list(opcoes), False

    def ola(self, quem: str) -> None:
        por_pagar = quem in self.pedidos and (not self.pedidos[quem][1] or self.defeito == "pede outra vez")
        retoma = [["pagar:N1"] if por_pagar else [], ["cart:abrir:c"] if quem in self.carrinho else []]
        if self.defeito == "carrinho primeiro":
            retoma.reverse()
        ids = [*retoma[0], *retoma[1]]
        if not ids or self.defeito == "sem retoma":
            return self.responder("Escreva o nome", *CINCO[: 4 if self.defeito == "quatro" else 5])
        return self.responder("Tem o pedido N1, de 6 000 Kz, por pagar.", *[*ids, "menu:ver", "falar_com_humano"][:3])

    def receber(self, quem: str, mensagem) -> None:
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
        else:
            dito = next(v["id"] for v in mensagem["interactive"].values() if isinstance(v, dict))
        if dito == "ola":
            self.ola(quem)
        elif dito == "menu:ver":
            if self.defeito == "apaga":
                self.carrinho.discard(quem)
            do_carrinho = ["cart:abrir:c"] if quem in self.carrinho and self.defeito != "menu sem carrinho" else []
            self.responder("Escreva o nome", "menu:vende", *CINCO, *do_carrinho)  # KAM-670
        elif dito in ("quero comprar carregador", "cart:abrir:c"):
            if dito.startswith("quero"):
                self.carrinho.add(quem)
            self.responder("Carregador", *(["confirm:c"] if quem in self.carrinho else []))
        elif dito == "confirm:c":
            self.carrinho.discard(quem)
            self.pedidos[quem] = [1, 0]
            self.responder("Registado")
        elif dito == "pagar:N1":
            self.pedidos[quem][0] += self.defeito == "outra cobranca"
            self.responder("N1: 6 000 Kz")
        elif dito == "pago:N1":
            self.pedidos[quem][1] = 1
            self.responder("Obrigado")
        elif dito == "cancelar":
            self.carrinho.discard(quem)
            self.responder("Cancelado")
        elif dito == self.defeito or (dito == "comprar produtos" and not self.a_vista):
            self.responder("Escreva o nome", *CINCO)
        else:
            self.responder({
                "tem carregador?": "Carregador", "menu:comprar": "O que quer comprar?", "comprar produtos": "O que quer comprar?",
                "menu:procurar": "Que produto procura?", "menu:pedido": "Tem nenhum pedido por concluir", "menu:loja": "Abre as 8",
            }[dito])

    def sql(self, texto: str):
        if "q:a-vista" in texto:
            self.a_vista = "reply_id = 'r'" in texto
            return []
        if "q:cobrancas" in texto:
            quem = texto.split("contact_id = '")[1].split("'")[0]
            return [["N1", *map(str, self.pedidos[quem])]] if quem in self.pedidos else []
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto: str) -> str:
        return str(int(texto.split("contact_id = '")[1].split("'")[0] in self.pedidos))

    def correr(self) -> bool:
        no = self

        class Cliente:
            identificado = True  # KAM-394: os dados do cliente nao sao daqui

            def __init__(self):
                self.contacto, self.escritas = f"c{len(no.clientes) + 1}", []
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
                  "pods_de": lambda _s: ["agr-1", "agr-2"], "esperar": lambda f, _s=0: f(),
                  "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        partes = jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + menu.MEDICAO
        exec(partes, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_o_menu"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_so_o_da_encomenda_fica(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_cada_defeito_reprova_no_seu_passo(self) -> None:
        for defeito, passo in (
            ("quatro", "o menu das cinco opcoes"),
            ("tem carregador?", "o produto nao passa pelo menu"),
            ("menu:comprar", "a opcao menu:comprar"),
            ("menu:pedido", "a opcao menu:pedido"),
            ("menu:loja", "a opcao menu:loja"),
            ("comprar produtos", "a opcao por escrito"),
            ("sem retoma", "a retoma do carrinho"),
            ("apaga", "ver o menu"),
            ("menu sem carrinho", "ver o menu"),
            ("outra cobranca", "ver como pagar"),
            ("carrinho primeiro", "o pedido antes do carrinho"),
            ("pede outra vez", "quem disse que pagou nao le que pague"),
        ):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_com_a_flag_desligada_nao_encomenda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.pedidos, no.clientes), ({}, []))


if __name__ == "__main__":
    unittest.main()
