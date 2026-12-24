"""O carrinho guardado em `staging` (KAM-393): o guiao sobre o do G2, o veredicto e a reposicao, com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, carrinho, carrinho_guardado, conversa, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
PRECOS = {"Carregador de parede": 600_000, "Cabo USB tipo C": 250_000}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = carrinho_guardado.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_guardado()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                carrinho_guardado.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            carrinho_guardado.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um COM que guarda, um Assistente que traz o carrinho, e um *job* que lembra. `falha` e o que se parte."""

    def __init__(self, falha: str = "", *, flag: str = "ligada", horas: str = "t") -> None:
        self.falha, self.flag, self.horas = falha, flag, horas
        self.preco = 250_000
        self.visto = self.preco
        self.registos: list[list] = []
        self.linhas: dict[str, int] = {}
        self.versao, self.texto, self.opcoes = 0, "", []
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *_, **__):
        return mock.Mock(stdout=self.flag, returncode=0)

    def no_pod(self, _servico, _codigo, entrada):
        corpo = json.loads(entrada)["corpo"]
        self.preco = int(corpo.get("preco_minor", self.preco))
        valor = {"versao": "v", "precoTipo": "fixo", "precoMinor": str(self.preco)}
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": valor}}), returncode=0)

    @property
    def aberto(self):
        return next((r for r in self.registos if r[1] == "aberto"), None)

    def resumo(self, aviso: str = "") -> None:
        self.versao += 1
        precos = dict(PRECOS, **{"Cabo USB tipo C": self.preco})
        self.texto = "\n".join([aviso, *(f"{n} × {precos[n] // 100:,} Kz".replace(",", " ") for n in self.linhas)])
        self.opcoes = [("Confirmar", f"confirm:{self.versao}"), ("Cancelar", "cancelar")]
        self.visto = self.preco

    def largar(self) -> None:
        if self.aberto and self.falha != "largar":
            self.aberto[3:] = ["cancelado" if self.aberto[3] == "pendente" else self.aberto[3], ""]
            self.aberto[1] = "largado"
        self.linhas, self.texto, self.opcoes = {}, "Larguei o carrinho.", []

    def receber(self, mensagem) -> None:
        if mensagem["type"] == "interactive":
            return self.largar()
        dito = mensagem["text"]["body"]
        if dito == "cancelar":
            return self.largar()
        if dito == "ola":
            if self.aberto is None or self.falha == "volta":
                self.texto, self.opcoes = "Em que posso ajudar?", []
                return None
            return self.resumo("O preço mudou." if self.preco != self.visto else "")
        self.linhas["Carregador de parede" if "carregador" in dito else "Cabo USB tipo C"] = 1
        if self.aberto is None:
            self.registos.insert(0, [f"g{len(self.registos)}", "aberto", "0", "pendente", ""])
        if self.falha != "guardar":
            self.aberto[2] = str(len(self.linhas))
        return self.resumo()

    def sql(self, texto: str):
        if "q:guardado" in texto:
            return [list(self.registos[0])] if self.registos else []
        if "q:passam-tres-horas" in texto and self.falha != "job":
            self.aberto[3] = "emitido"
        if "q:enviado" in texto:
            return [["1", "failed", "131026"]] * {"envios": 2, "envio": 0}.get(self.falha, 1)
        if "q:carrinho" in texto:
            opcoes = [{"id": i, "titulo": t} for t, i in self.opcoes]
            return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]
        return []

    def um(self, texto: str) -> str:
        if "q:horas" in texto:
            return self.horas
        if "q:botoes" in texto:
            titulos = ["Ver o carrinho", "Esvaziar carrinho"][: 1 if self.falha == "botoes" else 2]
            return json.dumps([{"id": f"cart:{t}", "titulo": t} for t in titulos]).encode().hex()
        return "0"

    def correr(self) -> bool:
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

        espaco = {"json": json, "base64": base64, "time": time, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "Falhou": Falhou, "Cliente": Cliente, "kubectl": self.kubectl, "no_pod": self.no_pod,
                  "sql": self.sql, "um": self.um, "esperar": lambda f, _s=0: f(), "FINAIS": ("recusado_pelo_destino",),
                  "de": lambda _l: "recusado_pelo_destino",
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + carrinho_guardado.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_o_guardado"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_o_preco(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertIn("cancelar cala o lembrete", no.emitidos)
        self.assertEqual(no.preco, 250_000)

    def test_cada_defeito_reprova_e_o_preco_volta_na_mesma(self) -> None:
        for falha, passo in (
            ("guardar", "guarda o carrinho e marca o lembrete"), ("volta", "volta com o preco de agora"),
            ("job", "o job escreve o lembrete"), ("envio", "chega a Meta uma vez"), ("envios", "chega a Meta uma vez"),
            ("botoes", "leva os dois botoes"), ("largar", "Esvaziar carrinho larga-o"),
        ):
            with self.subTest(falha):
                no = No(falha)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                self.assertEqual(no.preco, 250_000)

    def test_sem_as_flags_ou_de_noite_nao_muda_nada(self) -> None:
        for no in (No(flag=""), No(horas="f")):
            self.assertFalse(no.correr())
            self.assertEqual((no.registos, no.preco), ([], 250_000))


if __name__ == "__main__":
    unittest.main()
