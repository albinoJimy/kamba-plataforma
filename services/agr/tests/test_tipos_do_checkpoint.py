"""KAM-687: os tipos do estado estao registados, e o que ja estava gravado continua a ler-se.

A gravacao em `fixtures/conversas_antes_do_kam_687.json` foi feita pelo codigo da `main` `c458b0375`,
com o serializador que a biblioteca da por omissao. Sao duas conversas paradas a meio: uma com o
carrinho proposto, a espera do toque em «Confirmar», e uma com o rascunho a espera de um colega.
**Nao se regrava**: se deixar de se ler, sao as conversas em curso que se perdem na instalacao.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import dataclasses
import json
import unittest
from pathlib import Path
from typing import Any

import test_carrinho_entre_turnos as tc
from kamba_agr.checkpointer import TIPOS_DO_ESTADO, CheckpointerDoAgr, serializador
from kamba_agr.concierge.maquina import numero_livre
from kamba_agr.concierge.rascunho import ServicoDeRascunho
from kamba_agr.concierge.servico import Decisor
from kamba_agr.tls.erros import Fact
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from memoria_exigente import MemoriaExigente, TipoPorRegistarError
from test_concierge import BaseDeRascunhos, PoliticaFixa, ProvedorDeRascunho
from test_vendedor import montar

PASTA = Path(__file__).resolve().parent
GRAVADAS = PASTA / "fixtures" / "conversas_antes_do_kam_687.json"
FACTO = Fact("f1", "stock", 3, "2027-01-02T10:00:00Z", sku="SKU-100")


@dataclasses.dataclass(frozen=True)
class PorRegistar:
    """Um tipo que alguem pos no estado sem o juntar a lista."""

    valor: int


def reposta(nome: str) -> tuple[MemoriaExigente, dict[str, Any]]:
    """A memoria de um processo novo com a conversa gravada, e a conversa."""
    conversa = json.loads(GRAVADAS.read_text("utf-8"))[nome]
    memoria = MemoriaExigente()

    def ler(par: list[str]) -> tuple[str, bytes]:
        return par[0], base64.b64decode(par[1])

    fio = conversa["thread_id"]
    for ident, estado, meta, pai in conversa["checkpoints"]:
        memoria.storage[fio][""][ident] = (ler(estado), ler(meta), pai)
    for canal, versao, valor in conversa["blobs"]:
        memoria.blobs[(fio, "", canal, versao)] = ler(valor)
    for ident, tarefa, indice, canal, valor, caminho in conversa["writes"]:
        memoria.writes[(fio, "", ident)][(tarefa, indice)] = (tarefa, canal, ler(valor), caminho)
    return memoria, conversa


class TestOsTiposDoEstado(unittest.TestCase):
    def test_o_checkpointer_do_processo_usa_a_lista(self) -> None:
        saver = CheckpointerDoAgr(object())
        gravado = saver.serde.dumps_typed({"facts": (FACTO,)})
        with self.assertNoLogs("langgraph.checkpoint.serde.jsonplus", "WARNING"):
            lido = saver.serde.loads_typed(gravado)
        self.assertEqual(lido["facts"], [FACTO])

    def test_o_serializador_so_le_o_que_esta_na_lista(self) -> None:
        """O controlo: sem ele, uma lista que aceitasse tudo passava o de cima."""
        serde = serializador()
        self.assertEqual(serde.loads_typed(serde.dumps_typed(PorRegistar(1))), {"valor": 1})

    def test_os_tipos_ficam_no_modulo_em_que_as_conversas_os_gravaram(self) -> None:
        """Mudar um tipo de modulo ou de nome deixa por ler as conversas em curso."""
        self.assertEqual(
            [(t.__module__, t.__qualname__) for t in TIPOS_DO_ESTADO], [("kamba_agr.tls.erros", "Fact")]
        )


class TestAMemoriaDasBaterias(unittest.TestCase):
    def test_um_tipo_por_registar_falha_na_gravacao_e_diz_qual(self) -> None:
        serde = MemoriaExigente().serde
        with self.assertRaisesRegex(TipoPorRegistarError, "PorRegistar.*TIPOS_DO_ESTADO"):
            serde.dumps_typed({"cart": PorRegistar(1)})
        # E outra vez: o aviso da biblioteca sai uma vez por processo, e a recusa nao.
        with self.assertRaises(TipoPorRegistarError):
            serde.dumps_typed({"cart": PorRegistar(2)})

    def test_um_tipo_registado_que_ja_nao_se_constroi_tambem_falha(self) -> None:
        estragado = object.__new__(Fact)
        for campo, valor in dataclasses.asdict(FACTO).items():
            object.__setattr__(estragado, campo, valor)
        object.__setattr__(estragado, "kind", "ja_nao_existe")
        with self.assertRaisesRegex(TipoPorRegistarError, "Could not reconstruct"):
            MemoriaExigente().serde.dumps_typed(estragado)

    def test_nenhuma_bateria_usa_a_memoria_da_biblioteca(self) -> None:
        directas = []
        for ficheiro in sorted(PASTA.glob("*.py")):
            if ficheiro.name == "memoria_exigente.py":
                continue
            for no in ast.walk(ast.parse(ficheiro.read_text("utf-8"))):
                modulo = getattr(no, "module", None) if isinstance(no, ast.ImportFrom) else None
                nomes = [a.name for a in no.names] if isinstance(no, (ast.Import, ast.ImportFrom)) else []
                completos = [f"{modulo}.{n}" if modulo else n for n in nomes]
                if "langgraph.checkpoint.memory" in (modulo, *completos):
                    directas.append(f"{ficheiro.name}:{no.lineno}")
        self.assertEqual(directas, [], "usa a `MemoriaExigente`: a da biblioteca le qualquer tipo")


class TestConversasGravadasAntes(unittest.TestCase):
    def test_o_gravado_e_o_de_antes(self) -> None:
        """Sem um `Fact` la dentro, os dois ensaios de baixo nao provavam nada."""
        for nome in ("carrinho", "rascunho"):
            with self.subTest(nome):
                _memoria, conversa = reposta(nome)
                gravados = b"".join(base64.b64decode(valor[1]) for _c, _v, valor in conversa["blobs"])
                self.assertIn(b"kamba_agr.tls.erros", gravados)

    def test_o_toque_em_confirmar_cria_a_encomenda(self) -> None:
        memoria, gravada = reposta("carrinho")
        conversa = tc.Conversa(memoria=memoria)
        antes = conversa.grafo.get_state(conversa.config).values
        self.assertTrue(antes["facts"] and all(isinstance(f, Fact) for f in antes["facts"]))

        final = conversa.turno(botao=gravada["botao"])
        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(conversa.com.encomendas), 1)

    def _com_o_rascunho(self, memoria: Any) -> tuple[Any, Any]:
        servico = ServicoDeRascunho(abrir_ligacao=BaseDeRascunhos, provedor=ProvedorDeRascunho())
        grafo, _d, _b, saida, _l = montar(
            checkpointer=memoria, concierge=PoliticaFixa(activa=True), rascunho=servico
        )
        return grafo, saida

    def test_o_colega_aprova_o_rascunho_e_a_resposta_sai(self) -> None:
        memoria, gravada = reposta("rascunho")
        grafo, saida = self._com_o_rascunho(memoria)
        config = {"configurable": {"thread_id": gravada["thread_id"]}}
        retoma = Command(resume={"decisao": "aprovado", "numero_livre": False})
        asyncio.run(grafo.ainvoke(retoma, config))
        self.assertEqual(len(saida.enviadas), 1)
        # A apresentacao da loja vai a frente, por ser o primeiro contacto.
        self.assertTrue(saida.enviadas[0][0].endswith(gravada["texto"]), saida.enviadas)

    def test_o_colega_edita_o_rascunho_e_o_preco_da_loja_nao_e_um_numero_livre(self) -> None:
        """O unico sitio que le os *facts* de um turno ja gravado (`Decisor._rascunho_no_checkpoint`).

        O controlo e a segunda metade: sem o tipo registado eles voltam como `dict`, e a edicao do
        colega falha. Era o que acontecia no dia em que a biblioteca passasse a recusar.
        """
        for serde, rebenta in ((None, False), (JsonPlusSerializer(allowed_msgpack_modules=None), True)):
            with self.subTest(registado=not rebenta):
                memoria, gravada = reposta("rascunho")
                memoria.serde = serde or memoria.serde
                grafo, _saida = self._com_o_rascunho(memoria)
                decisor = Decisor(abrir_ligacao=BaseDeRascunhos, grafos=lambda _t, g=grafo: g)
                lido = asyncio.run(decisor._rascunho_no_checkpoint(grafo, gravada["thread_id"]))
                self.assertEqual(lido.texto, gravada["texto"])
                if rebenta:
                    with self.assertRaises(AttributeError):
                        numero_livre("O total e 12 500 Kz.", lido.facts)
                else:
                    self.assertFalse(numero_livre("O total e 12 500 Kz.", lido.facts))
                    self.assertTrue(numero_livre("O total e 12 400 Kz.", lido.facts))


if __name__ == "__main__":
    unittest.main()
