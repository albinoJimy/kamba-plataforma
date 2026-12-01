"""KAM-283: o carrinho atravessa o turno da confirmacao, e o botao cria a encomenda.

**Cada turno leva o `estado_inicial` inteiro e o botao na invocacao**, que e o que
o `turno.py` faz. As conversas do `test_vendedor` e do `test_com` mandam so o
delta a partir do segundo turno, e foi por isso que nenhuma viu o defeito: o
`cart` do *checkpoint* so se perdia quando a tabela inteira entrava.

O COM e o `ComDeEnsaio` do `test_com`, com uma diferenca: o `cart_id` deriva da
identidade do rascunho, como no `cart.ts`. Com um `cart_id` fixo, um botao de um
carrinho substituido era o botao do novo, e nenhuma recusa se media.
"""

from __future__ import annotations

import asyncio
import hashlib
import unittest
from typing import Any

import test_com
import test_vendedor as tv
from apoio import invocacao_crua
from kamba_agr.contexto import ler_invocacao
from kamba_agr.estado import estado_inicial
from kamba_agr.tls.camada import ToolLayer
from kamba_agr.tls.com import RespostaDoCom, executores_do_com
from kamba_agr.tls.especificacoes import Catalogo, EspecificacaoDeTool
from kamba_agr.tls.vendedor import especificacoes_do_vendedor
from kamba_agr.verticais.vendedor import Dependencias, build_graph
from kamba_agr.verticais.vendedor import nos as nos_mod
from langgraph.checkpoint.memory import InMemorySaver
from test_tls import _Ligacao

PEDIDO = "quero comprar uma camisa azul"


class ComDoCarrinho(test_com.ComDeEnsaio):
    """O `ComDeEnsaio` com o `cart_id` e o total que o COM daria."""

    def __init__(self) -> None:
        super().__init__()
        self.preco_minor = 1_250_000
        self.perder_a_resposta = False

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if url.endswith("/internal/propose-cart") and resposta.estado == 200:
            valor = resposta.corpo["valor"]
            cru = f"{corpo['contact_id']}:{corpo['draft_id']}:{corpo['draft_version']}"
            valor["cart_id"] = hashlib.sha256(cru.encode()).hexdigest()[:26].upper()
            valor["total_minor"] = str(
                sum(self.preco_minor * int(linha["qty"]) for linha in corpo["linhas"])
            )
        if url.endswith("/internal/create-order") and self.perder_a_resposta:
            return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_DOWN"})
        return resposta

    def contar(self, rota: str) -> int:
        return len([p for p in self.pedidos if p["rota"] == f"/internal/{rota}"])


class Conversa:
    """Uma conversa turno a turno, como o processo a corre."""

    def __init__(self) -> None:
        self.com = ComDoCarrinho()
        self.saida = tv.Saida()
        self.relogio = tv.Relogio()
        catalogo = Catalogo(
            especificacoes_do_vendedor(
                {
                    **executores_do_com(self.com.cliente()),
                    "search_catalog": tv.BackendDeEnsaio().search_catalog,
                }
            )
            + (
                EspecificacaoDeTool(
                    nome="get_store_info",
                    klass="read",
                    backend="plataforma",
                    modelo=tv.get_store_info.ArgumentosDeGetStoreInfo,
                    executor=tv.get_store_info.executar,
                ),
            )
        )
        ligacao = _Ligacao(outro=tv.LOJA)
        self.grafo = build_graph(
            Dependencias(
                tools=ToolLayer(catalogo, abrir_ligacao=ligacao.nova_vaga),
                saida=self.saida,
                persona=tv.PERSONA,
                relogio=self.relogio,
                checkpointer=InMemorySaver(),
            )
        )
        self._identidade = {
            "tenant_id": test_com.TENANT,
            "contact_id": test_com.CONTACTO,
        }

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": f"{test_com.TENANT}:{test_com.CONTACTO}"}}

    def entrada(self, texto: str = "", *, botao: str | None = None, **troca: Any) -> dict[str, Any]:
        cru = invocacao_crua(
            **self._identidade, type="interactive" if botao else "text", **troca
        )
        if botao:
            cru["botao"] = botao
        estado = estado_inicial(ler_invocacao(cru))
        if texto:
            estado["messages"] = [{"role": "user", "content": texto}]
        return estado

    def turno(self, texto: str = "", *, botao: str | None = None, **troca: Any) -> dict[str, Any]:
        return asyncio.run(
            self.grafo.ainvoke(self.entrada(texto, botao=botao, **troca), self.config)
        )

    def propor(self, texto: str = PEDIDO) -> str:
        """Um turno de compra. Devolve o botao que saiu na mensagem."""
        self.turno(texto)
        botoes = [b for b in self.saida.enviadas[-1][2] if b.startswith("confirm:")]
        if len(botoes) != 1:
            raise AssertionError(f"a proposta nao levou um botao de confirmacao: {botoes}")
        return botoes[0]


