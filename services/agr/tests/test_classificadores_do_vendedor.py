"""KAM-359 — os dois classificadores LLM do Vendedor ligados ao processo.

Mede-se pelo `ClienteDeLlm` a serio (o do KAM-030), com o transporte e a ligacao de
ensaio do `test_llm_cliente`: o que se quer ver e a chamada que sai (papel, texto
minimizado e delimitado, contexto do turno) e a linha que fica em
`dat.llm_call_log` — e nao um duplo do classificador a responder a si proprio.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from kamba_agr import grafos
from kamba_agr.guardas.classificador import ClassificadorDeGuarda
from kamba_agr.guardas.prompt import SISTEMA_DO_GRAU, SISTEMA_DO_PERIGO
from kamba_agr.privacidade.minimizacao import MensagemMinimizada
from kamba_agr.verticais.vendedor.assuntos import DO_MODELO
from kamba_agr.verticais.vendedor import arestas
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.classificador import (
    INTENCOES_DO_MODELO,
    PERIGO,
    ClassificadorDeIntencao,
    interpretar,
)

from test_llm_cliente import _cliente as _cliente_de_ensaio
from test_llm_cliente import _Ligacao, _Transporte
from test_vendedor import _Conversa, correr, estado_de, montar

#: Uma frase que nenhuma regra decide, nem a da guarda nem a da intencao.
INDECIDIDA = "preciso de uma prenda para a minha mae"


def _cliente(*args: Any, **kwargs: Any) -> tuple[Any, _Ligacao, Any]:
    """O `_cliente` do ensaio do LLM, com uma ligacao por chamada, como em producao.

    As perguntas da guarda saem ao mesmo tempo (KAM-607): numa ligacao partilhada o duplo recusava a segunda, e perdia-se
    a linha dela uma vez ou outra. So o que se escreveu e que se junta.
    """
    cliente, lig, metricas = _cliente_de_ensaio(*args, **kwargs)

    def abrir() -> _Ligacao:
        nova = _Ligacao()
        nova.sql = lig.sql
        return nova

    cliente._abrir_ligacao = abrir
    return cliente, lig, metricas


def _resposta(palavra: str) -> tuple[int, dict[str, Any], dict[str, str]]:
    return (
        200,
        {
            "model": "anthropic/claude-haiku-5-5",
            "choices": [{"message": {"content": palavra}}],
            "usage": {"prompt_tokens": 180, "completion_tokens": 2},
        },
        {},
    )


class TestOClassificadorDeIntencao(unittest.TestCase):
    def test_a_resposta_le_se_por_lista_fechada(self) -> None:
        self.assertEqual(interpretar("comprar"), "comprar")
        self.assertEqual(interpretar(" Info_Loja. "), "info_loja")
        self.assertIsNone(interpretar("acho que e comprar"))
        self.assertIsNone(interpretar(""))

    def test_o_modelo_nunca_da_confirmar(self) -> None:
        # E dinheiro: o `confirmar` so vem do botao (cabecalho do modulo).
        self.assertNotIn("confirmar", INTENCOES_DO_MODELO)
        self.assertIsNone(interpretar("confirmar"))
        self.assertEqual(
            set(INTENCOES_DO_MODELO) - set(DO_MODELO) - {PERIGO} | {"confirmar"}, set(arestas.INTENCOES)
        )

    def test_sem_estado_nao_se_chama(self) -> None:
        cliente, _, _ = _cliente()
        with self.assertRaises(TypeError):
            ClassificadorDeIntencao(cliente)("ola")


class _SemPerigo(_Transporte):
    """As perguntas da guarda saem ao mesmo tempo (KAM-607): as do perigo respondem que nao e nao gastam a fila."""

    def __call__(self, url: str, cabecalhos: Any, corpo: Any, timeout: float) -> Any:
        if corpo["messages"][0]["content"] == SISTEMA_DO_PERIGO:
            return _resposta("nao")
        if corpo["messages"][0]["content"] == SISTEMA_DO_GRAU:
            return _resposta("0")
        return super().__call__(url, cabecalhos, corpo, timeout)


class TestNoGrafo(unittest.TestCase):
    """Os dois, no grafo do Vendedor, pelo `ClienteDeLlm` do KAM-030."""

    def _turno(self, *respostas, texto: str = INDECIDIDA):
        transporte = _SemPerigo(*respostas)
        cliente, lig, _ = _cliente(transporte)
        grafo, _, _, saida, _ = montar(
            classificador=ClassificadorDeIntencao(cliente, versao_do_grafo="1.4.0"),
            classificador_de_guarda=ClassificadorDeGuarda(cliente, versao_do_grafo="1.4.0"),
        )
        final = correr(grafo, estado_de(texto))
        return final, transporte, lig, saida

    def test_a_intencao_que_so_o_modelo_decide(self) -> None:
        final, transporte, _, _ = self._turno(_resposta("ok"), _resposta("info_loja"))
        self.assertEqual(final["intent"], "info_loja")
        self.assertEqual(len(transporte.chamadas), 2)

    def test_o_perigo_lido_na_intencao_passa_e_nao_pergunta(self) -> None:
        """KAM-607, a segunda rede. O «humano» do modelo so oferece um colega (KAM-587); isto passa a conversa."""
        final, _, _, saida = self._turno(_resposta("ok"), _resposta("perigo"))
        self.assertEqual((final["intent"], final["handoff_motivo"]), ("humano", "perigo"))
        self.assertNotIn(INDECIDIDA, str(final["messages"]))
        self.assertIn("111", saida.textos[0])  # sem HND neste ensaio

    def test_cada_chamada_deixa_uma_linha_sem_o_texto_do_cliente(self) -> None:
        final, _, lig, _ = self._turno(_resposta("ok"), _resposta("info_loja"))
        linhas = lig.linhas()
        self.assertEqual([l["no_grafo"] for l in linhas], ["guard_in", "guard_in", "guard_in", "classify"])
        # O grau do perigo le-o o modelo mais forte, que aqui tem nome (KAM-607). O resto e do `router`.
        self.assertEqual(sorted(l["papel"] for l in linhas), ["guarda", "router", "router", "router"])
        self.assertEqual({l["graph_version"] for l in linhas}, {"1.4.0"})
        # O `trace_id` e o `run_id` do turno: as linhas juntam-se as da `tool_audit`.
        run_id = nos_mod.contexto_de_tool(final).run_id
        self.assertEqual({l["trace_id"] for l in linhas}, {run_id})
        tudo = " ".join(str(v) for l in linhas for v in l.values())
        self.assertNotIn("prenda", tudo)

    def test_o_texto_vai_minimizado_e_delimitado_como_dado(self) -> None:
        _, transporte, _, _ = self._turno(_resposta("ok"), _resposta("outro"))
        _url, _cab, corpo, _tecto = transporte.chamadas[1]
        self.assertEqual(corpo["model"], "kamba-router")
        sistema, utilizador = corpo["messages"]
        self.assertIn("intencao", sistema["content"])
        self.assertIn('<dados origem="mensagem_do_cliente">', utilizador["content"])
        # KAM-607: escondida como morada, a prenda para a mae lia-se como um pedido de abrigo.
        self.assertIn(INDECIDIDA, utilizador["content"])
        # O tecto de resposta do alias (KAM-189) vai no corpo.
        self.assertIn("max_tokens", corpo)

    def test_uma_resposta_fora_da_lista_e_outro(self) -> None:
        final, _, _, _ = self._turno(_resposta("ok"), _resposta("confirmar"))
        self.assertEqual(final["intent"], "outro")

    def test_o_modelo_em_baixo_degrada_e_responde_no_mesmo_turno(self) -> None:
        transporte = _Transporte()
        transporte.levantar = TimeoutError("proxy calado (ensaio)")
        cliente, lig, _ = _cliente(transporte)
        grafo, _, _, saida, _ = montar(
            classificador=ClassificadorDeIntencao(cliente),
            classificador_de_guarda=ClassificadorDeGuarda(cliente),
        )
        final = correr(grafo, estado_de(INDECIDIDA))
        self.assertEqual(final.get("degradado"), {"motivo": "timeout"})
        self.assertEqual(len(saida.enviadas), 1)
        # Achado A1 da revisao: a guarda falhou e o turno degradou ali; o
        # `classify` nao volta ao modelo. As duas perguntas da guarda (KAM-607), e as suas linhas.
        self.assertEqual(len(transporte.chamadas), 3)
        self.assertEqual([l["no_grafo"] for l in lig.linhas()], ["guard_in", "guard_in", "guard_in"])

    def test_uma_regra_que_decide_nao_chama_o_modelo(self) -> None:
        transporte = _Transporte()
        cliente, lig, _ = _cliente(transporte)
        grafo, _, _, _, _ = montar(classificador=ClassificadorDeIntencao(cliente))
        final = correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertEqual(final["intent"], "preco_stock")
        self.assertEqual(transporte.chamadas, [])

    def test_um_classificador_so_de_texto_continua_a_servir(self) -> None:
        vistos: list[str] = []

        def so_texto(texto: str) -> str:
            vistos.append(texto)
            return "humano"

        grafo, _, _, _, _ = montar(classificador=so_texto)
        final = correr(grafo, estado_de(INDECIDIDA))
        self.assertEqual(final["intent"], "humano")
        self.assertEqual(vistos, [INDECIDIDA])


class TestAFlag(unittest.TestCase):
    """`KAMBA_CLASSIFICADORES_DO_VENDEDOR`: desligada por omissao."""

    def test_desligada_nao_liga_nada(self) -> None:
        from kamba_agr import __main__ as arranque

        cliente, _, _ = _cliente()
        self.assertEqual(arranque.classificadores_do_vendedor(cliente, False), {})
        self.assertEqual(arranque.VARIAVEL_DOS_CLASSIFICADORES, "KAMBA_CLASSIFICADORES_DO_VENDEDOR")

    def test_ligada_liga_os_dois_ao_mesmo_cliente(self) -> None:
        from kamba_agr import __main__ as arranque
        from kamba_agr.verticais.vendedor.arestas import VERSAO_DO_GRAFO

        cliente, _, _ = _cliente()
        portas = arranque.classificadores_do_vendedor(cliente, True)
        self.assertIsInstance(portas["classificador"], ClassificadorDeIntencao)
        self.assertIsInstance(portas["classificador_de_guarda"], ClassificadorDeGuarda)
        for porta in portas.values():
            self.assertIs(porta._cliente, cliente)
            self.assertEqual(porta._versao_do_grafo, VERSAO_DO_GRAFO)


class TestOArranque(unittest.TestCase):
    """Achados A4 e A5 da revisao: a flag e as portas por ligar."""

    def test_a_flag_so_liga_com_ligada(self) -> None:
        # D2 do fundador (2026-12-16): sem recusa em `prod`.
        from kamba_agr import __main__ as arranque

        self.assertTrue(arranque.classificadores_ligados("ligada"))
        self.assertFalse(arranque.classificadores_ligados(""))
        self.assertFalse(arranque.classificadores_ligados("sim"))
        self.assertFalse(arranque.classificadores_ligados("Ligada"))

    def test_desligada_as_linhas_de_sempre(self) -> None:
        from kamba_agr import __main__ as arranque

        verticais = {"vendedor": 1, "servicos": 1, "dono": 1}
        self.assertEqual(
            arranque.portas_por_ligar(verticais, {"vendedor": {}}),
            ("classificador", "classificador_de_guarda", "stt"),
        )

    def test_ligada_as_outras_verticais_dizem_se_pelo_nome(self) -> None:
        from kamba_agr import __main__ as arranque

        cliente, _, _ = _cliente()
        portas = arranque.classificadores_do_vendedor(cliente, True)
        self.assertEqual(
            arranque.portas_por_ligar({"vendedor": 1, "servicos": 1, "dono": 1}, {"vendedor": portas}),
            (
                "classificador:dono", "classificador:servicos",
                "classificador_de_guarda:dono", "classificador_de_guarda:servicos",
                "stt",
            ),
        )

    def test_sem_a_vertical_do_vendedor_nada_se_diz_ligado(self) -> None:
        from kamba_agr import __main__ as arranque

        cliente, _, _ = _cliente()
        portas = arranque.classificadores_do_vendedor(cliente, True)
        self.assertEqual(
            arranque.portas_por_ligar({"servicos": 1}, {"vendedor": portas}),
            ("classificador", "classificador_de_guarda", "stt"),
        )


class TestForaDoCiclo(unittest.TestCase):
    """Achado A2: a chamada ao modelo nao para o ciclo de eventos."""

    def test_o_ciclo_corre_enquanto_o_modelo_responde(self) -> None:
        import asyncio
        import time

        marcas: list[str] = []

        def lento() -> str:
            time.sleep(0.3)
            marcas.append("modelo")
            return "ok"

        async def outro_turno() -> None:
            await asyncio.sleep(0.01)
            marcas.append("outro")

        async def os_dois() -> None:
            await asyncio.gather(nos_mod._fora_do_ciclo(lento), outro_turno())

        asyncio.run(os_dois())
        self.assertEqual(marcas, ["outro", "modelo"])

    def test_o_contexto_do_turno_vai_junto(self) -> None:
        import asyncio
        import contextvars

        marca = contextvars.ContextVar("marca_de_ensaio", default=None)

        async def dentro() -> object:
            marca.set("turno-1")
            return await nos_mod._fora_do_ciclo(marca.get)

        self.assertEqual(asyncio.run(dentro()), "turno-1")


class TestSoNoVendedor(unittest.TestCase):
    """O `compilar` junta as portas do Vendedor so ao grafo do Vendedor."""

    def test_por_vertical(self) -> None:
        def vertical(graph: str) -> Any:
            return SimpleNamespace(
                persona=SimpleNamespace(model_dump=lambda **_kw: {}), tools=(), graph=graph
            )

        recebidas: dict[str, dict[str, Any]] = {}

        def dependencias(**kwargs: Any) -> dict[str, Any]:
            return kwargs

        def importar(alvo: str):
            def construir(deps: dict[str, Any]) -> str:
                recebidas[alvo] = deps
                return alvo

            return construir

        marca = object()
        with mock.patch.object(grafos, "importar_build_graph", importar):
            grafos.compilar(
                {"vendedor": vertical("v"), "servicos": vertical("s")},
                {"tools": None, "saida": None},
                dependencias,
                por_vertical={"vendedor": {"classificador": marca}},
            )
        self.assertIs(recebidas["v"]["classificador"], marca)
        self.assertNotIn("classificador", recebidas["s"])



class TestSemDestino(unittest.TestCase):
    """KAM-364: um `destino_negado` vale como modelo desligado, e nao degrada.

    O cliente e o do KAM-030 com a porta de `prod`, que nega tudo: e o caso medido
    em `staging` a 2026-12-16 (sem linha da `conversa`) e o de `prod` com a flag.
    """

    def _turno(self, texto: str):
        cliente, lig, _ = _cliente(ambiente="prod")
        grafo, _, _, saida, _ = montar(
            jornada=True,
            classificador=ClassificadorDeIntencao(cliente, versao_do_grafo="1.4.0"),
            classificador_de_guarda=ClassificadorDeGuarda(cliente, versao_do_grafo="1.4.0"),
        )
        final = correr(grafo, estado_de(texto))
        return final, saida, lig

    def test_a_saudacao_da_as_boas_vindas(self) -> None:
        final, saida, _ = self._turno("ola")
        self.assertIsNone(final.get("degradado"))
        texto, _, botoes = saida.enviadas[-1]
        self.assertIn(nos_mod.TEXTOS_DA_JORNADA["boas_vindas"], texto)
        self.assertEqual(botoes, ())

    def test_o_artigo_segue_pelas_regras(self) -> None:
        # Regressao do KAM-358 com a flag ligada: aqui o modelo nem e chamado.
        final, saida, _ = self._turno("quanto custa a camisa azul?")
        self.assertIsNone(final.get("degradado"))
        self.assertIn("Camisa Azul", saida.textos[-1])

    def test_a_frase_indecidida_e_outro_sem_degradar_e_deixa_as_linhas(self) -> None:
        final, saida, lig = self._turno(INDECIDIDA)
        self.assertIsNone(final.get("degradado"))
        self.assertEqual(final["intent"], "outro")
        self.assertEqual(len(saida.enviadas), 1)
        self.assertEqual(final["guard"]["origem"], nos_mod.ORIGEM_SEM_DESTINO)
        # As duas chamadas da guarda (KAM-607) ficam em `dat.llm_call_log`; o `classify` nao
        # volta ao modelo no mesmo turno.
        linhas = lig.linhas()
        self.assertEqual([l["no_grafo"] for l in linhas], ["guard_in", "guard_in", "guard_in"])
        self.assertEqual(linhas[0]["resultado"], "destino_negado")

    def test_so_o_classify_negado_tambem_segue_pelas_regras(self) -> None:
        # A guarda decide pelas regras (`ok`) e a intencao nao: so o `classify`
        # vai ao modelo, e o destino negado nao o degrada.
        final, saida, lig = self._turno("queria uma camisa")
        self.assertIsNone(final.get("degradado"))
        self.assertEqual(final["guard"]["origem"], "regras")
        self.assertEqual([l["no_grafo"] for l in lig.linhas()], ["classify"])
        # A intencao e a das regras (`outro`), e nao uma que o ramo inventasse.
        self.assertEqual(final["intent"], "outro")
        self.assertEqual(len(saida.enviadas), 1)

    def test_um_timeout_continua_a_degradar(self) -> None:
        # A1 do KAM-359: so o destino deixa de degradar.
        transporte = _Transporte()
        transporte.levantar = TimeoutError("proxy calado (ensaio)")
        cliente, _, _ = _cliente(transporte)
        grafo, _, _, _, _ = montar(
            jornada=True,
            classificador=ClassificadorDeIntencao(cliente),
            classificador_de_guarda=ClassificadorDeGuarda(cliente),
        )
        final = correr(grafo, estado_de(INDECIDIDA))
        self.assertEqual(final.get("degradado"), {"motivo": "timeout"})
        self.assertEqual(final["guard"]["origem"], "omissao")

    def test_quero_comprar_um_compra_o_artigo_do_turno_anterior(self) -> None:
        # O terceiro caso da conversa de `staging`: com o turno anterior degradado,
        # a `ultima_oferta` nao ficava, e «quero comprar 1» perguntava o artigo.
        cliente, _, _ = _cliente(ambiente="prod")
        conversa = _Conversa(
            jornada=True,
            classificador=ClassificadorDeIntencao(cliente, versao_do_grafo="1.4.0"),
            classificador_de_guarda=ClassificadorDeGuarda(cliente, versao_do_grafo="1.4.0"),
        )
        conversa.turno("quero camisola azul")
        final = conversa.turno("quero comprar 1")
        self.assertIsNone(final.get("degradado"))
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))


if __name__ == "__main__":
    unittest.main()
