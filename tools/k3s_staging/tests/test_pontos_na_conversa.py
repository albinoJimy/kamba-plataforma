"""O ponto de levantamento na conversa, em `staging` (KAM-397): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, consulta, conversa, jornada, levantamento, pontos_na_conversa, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = pontos_na_conversa.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_pontos_na_conversa()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                pontos_na_conversa.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            pontos_na_conversa.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


def hexa(texto: str) -> str:
    return texto.encode().hex()


class No:
    """O no falso: um COM com os pontos e um Vendedor que os diz, cada um com um defeito possivel."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada")) -> None:
        self.defeito, self.flags = defeito, list(flags)
        self.pontos: dict[str, dict] = {"loja": {"id": "loja", "versao": 1, "nome": "Loja de ensaio", "activo": True,
                                                 "endereco": "Rua de Ensaio, 1", "horario": ["08:00-12:00"] * 7}}
        self.escolhido: dict[str, str] = {}
        #: `contacto: ponto` de cada encomenda.
        self.feitas: list[tuple[str, dict]] = []
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.nascidos = 0

    def activos(self) -> list[dict]:
        return [p for p in self.pontos.values() if p["activo"]]

    def dizer(self, ponto) -> str:
        return f"Levantar em: {ponto['nome']}\nMorada: {ponto['endereco']}\nHorário: todos os dias"

    def resumo(self, contacto) -> None:
        ponto = self.pontos.get(self.escolhido.get(contacto, ""))
        if ponto is None and (len(self.activos()) == 1 or self.defeito == "escolhe sozinho"):
            ponto = self.activos()[0]
        if ponto is None:
            self.texto, self.opcoes = "Onde quer levantar?", [f"ponto:{p['id']}" for p in self.activos()]
        else:
            self.escolhido[contacto] = ponto["id"]
            self.texto, self.opcoes = self.dizer(ponto), ["confirm:c1"]

    def receber(self, contacto, mensagem) -> None:
        if mensagem["type"] == "text":
            if "morada" in mensagem["text"]["body"]:
                self.texto, self.opcoes = self.dizer(self.activos()[0]), []
                if self.defeito == "sem morada":
                    self.texto = "Sou o assistente desta loja."
            else:
                self.resumo(contacto)
            return
        toque = mensagem["interactive"]
        prefixo, _, valor = toque[toque["type"]]["id"].partition(":")
        if prefixo == "ponto":
            self.escolhido[contacto] = valor
            self.resumo(contacto)
            return
        ponto = self.pontos[self.escolhido[contacto]]
        if not ponto["activo"] and self.defeito != "serve desligado":
            self.texto = "Esse ponto de levantamento já não está disponível."
            self.opcoes = [f"ponto:{p['id']}" for p in self.activos()]
            return
        self.feitas.append((contacto, self.pontos["norte"] if self.defeito == "guarda outro" else ponto))
        self.texto, self.opcoes = "Pedido registado.", []
        if self.defeito != "confirmacao calada":
            self.texto += "\n" + self.dizer(ponto)

    def com(self, _servico, _codigo, entrada):
        pedido = json.loads(entrada)
        corpo = pedido["corpo"]
        if pedido["rota"].endswith("save-pickup-point"):
            ident = corpo["id"] or "norte"
            campos = {k: corpo[k] for k in ("nome", "endereco", "horario", "activo")}
            self.pontos[ident] = {**campos, "id": ident, "versao": corpo["versao"] + 1}
            valor = self.pontos[ident]
        else:
            valor = {"pontos": list(self.pontos.values()) if corpo["todos"] else self.activos()}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    def sql(self, texto):
        if "q:ponto_da_encomenda" in texto:
            return [[p["id"], hexa(p["nome"]), "K7Q2M9X4"] for c, p in self.feitas if f"'{c}'" in texto]
        if "q:respostas" in texto:
            return [[hexa(self.texto)], [hexa("Transfira para a conta.")]]
        return [["r", hexa(self.texto), hexa(json.dumps([{"id": i, "titulo": i} for i in self.opcoes]))]]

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
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente, "no_pod": self.com,
                  "clientes": self.clientes, "sql": self.sql,
                  "kubectl": lambda *a, **_: mock.Mock(stdout=self.flags[int(a[4][-1])], returncode=0),
                  "pods_de": lambda _: [f"pod/agr-{n}" for n in range(len(self.flags))],
                  "um": lambda t: str(sum(f"'{c}'" in t for c, _ in self.feitas)),
                  "esperar": lambda f, _s=0: f(), "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + levantamento.MEDICAO + pontos_na_conversa.MEDICAO
        exec(jornada.A_REPOR + partes, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_os_pontos_na_conversa"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_deixa_uma_encomenda_no_ponto_da_loja(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual([(c, p["id"]) for c, p in no.feitas], [("c2", "loja")])
        self.assertEqual([p["id"] for p in no.activos()], ["loja"])
        # So o contacto sem encomendas fica para a limpeza do G2: o outro a base nao deixa apagar.
        self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_cada_defeito_reprova_no_seu_passo_e_o_ponto_fica_desligado(self) -> None:
        for defeito, passo in (("sem morada", "a morada da loja"), ("escolhe sozinho", "dois pontos perguntam-se"),
                               ("serve desligado", "desligado antes do Confirmar"),
                               ("confirmacao calada", "a confirmacao"), ("guarda outro", "o ponto na encomenda")):
            with self.subTest(defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual([p["id"] for p in no.activos()], ["loja"])
                self.assertFalse({c for c, _ in no.feitas} & {c.contacto for c in no.clientes})

    def test_sem_a_flag_num_pod_ou_sem_um_so_ponto_nao_comeca(self) -> None:
        sem_ponto = No()
        sem_ponto.pontos.clear()
        for no in (No(flags=("ligada", "")), sem_ponto):
            self.assertFalse(no.correr())
            self.assertEqual((no.nascidos, no.feitas), (0, []))


if __name__ == "__main__":
    unittest.main()
