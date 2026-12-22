"""O catalogo das definicoes da loja, as suas copias e a leitura (KAM-425).

O oraculo do catalogo e `policy/definicoes_da_loja.yaml`, e o da leitura e
`policy/definicoes_da_loja.casos.json`, que a bateria de TypeScript
(`packages/core-ts/tests/definicoes.test.ts`) corre tambem.
"""

from __future__ import annotations

import dataclasses
import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

import kamba_yaml

from kamba_core import definicoes
from kamba_core.definicoes import Booleano, Escolha, Inteiro, ler_definicoes
from kamba_core.tenant_guard import ContextoEmFalta

RAIZ = Path(__file__).resolve().parents[3]
POLITICA = RAIZ / "policy" / "definicoes_da_loja.yaml"
CASOS = RAIZ / "policy" / "definicoes_da_loja.casos.json"
TYPESCRIPT = RAIZ / "packages" / "core-ts" / "src" / "definicoes" / "catalogo.ts"
LEITURA_TS = RAIZ / "packages" / "core-ts" / "src" / "definicoes" / "leitura.ts"
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_definicoes_da_loja.py"))

TENANT = "11111111-1111-4111-8111-111111111111"
TIPOS = {"booleano": Booleano, "inteiro": Inteiro, "escolha": Escolha}


def _politica() -> dict:
    return kamba_yaml.load_file(POLITICA)


def _definicao(entrada: dict):
    campos = {k: tuple(v) if isinstance(v, list) else v for k, v in entrada.items() if k != "tipo"}
    return TIPOS[entrada["tipo"]](**campos)


def _entrada(definicao) -> dict:
    """A definicao Python na forma do ficheiro da politica."""
    tipo = next(nome for nome, classe in TIPOS.items() if isinstance(definicao, classe))
    campos = {k: list(v) if isinstance(v, tuple) else v for k, v in dataclasses.asdict(definicao).items()}
    return {**campos, "tipo": tipo}


def _do_typescript() -> list[dict]:
    """As definicoes do `CATALOGO` de TypeScript, pela ordem dele, lidas do texto."""
    texto = TYPESCRIPT.read_text(encoding="utf-8")
    lista = re.search(r"export const CATALOGO: readonly Definicao\[\] = \[(.*?)\];", texto, re.S)
    assert lista is not None
    saida = []
    for nome in re.findall(r"\w+", lista.group(1)):
        bloco = re.search(rf"export const {nome} = (\{{.*?\n\}}) as const satisfies Definicao;", texto, re.S)
        assert bloco is not None, f"{nome} nao se leu"
        como_json = re.sub(r"(?m)^\s*(\w+):", r'"\1":', bloco.group(1))
        saida.append(json.loads(re.sub(r",(\s*[}\]])", r"\1", como_json)))
    return saida


class TestAsCopiasSaoAPolitica(unittest.TestCase):
    def test_a_copia_python_e_a_politica(self) -> None:
        self.assertEqual(definicoes.VERSAO, _politica()["versao"])
        self.assertEqual([_entrada(d) for d in definicoes.CATALOGO], _politica()["definicoes"])

    def test_a_copia_typescript_e_a_politica(self) -> None:
        versao = re.search(r'VERSAO_DO_CATALOGO = "([0-9.]+)"', TYPESCRIPT.read_text(encoding="utf-8"))
        assert versao is not None
        self.assertEqual(versao.group(1), _politica()["versao"])
        self.assertEqual(_do_typescript(), _politica()["definicoes"])

    def test_cada_definicao_cabe_na_base_e_a_omissao_nos_limites(self) -> None:
        """Uma chave que a revisao recusasse so falhava na primeira gravacao da loja."""
        forma = re.search(r"CHECK \(chave ~ '([^']+)'\)", REVISAO.read_text(encoding="utf-8"))
        assert forma is not None
        chave_da_base = re.compile(forma.group(1).replace("{{", "{").replace("}}", "}").replace("\\\\", "\\"))
        vistas: set[str] = set()
        for entrada in _politica()["definicoes"]:
            with self.subTest(chave=entrada["chave"]):
                self.assertRegex(entrada["chave"], chave_da_base)
                self.assertNotIn(entrada["chave"], vistas)
                vistas.add(entrada["chave"])
                self.assertTrue(_definicao(entrada).aceita(entrada["omissao"]))
                if entrada["tipo"] == "inteiro":
                    self.assertLessEqual(0, entrada["minimo"])
                    self.assertLess(entrada["minimo"], entrada["maximo"])
                for opcao in entrada.get("opcoes", []):
                    self.assertRegex(opcao, r"^[a-z][a-z0-9_]{0,63}$")


class _Base:
    """Uma ligacao falsa: guarda o pedido e devolve as linhas que lhe deram."""

    def __init__(self, linhas: list[dict]) -> None:
        self.linhas = linhas
        self.pedidos: list[tuple[str, tuple]] = []

    def executar(self, sql: str, parametros=()):
        self.pedidos.append((sql, tuple(parametros)))
        return SimpleNamespace(linhas=self.linhas)


class TestLeitura(unittest.TestCase):
    def test_os_casos_comuns_as_duas_linguagens(self) -> None:
        ficheiro = json.loads(CASOS.read_text(encoding="utf-8"))
        definicao = {nome: _definicao(d) for nome, d in ficheiro["definicoes"].items()}
        for caso in ficheiro["casos"]:
            with self.subTest(caso=caso["nome"]):
                d = definicao[caso["definicao"]]
                linhas = [] if caso["linha"] is None else [{"chave": d.chave, **caso["linha"]}]
                (lida,) = ler_definicoes(_Base(linhas), TENANT, [d])
                self.assertEqual(
                    (lida.chave, lida.versao, lida.da_loja, lida.fora_do_catalogo),
                    (d.chave, caso["versao"], caso["da_loja"], caso["fora"]),
                )
                self.assertIs(type(lida.valor), type(caso["valor"]))
                self.assertEqual(lida.valor, caso["valor"])

    def test_le_so_o_que_se_pede_do_tenant_que_se_diz(self) -> None:
        base = _Base([])
        ler_definicoes(base, TENANT.upper())
        ((_, parametros),) = base.pedidos
        self.assertEqual(parametros, ([d.chave for d in definicoes.CATALOGO], TENANT))

    def test_sem_tenant_nao_le(self) -> None:
        base = _Base([])
        with self.assertRaises(ContextoEmFalta):
            ler_definicoes(base, "")
        self.assertEqual(base.pedidos, [])

    def test_a_consulta_e_a_mesma_nas_duas_linguagens(self) -> None:
        """Muda o marcador do parametro, e mais nada."""
        do_ts = re.search(r"SQL_LER_DEFINICOES = `(.*?)`", LEITURA_TS.read_text(encoding="utf-8"), re.S)
        assert do_ts is not None
        em_python = definicoes.SQL_LER_DEFINICOES.replace("%s::text[]", "$2::text[]").replace("%s::uuid", "$1")
        self.assertEqual(do_ts.group(1).split(), em_python.split())


if __name__ == "__main__":
    unittest.main()
