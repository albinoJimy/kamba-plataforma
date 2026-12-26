"""O carrinho em `staging` (KAM-392): o guiao sobre o do G2, o veredicto e a reposicao do preco com um no falso."""

from __future__ import annotations

import base64
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, carrinho, conversa, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
NOMES = {"stg-cabo": "Cabo USB tipo C", "stg-carregador": "Carregador de parede"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = carrinho.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_carrinho()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                carrinho.guiao("staging", ["k"], CONFIGURACAO)

    def test_o_que_sai_por_evento_nao_passa_por_resposta(self) -> None:
        """Nos guioes que compram, as instrucoes de pagamento podem chegar entre a resposta e a leitura dela."""
        fonte = Path(__file__).resolve().parents[3] / "services/agr/src/kamba_agr/eventos/notificacao.py"
        accao = re.search(r'^ACCAO_AO_CLIENTE: Final = "(\w+)"$', fonte.read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(accao, "a chave dos avisos mudou de sitio: reveja a `dizer`")
        dizer = carrinho.MEDICAO.split("def dizer(")[1].split("\ndef ")[0]
        self.assertIn(f"AND chave NOT LIKE '%%:{accao[1]}%%' ORDER BY criado_at DESC LIMIT 1", dizer)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            carrinho.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def hexa(texto: str) -> str:
    return texto.encode().hex()


class No:
    """O no falso: uma oferta com preco, e um Assistente que obedece (ou nao) ao preco e aos botoes."""

    def __init__(self, *, flag="ligada", encomenda=False, cala=False, tira=True, intruso=False, revisao="desligada",
                 imagem_compra=False) -> None:
        self.flag, self.encomenda, self.cala, self.tira, self.intruso = flag, encomenda, cala, tira, intruso
        self.revisao, self.imagem_compra = revisao, imagem_compra
        self.preco, self.precos_postos = 250_000, []
        self.linhas: dict[str, int] = {}
        self.versao, self.mostrado, self.pedidos = 1, 0, 0
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *pedido, **__):
        da_revisao = "KAMBA_REVISAO_DA_ENCOMENDA" in " ".join(map(str, pedido))
        return mock.Mock(stdout=self.revisao if da_revisao else self.flag, returncode=0)

    def no_pod(self, _servico, _codigo, entrada):
        corpo = json.loads(entrada)["corpo"]
        if "preco_minor" in corpo:
            self.preco = int(corpo["preco_minor"])
            self.precos_postos.append(self.preco)
            if self.intruso and len(self.precos_postos) == 1:
                self.preco = 777_000
        valor = {"versao": "v", "precoTipo": "fixo", "precoMinor": str(self.preco)}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def resumo(self, aviso="") -> None:
        precos = {"stg-cabo": self.preco, "stg-carregador": 600_000}
        total = sum(precos[s] * q for s, q in self.linhas.items())
        self.mostrado = total
        self.texto = "\n".join([aviso, *(NOMES[s] for s in self.linhas),
                                "Total: " + f"{total // 100:,}".replace(",", "\u00a0") + "\u00a0Kz"])
        self.opcoes = [("Confirmar", f"confirm:{self.versao}"), ("Mudar carrinho", "mudar"), ("Cancelar", "cancelar")]
        if self.revisao == "ligada":
            self.opcoes[1] = ("Alterar", "rever")

    def receber(self, mensagem) -> None:
        dito = mensagem.get("text", {}).get("body") or mensagem.get("image", {}).get("caption")
        if dito:
            self.linhas.update({"stg-carregador": 1} if "carregador" in dito else {"stg-cabo": 2})
            self.versao += 1
            return self.resumo()
        if mensagem["type"] == "image":
            if self.imagem_compra:
                self.linhas["stg-cabo"] += 2
                return self.resumo()
            self.texto, self.opcoes = "Por aqui só consigo ler mensagens escritas.", []
            return None
        toque = mensagem["interactive"]
        ident = toque[toque["type"]]["id"]
        if ident == "rever":
            self.texto, self.opcoes = "O que quer alterar?", [("Carrinho", "mudar")]
        elif ident == "mudar":
            self.texto, self.opcoes = "O que quer mudar?", [("Tirar um artigo", "remover")]
        elif ident == "remover":
            self.texto, self.opcoes = "Que artigo?", [(NOMES[s], s) for s in self.linhas]
        elif ident in self.linhas:
            if self.tira:
                del self.linhas[ident]
            self.versao += 1
            self.resumo()
        elif ident != f"confirm:{self.versao}":
            self.resumo("Essa confirmação já não está válida.")
        elif self.encomenda or self.mostrado == self.preco * 2:
            self.pedidos += 1
            self.texto, self.opcoes = "Pedido registado.", []
        else:
            self.versao += 1
            self.resumo("" if self.cala else "O preço mudou desde que lhe mostrei.")
        return None

    def sql(self, _texto):
        opcoes = [{"id": i, "titulo": t} for t, i in self.opcoes]
        return [["r", hexa(self.texto), hexa(json.dumps(opcoes))]]

    def correr(self) -> bool:
        no = self

        class Cliente:
            def __init__(self):
                self.contacto, self.escritas = "c", []

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(mensagem)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl,
                  "no_pod": self.no_pod, "sql": self.sql, "um": lambda _t: str(self.pedidos),
                  "esperar": lambda f, _s=0: f(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_o_carrinho"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_repoe_o_preco_e_nao_encomenda(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.precos_postos, no.pedidos), ([260_000, 250_000], 0))

    def test_cada_defeito_reprova_e_o_preco_volta_na_mesma(self) -> None:
        for passo, no in (("remover pela lista", No(tira=False)), ("o preco que mudou", No(encomenda=True)),
                          ("a imagem nao compra", No(imagem_compra=True)), ("o preco que mudou", No(cala=True))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertEqual(no.preco, 250_000)

    def test_com_a_revisao_da_encomenda_vai_pelo_alterar(self) -> None:
        no = No(revisao="ligada")
        self.assertTrue(no.correr(), no.emitidos)

    def test_nao_desfaz_a_escolha_de_outra_mao(self) -> None:
        no = No(intruso=True)
        self.assertFalse(no.correr())
        self.assertEqual((no.preco, no.precos_postos), (777_000, [260_000]))

    def test_sem_a_flag_nao_muda_nada(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.precos_postos, no.linhas), ([], {}))


if __name__ == "__main__":
    unittest.main()