class ComConversa(unittest.TestCase):
    def setUp(self) -> None:
        self.conversa = Conversa()
        self.com = self.conversa.com

    def assertRecusado(self, final: dict[str, Any], encomendas: int = 0) -> None:
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(self.com.encomendas), encomendas)
        self.assertEqual(self.com.contar("create-order"), encomendas)


class TestOsDoisTurnos(ComConversa):
    def test_o_botao_do_carrinho_do_turno_anterior_cria_a_encomenda(self) -> None:
        botao = self.conversa.propor()
        final = self.conversa.turno(botao=botao)

        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertEqual(final["cart"]["draft_gasto"], final["turn_id"])

    def test_o_controlo_o_carrinho_de_volta_a_tabela_recusa_o_botao(self) -> None:
        """Sem isto, um verde em cima nao dizia que o ensaio sabe ver o defeito."""
        botao = self.conversa.propor()
        entrada = dict(self.conversa.entrada(botao=botao), cart=None)
        final = asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))
        self.assertRecusado(final)

    def test_a_resposta_da_confirmacao_passa_o_validador_e_sai(self) -> None:
        botao = self.conversa.propor()
        antes = len(self.conversa.saida.enviadas)
        final = self.conversa.turno(botao=botao)

        self.assertTrue(final["draft"]["ok"], final["draft"])
        self.assertEqual(final["draft"]["erros"], ())
        self.assertEqual(final["citation_retries"], 0)
        novas = self.conversa.saida.enviadas[antes:]
        self.assertEqual(len(novas), 1)
        texto, _chave, botoes = novas[0]
        self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, texto)
        # O total e um *fact* do turno da proposta: aqui nao se cita numero nenhum.
        self.assertNotRegex(texto, r"\d")
        self.assertFalse([b for b in botoes if b.startswith("confirm:")])

    def test_uma_pesquisa_depois_da_proposta_nao_mostra_o_carrinho_velho(self) -> None:
        botao = self.conversa.propor()
        antes = len(self.conversa.saida.enviadas)
        final = self.conversa.turno("tem vestido de festa?")

        novas = self.conversa.saida.enviadas[antes:]
        self.assertEqual(len(novas), 1)
        texto, _chave, botoes = novas[0]
        self.assertIn("SKU-200", texto)
        self.assertNotIn("SKU-100", texto)
        self.assertNotIn("Total", texto)
        self.assertNotIn(botao, botoes)
        self.assertFalse([b for b in final["draft"]["blocos"] if b["type"] == "total"])
        # E o carrinho continua de pe: perguntar por outro artigo nao o larga.
        self.conversa.turno(botao=botao)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_uma_pesquisa_depois_da_encomenda_nao_mostra_o_carrinho_velho(self) -> None:
        self.conversa.turno(botao=self.conversa.propor())
        self.conversa.turno("tem vestido de festa?")
        texto, _chave, botoes = self.conversa.saida.enviadas[-1]
        self.assertNotIn("SKU-100", texto)
        self.assertNotIn("Total", texto)
        self.assertNotIn(nos_mod.MSG_PEDIDO_REGISTADO, texto)
        self.assertFalse([b for b in botoes if b.startswith("confirm:")])


