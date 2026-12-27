"""A conversa do painel em `staging` (KAM-526): o guiao sobre o do G2, e o veredicto com um painel falso."""

from __future__ import annotations

import contextlib
import json
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, assistente_no_painel, carrinho, conversa, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = assistente_no_painel.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_assistente_no_painel()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                assistente_no_painel.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            assistente_no_painel.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class Painel:
    """A conversa e a base falsas, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", flag: str = "ligada", modulo: str = "f") -> None:
        self.defeito, self.flag, self.antes = defeito, flag, modulo
        self.respostas: list[dict] = []
        self.estado, self.ofertas, self.marca, self.modulo = "", 0, 0, modulo
        self.emitidos: dict[str, bool] = {}

    def responder(self, texto: str, *botoes: str) -> None:
        self.respostas.append({"id": f"r{len(self.respostas)}", "autor": "assistente", "texto": texto,
                               "botoes": [{"id": b, "titulo": b} for b in botoes]})

    def publicar(self) -> None:
        if self.estado != "publicada" or self.defeito == "publica outra vez":
            self.marca += 1
        self.ofertas, self.estado = 1, "publicada"

    def pedir(self, faz: str, a: str | None = None, b: str | None = None) -> object:
        if faz == "ler":
            return [{"id": "m", "autor": "dono", "texto": "x", "botoes": []}, *self.respostas]
        if faz == "carregar":
            if a == "do-whatsapp" or b.startswith("confirm:0000"):
                aceita = self.defeito == ("aceita o do WhatsApp" if a == "do-whatsapp" else "aceita o inventado")
                return {"carregado": True} if aceita else {"carregado": False, "motivo": "nao_encontrado"}
            if b == "confirm:certo" and self.defeito != "nao publica":
                self.publicar()
            self.responder("Certo.")
            return {"carregado": True}
        if self.defeito == "recusa o envio":
            return {"enviado": False, "motivo": "agr"}
        if a in ("15 mil", "3"):
            self.responder("São 15.000 Kz, certo?" if a == "15 mil" and self.defeito != "outro preco" else "Certo?", "sim")
        elif a.startswith("nao\n"):
            self.estado = "rascunho"
            self.responder(assistente_no_painel.MEDICAO.split('PRODUTO = "')[1].split('"')[0], "confirm:certo", "cancel:certo")
        else:
            if a == "Confirmar" and self.defeito == "o texto publica":
                self.publicar()
            self.responder("Diga.")
        return {"enviado": True}

    def sql(self, texto: str) -> list:
        if "q:ligar_modulo" in texto:
            self.modulo = "t"
        elif "q:repor_modulo" in texto:
            self.modulo = "f"
        elif "q:descartar" in texto and self.estado != "publicada":
            self.estado = "descartada"
        elif "q:arquivar" in texto:
            self.ofertas = 0
        return []

    def um(self, texto: str) -> str:
        if "q:modulo" in texto:
            return self.antes
        if "q:por_acabar" in texto:
            self.estado = "a_perguntar"
            return "i"
        return {"q:ingestao": self.estado, "q:ofertas": str(self.ofertas), "q:marca": str(self.marca),
                "q:do_whatsapp": "" if self.defeito == "sem botao no WhatsApp" else "eco:certo"}[
            texto.split("/*")[1].split("*/")[0]]

    def correr(self) -> bool:
        @contextlib.contextmanager
        def desviado():
            yield mock.Mock()

        espaco = {"json": json, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t", "TRACO": "x", "Falhou": Falhou,
                  "INICIO": time.monotonic(), "time": mock.Mock(monotonic=time.monotonic), "dono_desviado": desviado,
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + assistente_no_painel.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco.update(flag_do_pod=lambda *_: self.flag, painel=self.pedir, sql=self.sql, um=self.um,
                      escrever=lambda *_: {"id": "do-whatsapp", "texto": ""}, esperar=lambda condicao, _s=0: condicao())
        try:
            espaco["medir_o_assistente_no_painel"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_publica_um_so_e_repoe_a_loja(self) -> None:
        p = Painel()
        self.assertTrue(p.correr(), p.emitidos)
        self.assertTrue(all(p.emitidos.values()), p.emitidos)
        self.assertEqual((p.modulo, p.ofertas), ("f", 0))

    def test_o_modulo_que_ja_estava_ligado_fica_ligado(self) -> None:
        p = Painel(modulo="t")
        self.assertTrue(p.correr(), p.emitidos)
        self.assertEqual(p.modulo, "t")

    def test_cada_defeito_reprova_e_a_loja_fica_reposta(self) -> None:
        for passo, defeito in (
            (None, "recusa o envio"),
            ("o eco do preco", "outro preco"),
            ("escrever nao confirma", "o texto publica"),
            ("um botao inventado", "aceita o inventado"),
            ("o botao do WhatsApp", "aceita o do WhatsApp"),
            ("publicado", "nao publica"),
            ("carregar outra vez", "publica outra vez"),
            (None, "sem botao no WhatsApp"),
        ):
            with self.subTest(defeito):
                p = Painel(defeito)
                self.assertFalse(p.correr())
                if passo:
                    self.assertIs(p.emitidos[passo], False)
                self.assertEqual((p.modulo, p.ofertas), ("f", 0))
                self.assertIn(p.estado, ("descartada", "publicada"))

    def test_sem_a_flag_nao_toca_na_loja(self) -> None:
        p = Painel(flag="")
        self.assertFalse(p.correr())
        self.assertEqual((p.estado, p.modulo), ("", "f"))
