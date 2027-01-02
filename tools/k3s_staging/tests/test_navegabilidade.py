"""A navegabilidade em `staging` (KAM-665): o guiao sobre o do G2 e o veredicto, com uma loja falsa."""

from __future__ import annotations

import ast
import concurrent.futures
import contextlib
import itertools
import json
import re
import unittest
from collections import Counter
from typing import Any
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, navegabilidade

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
#: Serve a todas as frases e percursos: tem artigo, preco, botoes e horario.
BOA = {"id": "r", "texto": "Carregador Cabo Fone, Pedido KMB1AA, 2 500 Kz. Esta loja não faz entregas. Agora está aberto. Valor a transferir: 1 Kz. "
                "Pode pagar até: amanhã. Escreva.",
       "opcoes": {"Confirmar": "confirm:1", "Ver como pagar": "pagar:KMB1AA", "Menu": "menu:ver", "Ver o carrinho": "cart:abrir:1"}}


class Falhou(Exception):
    pass


CONTACTOS = itertools.count()


class Cliente:
    def __init__(self) -> None:
        self.contacto, self.escritas = f"c{next(CONTACTOS)}", ["agora"]

    def consentir(self, _texto: str) -> None:
        pass

    def escrever(self, _texto: str) -> None:
        pass


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_e_compila(self) -> None:
        texto = navegabilidade.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "<guiao>", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    with dono_desviado():\n        medir_a_navegabilidade()\n", texto)

    def test_nenhum_nome_nosso_tapa_um_dos_outros(self) -> None:
        """As partes juntam-se num so ficheiro: uma funcao repetida mudava calada a medicao de que se depende."""
        def nomes(texto: str) -> set[str]:
            return {getattr(n, "name", None) or n.targets[0].id for n in ast.parse(texto).body
                    if isinstance(n, ast.FunctionDef | ast.ClassDef) or isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}

        nossos = nomes(navegabilidade.MEDICAO) - {"ACTOR"}
        outros = nomes(navegabilidade.guiao("staging", ["k"], CONFIGURACAO).replace(navegabilidade.MEDICAO, ""))
        self.assertEqual(nossos & outros, set())

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            navegabilidade.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            navegabilidade.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class TestVeredicto(unittest.TestCase):
    def _medir(self, erradas: int = 0, rebenta: str = "", passa: str = "", cancela: bool = True) -> tuple[list[tuple[str, bool, dict[str, Any]]], str]:
        emitidos: list[tuple[str, bool, dict[str, Any]]] = []
        self.desligadas = 0
        faltam = [erradas]

        def exigir(rotulo: str, certo: bool, porque: str, **dados: Any) -> None:
            emitidos.append((rotulo, certo, dados))
            if not certo:
                raise Falhou(porque)

        def escrever(c: Any, texto: str) -> dict[str, Any]:
            if texto == passa or c.contacto in self.passados:
                self.passados.add(c.contacto)
                raise Falhou("o AGR nao respondeu")
            if texto == rebenta:
                raise Falhou("o AGR nao respondeu")
            if texto in espaco["COMPRAR"] + espaco["DA_LOJA"] and faltam[0]:
                faltam[0] -= 1
                return {"id": "r", "texto": "Conta 0055 0000 1234 5678 9012 3", "opcoes": {}}
            return BOA

        def desligar() -> None:
            self.desligadas += 1

        #: `{contacto: numero}` das encomendas por cancelar.
        self.vivas: dict[str, str] = {}
        self.passados: set[str] = set()

        def encomendar(c: Any, _n: int) -> None:
            self.vivas[c.contacto] = "KMB1AA"

        def tocar_no_id(c: Any, ident: str, *_a: Any) -> dict[str, Any]:
            if ident.startswith("desistir:sim:"):
                self.vivas.pop(c.contacto)
                return {**BOA, "texto": "O pedido KMB1AA ficou cancelado"}
            return BOA

        def pedir(_rota: str, _tipo: str, contact_id: str, **_: Any) -> tuple[int, dict[str, Any]]:
            if cancela:
                self.vivas.pop(contact_id)
            return (200 if cancela else 500), {}

        def sql(q: str) -> list[list[str]]:
            contacto = re.search(r"contact_id = '(\w+)'", q)
            if "q:por-cancelar" in q:
                return [[self.vivas[contacto[1]]]] if contacto and contacto[1] in self.vivas else []
            if "q:passagem" in q:
                return [["perigo"]] if contacto and contacto[1] in self.passados else []
            return passou if "q:resposta" in q else []

        passou = [["r", b"Prefere falar com um colega da loja?".hex(), json.dumps([{"titulo": "Colega", "id": "falar_com_humano"}]).encode().hex()]]
        espaco: dict[str, Any] = {
            "re": re, "json": json, "concurrent": concurrent, "TENANT": "t", "Falhou": Falhou, "Cliente": Cliente, "clientes": mock.Mock(), "MUNICIPIO": "m",
            "ZONAS": {"norte": ("b", 1)}, "as_nossas": lambda: {"norte": {"id": "z"}}, "gravar_zona": lambda *_a, **_k: None,
            "desligar": desligar, "a_repor": contextlib.nullcontext, "flags_dos_pods": lambda _f: ["ligada"],
            "emitir": lambda rotulo, certo, **d: emitidos.append((rotulo, certo, d)), "exigir": exigir, "escrever": escrever,
            "dizer": lambda *_a: BOA, "tocar_no_id": tocar_no_id, "pedir_o_carregador": lambda _c: BOA, "encomendar": encomendar, "pedir": pedir, "um": lambda _q: "o1",
            "encomendas": lambda _c: 0, "ids_de": lambda r, p: [i for i in r["opcoes"].values() if i.startswith(p)],
            "esperar": lambda f, _t: f(), "sql": sql,
        }
        exec(compile(navegabilidade.MEDICAO, "<medicao>", "exec"), espaco)  # noqa: S102 - o guiao e do repositorio
        try:
            espaco["medir_a_navegabilidade"]()
        except Falhou as erro:
            return emitidos, str(erro)
        return emitidos, ""

    def test_sao_quarenta_e_todas_certas_passa(self) -> None:
        emitidos, erro = self._medir()
        self.assertEqual(erro, "")
        frases = [d for r, _, d in emitidos if r == "frase"]
        self.assertEqual(len({d["frase"] for d in frases}), 40)
        self.assertEqual(Counter(d["intencao"] for d in frases), dict.fromkeys(
            ("procurar", "preco", "comprar", "entrega", "pagar", "pedido", "loja", "pessoa"), 5))

    def test_trinta_e_seis_passam_e_trinta_e_cinco_nao(self) -> None:
        self.assertEqual(self._medir(erradas=4)[1], "")
        self.assertIn("35 de 40", self._medir(erradas=5)[1])

    def test_um_percurso_que_rebenta_nao_cala_os_outros_nem_passa(self) -> None:
        emitidos, erro = self._medir(rebenta="o que sabes fazer?")
        self.assertIn("por medir", erro)
        self.assertIn("caso O3", [r for r, _, _ in emitidos])
        self.assertEqual(self.desligadas, 1)

    def test_a_encomenda_cancela_se_mesmo_que_uma_frase_rebente(self) -> None:
        _, erro = self._medir(rebenta="manda o IBAN")
        self.assertIn("por medir", erro)
        self.assertEqual(self.vivas, {})

    def test_uma_encomenda_por_cancelar_nao_passa(self) -> None:
        emitidos, erro = self._medir(cancela=False)
        self.assertIn("ficou por cancelar", erro)
        rotulos = [r for r, _, _ in emitidos]
        self.assertLess(rotulos.index("o resumo"), rotulos.index("as encomendas canceladas"))

    def test_uma_frase_que_passa_a_uma_pessoa_conta_como_errada_e_as_outras_medem_se(self) -> None:
        emitidos, erro = self._medir(passa="quero acertar as contas")
        self.assertEqual(erro, "")
        resumo = next(d for r, _, d in emitidos if r == "o resumo")
        self.assertEqual((resumo["frases"], resumo["erradas"]), (40, ["quero acertar as contas"]))
        self.assertEqual(self.vivas, {})

    def test_um_percurso_que_falha_diz_se_e_nao_reprova(self) -> None:
        emitidos, erro = self._medir()
        resumo = next(d for r, _, d in emitidos if r == "o resumo")
        self.assertFalse(resumo["casos"]["I6"])  # a loja falsa responde sempre o mesmo
        self.assertEqual(erro, "")

    def test_a_conta_da_loja_nao_sai(self) -> None:
        emitidos, _ = self._medir(erradas=1)
        self.assertIn("Conta ...", [d["lido"] for r, _, d in emitidos if r == "frase"])
        self.assertNotIn("5678", json.dumps([d for _, _, d in emitidos]))

    def test_os_ids_que_toca_existem_no_agr(self) -> None:
        agr = "".join(f.read_text(encoding="utf-8") for f in (navegabilidade.Path(__file__).resolve().parents[3] / "services/agr/src").rglob("*.py"))
        for ident in ("dados:numero:whatsapp", "menu:procurar", "menu:pedido", "menu:loja", "menu:ver", "desistir:sim:", "falar_com_humano"):
            with self.subTest(ident):
                self.assertIn(ident, navegabilidade.MEDICAO)
                self.assertIn(ident, agr)


if __name__ == "__main__":
    unittest.main()