class TestOsBotoesVelhos(ComConversa):
    def test_o_de_um_carrinho_substituido_por_outro(self) -> None:
        velho = self.conversa.propor()
        novo = self.conversa.propor("quero comprar 3 unidades da camisa azul")
        self.assertNotEqual(velho, novo)
        self.assertRecusado(self.conversa.turno(botao=velho))

    def test_o_do_mesmo_artigo_proposto_a_outro_preco(self) -> None:
        """O `cart_id` nao leva o preco: sem largar o rascunho era o mesmo botao."""
        velho = self.conversa.propor()
        self.com.preco_minor += 100_000
        novo = self.conversa.propor()
        self.assertNotEqual(velho, novo)
        self.assertRecusado(self.conversa.turno(botao=velho))

    def test_o_novo_do_outro_preco_cria_ao_preco_novo(self) -> None:
        self.conversa.propor()
        self.com.preco_minor += 100_000
        self.conversa.turno(botao=self.conversa.propor())
        criacoes = [p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]
        self.assertEqual([c["corpo"]["total_esperado_minor"] for c in criacoes], ["1350000"])

    def test_o_mesmo_artigo_ao_mesmo_preco_e_o_mesmo_carrinho(self) -> None:
        """A reciproca (§6.3): o rascunho so se larga quando o total mudou."""
        velho = self.conversa.propor()
        self.assertEqual(self.conversa.propor(), velho)
        self.assertEqual(self.com.contar("propose-cart"), 2)
        self.conversa.turno(botao=velho)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_de_um_carrinho_gasto(self) -> None:
        botao = self.conversa.propor()
        self.conversa.turno(botao=botao)
        self.assertRecusado(self.conversa.turno(botao=botao), encomendas=1)

    def test_o_de_um_carrinho_gasto_com_outro_a_espera(self) -> None:
        """Recompra proposta: o `stage` esta em `awaiting_confirm`, e o gasto nao passa."""
        gasto = self.conversa.propor()
        self.conversa.turno(botao=gasto)
        novo = self.conversa.propor()
        self.assertNotEqual(gasto, novo)
        self.assertRecusado(self.conversa.turno(botao=gasto), encomendas=1)

    def test_o_de_um_carrinho_vencido(self) -> None:
        botao = self.conversa.propor()
        self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S)
        self.assertRecusado(self.conversa.turno(botao=botao))

    def test_o_vencido_nao_ressuscita_com_a_mesma_proposta(self) -> None:
        velho = self.conversa.propor()
        self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S)
        novo = self.conversa.propor()
        self.assertNotEqual(velho, novo)
        self.assertRecusado(self.conversa.turno(botao=velho))

    def test_o_velho_continua_recusado_depois_de_tres_precos(self) -> None:
        vistos = []
        for preco in (1_250_000, 1_350_000, 1_250_000):
            self.com.preco_minor = preco
            vistos.append(self.conversa.propor())
        self.assertEqual(len(set(vistos)), 3)
        self.assertRecusado(self.conversa.turno(botao=vistos[0]))

    def test_um_segundo_antes_de_vencer_cria(self) -> None:
        """O controlo do de cima: o que o recusa e o prazo."""
        botao = self.conversa.propor()
        self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S - 1)
        self.conversa.turno(botao=botao)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_de_um_carrinho_cancelado(self) -> None:
        botao = self.conversa.propor()
        self.conversa.turno(botao="cancelar")
        self.assertRecusado(self.conversa.turno(botao=botao))


class TestUmaEncomendaPorConfirmacao(ComConversa):
    def test_tres_toques_no_mesmo_botao_dao_uma(self) -> None:
        botao = self.conversa.propor()
        for _ in range(3):
            final = self.conversa.turno(botao=botao)
        self.assertRecusado(final, encomendas=1)

    def _confirmar_com_o_envio_a_falhar(self, botao: str) -> dict[str, Any]:
        """O turno do botao morre no envio, depois de a encomenda nascer.

        Devolve a entrada, que e o que o *job* repete: o mesmo `turn_id`.
        """
        entrada = self.conversa.entrada(botao=botao)
        enfileirar = self.conversa.saida.enfileirar

        async def falhar(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("o Outbound nao respondeu")

        self.conversa.saida.enfileirar = falhar
        with self.assertRaises(RuntimeError):
            asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))
        self.conversa.saida.enfileirar = enfileirar
        self.assertEqual(len(self.com.encomendas), 1)
        return entrada

    def test_a_repeticao_do_job_confirma_e_nao_cria_outra(self) -> None:
        botao = self.conversa.propor()
        entrada = self._confirmar_com_o_envio_a_falhar(botao)
        self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S)
        final = asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))

        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, self.conversa.saida.textos[-1])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_um_toque_novo_depois_da_repeticao_continua_recusado(self) -> None:
        botao = self.conversa.propor()
        entrada = self._confirmar_com_o_envio_a_falhar(botao)
        asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))
        self.assertIn("STALE_CONFIRMATION", self.conversa.turno(botao=botao)["avisos"])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_a_recompra_identica_da_outra(self) -> None:
        self.conversa.turno(botao=self.conversa.propor())
        self.conversa.turno(botao=self.conversa.propor())
        self.assertEqual(len(self.com.encomendas), 2)

    def _perder_a_resposta_da_criacao(self) -> None:
        """A encomenda nasce no COM e o AGR nao o sabe: o rascunho fica por gastar."""
        botao = self.conversa.propor()
        self.com.perder_a_resposta = True
        self.conversa.turno(botao=botao)
        self.com.perder_a_resposta = False
        self.assertEqual(len(self.com.encomendas), 1)

    def test_dentro_do_prazo_a_mesma_compra_devolve_a_encomenda_que_nasceu(self) -> None:
        self._perder_a_resposta_da_criacao()
        final = self.conversa.turno(botao=self.conversa.propor())
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEqual(len(self.com.encomendas), 1)

    def test_depois_de_vencido_a_mesma_compra_e_recompra(self) -> None:
        """«Recompra ⇒ novo `draft_id`» (§6.3), e nao o recibo da primeira, dias depois."""
        self._perder_a_resposta_da_criacao()
        self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S)
        self.conversa.turno(botao=self.conversa.propor())
        self.assertEqual(len(self.com.encomendas), 2)

    def test_uma_proposta_que_falha_nao_muda_o_carrinho_anterior(self) -> None:
        botao = self.conversa.propor()
        self.com.avarias["/internal/propose-cart"] = [(409, "OUT_OF_STOCK")]
        final = self.conversa.turno("quero comprar 3 unidades da camisa azul")
        self.assertIn("OUT_OF_STOCK", final["avisos"])
        self.conversa.turno(botao=botao)
        criacoes = [p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]
        self.assertEqual([c["corpo"]["linhas"][0]["qty"] for c in criacoes], [1])


