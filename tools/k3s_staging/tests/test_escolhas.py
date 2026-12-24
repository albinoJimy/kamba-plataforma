"""As escolhas em `staging` (KAM-458): o guiao sobre o do G2, o veredicto e a reposicao do modelo com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, conversa, escolhas, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
NOMES = {"stg-mate": "Película mate", "stg-vidro": "Película de vidro", "stg-carregador": "Carregador de parede"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = escolhas.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_as_escolhas()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                escolhas.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            escolhas.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def hexa(texto: str) -> str:
    return texto.encode().hex()


class No:
    """O no falso: um Assistente com o tradutor, um LiteLLM que se para, e uma encomenda por «Confirmar»."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada")) -> None:
        self.defeito, self.flags = defeito, list(flags)
        self.replicas, self.escalas = 1, []
        self.pedidos: list[tuple[str, str]] = []
        self.a_vista, self.carrinho = "", ""
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.nascidos = 0

    def kubectl(self, *args, **_):
        saida = ""
        if "scale" in args:
            self.replicas = int(args[-1].split("=")[1])
            self.escalas.append(self.replicas)
        elif "get" in args:
            saida = "1"
        elif "exec" in args:
            saida = self.flags[int(args[4][-1])]
        elif "logs" in args:
            linhas = [{"outcome": "escolha", "tenant_id": "t", "error_code": c}
                      for c in ("resultados_toque", "quantidades_toque")]
            saida = "nao e json\n" + "\n".join(json.dumps(x) for x in linhas if self.defeito != "sem contagem")
        return mock.Mock(stdout=saida, returncode=0)

    def pods_de(self, nome):
        if nome == "litellm":
            return ["pod/l"] * self.replicas
        return [f"pod/agr-{n}" for n in range(len(self.flags))]

    def lista(self) -> None:
        self.texto = "Películas"
        self.opcoes = [(NOMES[s], f"opt:{s}") for s in ("stg-mate", "stg-vidro")] + [("Ver mais", "mais:x")]

    def artigo(self, sku) -> None:
        self.a_vista, self.texto = sku, NOMES[sku]
        self.opcoes = [(str(n), f"qty:{sku}:{n}") for n in (1, 2)]

    def receber(self, contacto, mensagem) -> None:
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if not self.replicas:
                self.texto, self.opcoes = "Menu", [("Pedido", "menu:pedido")]
            elif "carregador" in dito:
                self.artigo("stg-carregador")
            else:
                self.lista()
            return
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if not self.replicas and self.defeito == "toque no menu":
            self.texto, self.opcoes = "Menu", [("Pedido", "menu:pedido")]
        elif ident.startswith("mais:"):
            self.lista()
        elif ident.startswith("opt:"):
            self.artigo("stg-carregador" if self.defeito == "abre outro" else ident[4:])
        elif ident.startswith("qty:"):
            self.carrinho = self.a_vista if self.defeito == "compra o que esta a vista" else ident.split(":")[1]
            self.texto, self.opcoes = NOMES[self.carrinho] + "\nTotal: 1 000 Kz", [("Confirmar", "confirm:c1")]
        else:
            if self.defeito == "duas encomendas" or not any(c == contacto for c, _ in self.pedidos):
                self.pedidos.append((contacto, self.carrinho))
            self.texto = "Pedido registado."

    def sql(self, texto):
        if "q:reservado" in texto:
            return [[str(n), sku, "1"] for n, (c, sku) in enumerate(self.pedidos) if f"'{c}'" in texto]
        opcoes = [{"id": i, "titulo": t} for t, i in self.opcoes]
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
                  "clientes": self.clientes, "kubectl": self.kubectl, "pods_de": self.pods_de, "sql": self.sql,
                  "um": lambda t: str(sum(f"'{c}'" in t for c, _ in self.pedidos)),
                  "esperar": lambda f, _s=0: f(),
                  "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + escolhas.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_as_escolhas"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_o_modelo_e_deixa_so_uma_encomenda(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual(no.escalas, [0, 1])
        self.assertEqual([s for _, s in no.pedidos], ["stg-mate"])
        # So os contactos sem encomenda ficam para a limpeza do G2: o outro a base nao deixa apagar.
        self.assertEqual(len(no.clientes), 2)

    def test_cada_defeito_reprova_no_seu_passo_e_o_modelo_volta(self) -> None:
        for defeito, passo in (("toque no menu", "o 'ver mais' sem modelo"), ("duas encomendas", "a encomenda"),
                               ("abre outro", "o artigo sem modelo"),
                               ("compra o que esta a vista", "o artigo da quantidade antiga"), ("sem contagem", "a contagem")):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual((no.escalas, no.replicas), ([0, 1], 1))
                com_encomenda = {c for c, _ in no.pedidos}
                self.assertFalse(com_encomenda & {c.contacto for c in no.clientes})

    def test_com_um_pod_sem_a_flag_nao_muda_nada(self) -> None:
        no = No(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual((no.escalas, no.pedidos), ([], []))


if __name__ == "__main__":
    unittest.main()
