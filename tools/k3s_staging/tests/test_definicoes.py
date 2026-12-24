"""As definicoes da loja em `staging` (KAM-425): o guiao sobre o do G2, o veredicto e a reposicao com um no falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, definicoes, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = definicoes.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_as_definicoes()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                definicoes.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            definicoes.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a definicao com versoes, e a conversa que obedece (ou nao) ao prazo em vigor."""

    def __init__(self, *, valor=30, da_loja=False, obedece=True, intruso=False, flag="ligada") -> None:
        self.omissao, self.versao, self.obedece, self.intruso, self.flag = 30, 4, obedece, intruso, flag
        self.gravado = valor if da_loja else None
        self.modo, self.silencio, self.respostas, self.registos = "bot", 0, 0, 0
        self.emitidos: dict[str, bool] = {}

    def item(self) -> dict:
        return {"chave": "atendimento.silencio_dono_min", "versao": self.versao, "daLoja": self.gravado is not None,
                "valor": self.omissao if self.gravado is None else self.gravado}

    def no_pod(self, _servico, codigo, entrada):
        if "KAMBA_DEFINICOES_DA_LOJA" in codigo:
            return mock.Mock(stdout=json.dumps({"flag": self.flag}), returncode=0)
        pedido = json.loads(entrada)
        if pedido["rota"].endswith("store-settings"):
            return self.resposta(200, {"itens": [self.item()]})
        if pedido["corpo"]["versao"] != self.versao:
            return self.resposta(409, self.item())
        self.gravado, self.versao, self.registos = pedido["corpo"]["valor"], self.versao + 1, self.registos + 1
        return self.resposta(200, self.item())

    def resposta(self, estado, valor):
        return mock.Mock(stdout=json.dumps({"http": estado, "corpo": {"valor": valor}}), returncode=0)

    def sql(self, texto):
        self.modo, self.silencio = "dono", int(texto.split("interval '")[1].split(" ")[0])
        return [["id"]]

    def um(self, texto):
        if "q:respostas-desde" in texto:
            return str(self.respostas)
        if "q:registo" in texto:
            return str(self.registos)
        return "cloud_only" if "q:modo-do-canal" in texto else "1"

    def escrever(self, _texto):
        self.respostas = 0
        if self.intruso and self.gravado == 5:
            self.gravado, self.versao = 60, self.versao + 1
        prazo = self.item()["valor"] if self.obedece else 30
        if self.silencio >= prazo:
            self.modo, self.respostas = "bot", 1

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto, escritas = "c", ["t0"]

            def consentir(self, _texto):
                pass

            def escrever(self, texto):
                no.escrever(texto)

            def modo(self):
                return no.modo

            def exigir_modo(self, _rotulo, esperado):
                if no.modo != esperado:
                    raise Falhou("modo")

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"json": json, "time": mock.Mock(), "TENANT": "t", "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente,
                  "no_pod": self.no_pod, "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + definicoes.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_as_definicoes"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_o_prazo_novo_devolve_a_conversa_e_a_omissao_volta(self) -> None:
        no = No()
        self.assertTrue(no.correr())
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertIsNone(no.gravado)

    def test_repoe_o_valor_que_a_loja_tinha_escolhido(self) -> None:
        no = No(valor=60, da_loja=True)
        self.assertTrue(no.correr())
        self.assertEqual(no.gravado, 60)

    def test_uma_conversa_que_ignora_o_prazo_falha_e_o_valor_volta_na_mesma(self) -> None:
        no = No(obedece=False)
        self.assertFalse(no.correr())
        self.assertIsNone(no.gravado)
        self.assertTrue(no.emitidos["reposicao"])

    def test_nao_desfaz_a_escolha_de_outra_pessoa(self) -> None:
        no = No(intruso=True)
        self.assertFalse(no.correr())
        self.assertEqual(no.gravado, 60)
        self.assertFalse(no.emitidos["reposicao"])

    def test_sem_a_flag_ou_com_um_prazo_ja_curto_nao_muda_nada(self) -> None:
        for no in (No(flag=None), No(valor=5, da_loja=True)):
            self.assertFalse(no.correr())
            self.assertEqual(no.versao, 4)


if __name__ == "__main__":
    unittest.main()
