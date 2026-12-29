"""Os avisos ao dono em `staging` (KAM-434): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import base64
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, avisos_ao_dono, carrinho, consulta, conversa, jornada, pagamento, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
RAIZ = Path(__file__).resolve().parents[3]
ANTIGO = ["dono-verdadeiro", "2026-11-20 10:00:00+00"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = avisos_ao_dono.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_avisos_ao_dono()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                avisos_ao_dono.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            avisos_ao_dono.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_o_recurso_e_o_do_agr(self) -> None:
        nos = (RAIZ / "services/agr/src/kamba_agr/verticais/dono/nos.py").read_text(encoding="utf-8")
        self.assertIn('MSG_FORA_DE_AMBITO: Final = (\n    "Por aqui trato da sua loja', nos)
        self.assertIn('\nRECURSO = "Por aqui trato da sua loja"\n', avisos_ao_dono.MEDICAO)

    def test_o_periodo_e_o_do_agr(self) -> None:
        agr = (RAIZ / "services/agr/src/kamba_agr/eventos/ao_dono.py").read_text(encoding="utf-8")
        self.assertIn("\nPERIODO_S: Final = 300\n", agr)
        self.assertIn("\nJUNTAM_SE_EM_S = 300\n", avisos_ao_dono.MEDICAO)


class Falhou(Exception):
    pass


class No:
    """O no falso: o dono, quatro clientes e os avisos, com um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, flag: str = "ligada") -> None:
        self.defeito, self.flag = defeito, flag
        self.dono = list(ANTIGO)
        self.modos: dict[str, str] = {}
        self.encomendas: dict[str, dict] = {}
        self.saidas: list[tuple[int, str, str]] = []
        self.relogio, self.fechada = 0, False
        self.texto, self.opcoes = "", []
        self.emitidos: dict[str, bool] = {}
        self.clientes: list = []
        self.registos: list[str] = []

    # Uma leitura vazia da saida e tempo a passar: e ai que o periodo de juntar acaba.
    def entregar(self) -> None:
        por_dar = [e for e in self.encomendas.values() if e["linha"][0] == "guardado"]
        if not por_dar or (por_dar[0]["linha"][1] == "janela_fechada" and self.defeito == "nao entrega na volta"):
            return
        if self.fechada and self.defeito != "sai com a janela fechada":
            for e in por_dar:
                e["linha"] = ["guardado", "janela_fechada"]
            return
        grupos = [[e] for e in por_dar] if self.defeito == "nao junta" else [por_dar]
        for grupo in grupos:
            if self.defeito == "colega cala" and any(self.modos.get(e["contacto"]) == "humano" for e in grupo):
                grupo = [e for e in grupo if self.modos.get(e["contacto"]) != "humano"]
            total = "Total: 3 000 Kz" if self.defeito == "diz o valor" else ""
            self.dizer(" ".join(f"Novo pedido: {e['numero']} 1 x Carregador {total}" for e in grupo))
            for e in grupo:
                e["linha"] = ["enviado", "avisado"]

    def dizer(self, texto: str) -> None:
        self.relogio += 1
        self.saidas.append((self.relogio, self.dono[0], texto))

    def ocupado(self) -> bool:
        return "dono" in self.modos.values() and self.defeito != "nao espera"

    def receber(self, contacto, mensagem) -> None:
        self.opcoes = []
        self.modos.setdefault(contacto, "bot")
        if mensagem["type"] == "text":
            if "comprar" in mensagem["text"]["body"]:
                self.texto, self.opcoes = "Total: 3 000 Kz.", ["confirm:c1"]
            elif contacto == self.dono[0]:
                self.fechada = False
                if self.defeito == "repete" and self.encomendas:
                    for e in list(self.encomendas.values())[-1:]:
                        e["linha"] = ["guardado", "por_enviar"]
                antes = len(self.saidas)
                if self.defeito != "nao entrega na volta":
                    self.entregar()
                if len(self.saidas) == antes or self.defeito == "recurso depois dos avisos":
                    self.dizer("Por aqui trato da sua loja: o catálogo e a informação da loja.")
            return
        toque = mensagem["interactive"]
        if toque[toque["type"]]["id"].startswith("confirm"):
            n = len(self.encomendas) + 1
            self.encomendas[contacto] = {"id": f"e{n}", "numero": f"PED0000{n}", "contacto": contacto,
                                         "linha": ["guardado", "por_enviar"]}
            if not self.ocupado():
                self.entregar()

    def sql(self, texto):
        if "q:dono*/" in texto:
            return [list(self.dono)] if self.dono[0] else []
        if "q:papel" in texto:
            novo = next((c.contacto for c in self.todos if f"'{c.contacto}'" in texto), None)
            if novo is None and self.defeito != "nao repoe":
                self.dono = list(ANTIGO) if ANTIGO[0] in texto and ANTIGO[1] in texto else ["", ""]
            elif novo is not None:
                self.dono = [novo, ""]
            return []
        if "q:por_modo" in texto:
            contacto = next(c.contacto for c in self.todos if f"'{c.contacto}'" in texto)
            self.modos[contacto] = texto.split("mode = '")[1].split("'")[0]
            return []
        if "q:fechar" in texto:
            self.fechada = True
            return []
        if "q:ids" in texto:
            return [[e["id"]] for c, e in self.encomendas.items() if f"'{c}'" in texto]
        if "q:calar" in texto:
            e = next(e for e in self.encomendas.values() if f"'{e['id']}'" in texto)
            if e["linha"][0] == "guardado":
                e["linha"] = ["calado", "ja_nao_e_verdade"]
            return []
        if "q:encomenda*/" in texto:
            return [[e["id"], e["numero"], "300000"] for c, e in self.encomendas.items() if f"'{c}'" in texto]
        if "q:ao_dono" in texto:
            desde = int(texto.rsplit("> '", 1)[1].split("'")[0])
            return [[t.encode().hex()] for n, c, t in self.saidas if n > desde and f"'{c}'" in texto]
        if "q:linha" in texto:
            return next(([list(e["linha"])] for e in self.encomendas.values() if f"'{e['id']}'" in texto), [])
        opcoes = [{"id": i, "titulo": i} for i in self.opcoes]
        return [["r", self.texto.encode().hex(), json.dumps(opcoes).encode().hex()]]

    def um(self, texto):
        if "q:encomendas" in texto:
            return "1" if any(f"'{c}'" in texto for c in self.encomendas) else "0"
        return str(self.relogio)

    def esperar(self, condicao, _segundos=0):
        r = condicao()
        if not r:
            self.entregar()
            r = condicao()
        return r

    def correr(self) -> bool:
        no = self
        self.todos: list = []

        class Cliente:
            def __init__(self):
                self.escritas = []
                self.contacto = f"c{len(no.todos) + 1}"
                no.todos.append(self)
                no.clientes.append(self)

            def consentir(self, _texto):
                pass

            def enviar(self, mensagem):
                self.escritas.append("t")
                no.receber(self.contacto, mensagem)

            def exigir_saida(self, _rotulo):
                pass

            def modo(self):
                return no.modos[self.contacto]

        espaco = {"json": json, "base64": base64, "ESPACO": "e", "ESPEC": {"lancador": []}, "TENANT": "t",
                  "TRACO": "x", "INICIO": time.monotonic(), "Falhou": Falhou, "Cliente": Cliente,
                  "clientes": self.clientes, "sql": self.sql, "um": self.um, "esperar": self.esperar,
                  "time": mock.Mock(monotonic=time.monotonic),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO  # noqa: S102 - o guiao e nosso
             + avisos_ao_dono.MEDICAO, espaco)
        espaco.update(recuperar_o_dono=lambda: None, CONFIRMADOR_DO_DONO="",
                      registar_o_desvio=lambda verdadeiro, _desde: self.registos.append(verdadeiro),
                      esquecer_o_desvio=lambda: self.registos.append(""), flag_do_pod=lambda *_: self.flag, no_com=lambda *_, **__: None)
        try:
            espaco["medir_os_avisos_ao_dono"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_devolve_o_papel_a_quem_o_tinha(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.dono, no.registos), (ANTIGO, [ANTIGO[0], ""]))
        self.assertEqual([len(no.encomendas), set(no.modos.values())], [4, {"bot"}])
        # So o dono sintetico fica para a limpeza: os outros tem encomenda.
        self.assertEqual([c.contacto for c in no.clientes], ["c1"])

    def test_uma_loja_sem_dono_fica_sem_dono(self) -> None:
        no = No()
        no.dono = ["", ""]
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((no.dono, no.registos), (["", ""], [""]))

    def test_cada_defeito_reprova_no_passo_dele(self) -> None:
        for passo, defeito in (
            ("com a janela aberta, sem o valor", "diz o valor"),
            ("com o dono ocupado espera", "nao espera"),
            ("as duas juntas, uma num colega", "nao junta"),
            ("as duas juntas, uma num colega", "colega cala"),
            ("com a janela fechada fica por dar", "sai com a janela fechada"),
            ("o dono volta e recebe", "nao entrega na volta"),
            ("e so uma vez", "repete"),
            ("a saudacao que soltou os avisos nao leva mais nada", "recurso depois dos avisos"),
            ("reposicao", "nao repoe"),
        ):
            with self.subTest(passo=passo, defeito=defeito):
                no = No(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)

    def test_a_medicao_que_para_a_meio_nao_deixa_avisos_ao_dono_verdadeiro(self) -> None:
        no = No("nao entrega na volta")
        self.assertFalse(no.correr())
        self.assertEqual(no.dono, ANTIGO)
        self.assertEqual([e["linha"][0] for e in no.encomendas.values() if e["linha"][0] == "guardado"], [])

    def test_sem_a_flag_nao_compra_nem_mexe_no_dono(self) -> None:
        no = No(flag="")
        self.assertFalse(no.correr())
        self.assertEqual((no.encomendas, no.dono), ({}, ANTIGO))


if __name__ == "__main__":
    unittest.main()