class TestOQueSeReiniciaPorTurno(ComConversa):
    """Um ensaio por campo da tabela do `estado_inicial` (menos a janela).

    Suja-se o *checkpoint* inteiro, corre-se um turno, e le-se o estado **a entrada
    do `ingest`**: no fim do turno os nos ja escreveram por cima.
    """

    def _a_entrada(self, sujo: dict[str, Any], entrada: dict[str, Any]) -> dict[str, Any]:
        async def correr() -> dict[str, Any]:
            grafo, config = self.conversa.grafo, self.conversa.config
            await grafo.aupdate_state(config, sujo, as_node="ingest")
            await grafo.ainvoke(entrada, config)
            async for instante in grafo.aget_state_history(config):
                if instante.next == ("ingest",):
                    return dict(instante.values)
            raise AssertionError("nenhum checkpoint a entrada do ingest")

        return asyncio.run(correr())

    #: O valor com que cada campo **do turno** entra, escrito aqui e nao lido do
    #: alvo. Os da invocacao (identificadores, `input_kind`) confrontam-se a parte.
    DO_TURNO = {
        "summary": None, "stt": None, "guard": None, "intent": None, "admissao": None,
        "facts": [], "ofertas": [], "avisos": [], "handoff_motivo": None, "draft": None,
        "citation_retries": 0, "handoff_seq": 0, "handoff": None, "degradado": None,
        "orcamento": None, "concierge": None, "botao": None, "asset_id": None,
    }
    DA_INVOCACAO = {
        "schema_version", "tenant_id", "channel_id", "contact_id", "conversation_id",
        "vertical", "persona", "turn_id", "thread_id", "input_kind",
    }

    def test_cada_campo_da_tabela_volta_ao_valor_dela(self) -> None:
        entrada = self.conversa.entrada("tem vestido de festa?")
        self.assertEqual(
            set(entrada), set(self.DO_TURNO) | self.DA_INVOCACAO | {"messages"}
        )
        campos = sorted(set(entrada) - {"messages"})
        sujo: dict[str, Any] = {campo: f"sujo:{campo}" for campo in campos}
        sujo["cart"] = {"cart_id": "C1", "expira_at": 1.0}
        sujo["slots"] = {"servico": "corte"}
        sujo["stage"] = "awaiting_confirm"
        a_entrada = self._a_entrada(sujo, entrada)
        for campo, valor in self.DO_TURNO.items():
            with self.subTest(campo=campo):
                self.assertEqual(a_entrada[campo], valor)
        for campo in sorted(self.DA_INVOCACAO):
            with self.subTest(campo=campo):
                self.assertEqual(a_entrada[campo], entrada[campo])
        # E o outro lado: o que atravessa atravessou.
        for campo in ("cart", "slots", "stage"):
            with self.subTest(atravessa=campo):
                self.assertNotIn(campo, entrada)
                self.assertEqual(a_entrada[campo], sujo[campo])


if __name__ == "__main__":
    unittest.main()
