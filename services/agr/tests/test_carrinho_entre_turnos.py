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
from memoria_exigente import MemoriaExigente
from test_tls import _Ligacao

PEDIDO = "quero comprar uma camisa azul"


class ComDoCarrinho(test_com.ComDeEnsaio):
    """O `ComDeEnsaio` com o `cart_id` e o total que o COM daria."""

    def __init__(self) -> None:
        super().__init__()
        self.preco_minor = 1_250_000
        self.perder_a_resposta = False
        #: KAM-290. O segredo do HMAC do `cart_id`; mudar e a rotacao do anel.
        self.segredo = "s1"
        #: KAM-361. O `confirmacaoDono` da encomenda criada, como o COM o devolve.
        self.confirmacao_dono = "nao_aplicavel"

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        resposta = self._transporte_base(url, cabecalhos, corpo, timeout)
        if url.endswith("/internal/propose-cart") and resposta.estado == 200:
            valor = resposta.corpo["valor"]
            cru = f"{self.segredo}:{corpo['contact_id']}:{corpo['draft_id']}:{corpo['draft_version']}"
            valor["cart_id"] = hashlib.sha256(cru.encode()).hexdigest()[:26].upper()
            valor["total_minor"] = str(
                sum(self.preco_minor * int(linha["qty"]) for linha in corpo["linhas"])
            )
        if url.endswith("/internal/create-order") and self.perder_a_resposta:
            return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_DOWN"})
        if url.endswith("/internal/create-order") and resposta.estado == 200:
            resposta.corpo["valor"]["confirmacaoDono"] = self.confirmacao_dono
            resposta.corpo["valor"].setdefault("totalMinor", corpo.get("total_esperado_minor", ""))
        return resposta

    def _transporte_base(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        """KAM-290. O `createOrder` mede o total confirmado contra o preco de agora.

        E o passo do §6.3 que devolve `PRICE_CHANGED`; o `ComDeEnsaio` nao o
        tem. Mede-se **antes** de gravar a encomenda, como no COM.
        """
        if url.endswith("/internal/create-order") and "total_esperado_minor" in corpo:
            agora = sum(self.preco_minor * int(linha["qty"]) for linha in corpo["linhas"])
            if str(corpo["total_esperado_minor"]) != str(agora):
                rota = url[url.index("/internal/") :]
                self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
                return RespostaDoCom(409, {"tipo": "erro", "erro": "PRICE_CHANGED"})
        return super().transporte(url, cabecalhos, corpo, timeout)

    def contar(self, rota: str) -> int:
        return len([p for p in self.pedidos if p["rota"] == f"/internal/{rota}"])


class Conversa:
    """Uma conversa turno a turno, como o processo a corre."""

    def __init__(
        self, *, com: test_com.ComDeEnsaio | None = None, pesquisa: Any = None, memoria: Any = None, **portas: Any
    ) -> None:
        self.com = com or ComDoCarrinho()
        self.saida = tv.Saida()
        self.relogio = tv.Relogio()
        catalogo = Catalogo(
            especificacoes_do_vendedor(
                {
                    **executores_do_com(self.com.cliente()),
                    "search_catalog": pesquisa or tv.BackendDeEnsaio().search_catalog,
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
        #: KAM-291. A `tool_idempotency` falsa vive nela, e o ensaio da volta apaga-a.
        self.ligacao = ligacao
        self.grafo = build_graph(
            Dependencias(
                tools=ToolLayer(catalogo, abrir_ligacao=ligacao.nova_vaga),
                saida=self.saida,
                persona=tv.PERSONA,
                relogio=self.relogio,
                checkpointer=memoria or MemoriaExigente(),
                **portas,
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
        troca.setdefault("type", "interactive" if botao else "text")
        cru = invocacao_crua(**self._identidade, **troca)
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
        # KAM-358 («Esconder os dois»): o `sku` ja nao vai no texto; mede-se pela
        # oferta do turno, e o texto e uma linha so (a do artigo novo).
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["SKU-200"])
        self.assertEqual(len(texto.splitlines()), 1)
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
        "citation_retries": 0, "handoff": None, "degradado": None,
        "orcamento": None, "concierge": None, "botao": None, "asset_id": None, "anexo": None,
        "imagem_em": None,
        "mensagens_do_turno": [], "carrinho_do_turno": None, "escolha_do_turno": None,
        "apagar_dados": None,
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
        # KAM-333: o ordinal do *handoff* atravessa, ou o segundo pedido de humano
        # da conversa repete o `handoff_id` do primeiro e o HND engole-o.
        sujo["handoff_seq"] = 1
        a_entrada = self._a_entrada(sujo, entrada)
        for campo, valor in self.DO_TURNO.items():
            with self.subTest(campo=campo):
                self.assertEqual(a_entrada[campo], valor)
        for campo in sorted(self.DA_INVOCACAO):
            with self.subTest(campo=campo):
                self.assertEqual(a_entrada[campo], entrada[campo])
        # E o outro lado: o que atravessa atravessou.
        for campo in ("cart", "slots", "stage", "handoff_seq"):
            with self.subTest(atravessa=campo):
                self.assertNotIn(campo, entrada)
                self.assertEqual(a_entrada[campo], sujo[campo])


class ComAMensagem(ComConversa):
    """KAM-290. O que a ultima mensagem enviada diz, e que botoes leva."""

    def ultima(self) -> tuple[str, list[str]]:
        texto, _chave, botoes = self.conversa.saida.enviadas[-1]
        return texto, [b for b in botoes if b.startswith("confirm:")]

    def assertMostraOCarrinho(self, final: dict[str, Any], aviso: str) -> str:
        """A frase que promete o carrinho, o total e **um** botao: o do carrinho do estado."""
        texto, botoes = self.ultima()
        self.assertIn(nos_mod.FRASE_COM_O_CARRINHO[aviso], texto)
        self.assertIn("Total", texto)
        self.assertEqual(botoes, [f"confirm:{final['cart']['cart_id']}"])
        self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertTrue(final["draft"]["ok"], final["draft"])
        # O total e um *fact* **deste** turno, e o do carrinho.
        totais = [f for f in final["facts"] if f.kind == "total"]
        self.assertEqual([f.fact_id for f in totais], [final["cart"]["total_fact_id"]])
        return botoes[0]

    def assertNaoPromete(self, aviso: str) -> None:
        texto, botoes = self.ultima()
        self.assertIn(nos_mod.FRASE_DO_AVISO[aviso], texto)
        self.assertNotIn(nos_mod.FRASE_COM_O_CARRINHO["STALE_CONFIRMATION"], texto)
        self.assertNotIn("Total", texto)
        self.assertEqual(botoes, [])


class TestOBotaoVelhoNaoFechaONovo(ComAMensagem):
    """KAM-290, criterios 1, 3 e 4: o botao velho e recusado, e o carrinho a espera fica."""

    def _velho_e_novo(self) -> tuple[str, str]:
        velho = self.conversa.propor()
        novo = self.conversa.propor("quero comprar 3 unidades da camisa azul")
        self.assertNotEqual(velho, novo)
        return velho, novo

    def test_o_velho_e_depois_o_novo_cria_uma_a_do_novo(self) -> None:
        velho, novo = self._velho_e_novo()
        self.assertRecusado(self.conversa.turno(botao=velho))
        final = self.conversa.turno(botao=novo)

        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(final["stage"], "awaiting_payment")
        criacoes = [p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]
        self.assertEqual([c["corpo"]["linhas"][0]["qty"] for c in criacoes], [3])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_a_recusa_mostra_o_carrinho_a_espera_revalidado_no_com(self) -> None:
        _velho, novo = self._velho_e_novo()
        propostas = self.com.contar("propose-cart")
        final = self.conversa.turno(botao=_velho)

        self.assertRecusado(final)
        # Revalidado no COM: uma proposta neste turno, e ao mesmo preco o mesmo botao.
        self.assertEqual(self.com.contar("propose-cart"), propostas + 1)
        self.assertEqual(self.assertMostraOCarrinho(final, "STALE_CONFIRMATION"), novo)

    def test_se_o_preco_mudou_a_recusa_mostra_o_valor_novo_com_outro_botao(self) -> None:
        velho, novo = self._velho_e_novo()
        self.com.preco_minor += 100_000
        final = self.conversa.turno(botao=velho)
        mostrado = self.assertMostraOCarrinho(final, "STALE_CONFIRMATION")

        self.assertNotEqual(mostrado, novo)
        # E diz que o preco mudou, com a frase que o mostra.
        self.assertIn("PRICE_CHANGED", final["avisos"])
        self.assertIn(nos_mod.FRASE_COM_O_CARRINHO["PRICE_CHANGED"], self.ultima()[0])
        self.assertIn("Total: 40 500 Kz", self.ultima()[0])
        # O botao da proposta de antes ja nao confirma ao preco de agora.
        self.assertRecusado(self.conversa.turno(botao=novo))
        self.conversa.turno(botao=mostrado)
        criacoes = [p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]
        self.assertEqual([c["corpo"]["total_esperado_minor"] for c in criacoes], ["4050000"])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_depois_da_rotacao_do_segredo_o_botao_novo_continua(self) -> None:
        """O COM deriva o `cart_id` por HMAC, e a rotacao do anel muda-o.

        A mesma proposta, depois da rotacao, da outro `cart_id`; o botao que o
        cliente tem e o de antes, e o COM aceita-o pelo `cartIdValido`.
        """
        velho, novo = self._velho_e_novo()
        self.com.segredo = "s2"
        final = self.conversa.turno(botao=velho)
        self.assertEqual(self.assertMostraOCarrinho(final, "STALE_CONFIRMATION"), novo)
        self.conversa.turno(botao=novo)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_dois_toques_no_novo_depois_do_velho_dao_uma(self) -> None:
        velho, novo = self._velho_e_novo()
        self.conversa.turno(botao=velho)
        self.conversa.turno(botao=novo)
        final = self.conversa.turno(botao=novo)

        self.assertRecusado(final, encomendas=1)
        self.assertEqual(final["stage"], "browsing")
        self.assertNaoPromete("PEDIDO_JA_REGISTADO")

    def test_o_velho_depois_da_encomenda_do_novo_nao_cria_outra(self) -> None:
        velho, novo = self._velho_e_novo()
        self.conversa.turno(botao=novo)
        self.assertRecusado(self.conversa.turno(botao=velho), encomendas=1)
        self.assertRecusado(self.conversa.turno(botao=novo), encomendas=1)
        self.assertNaoPromete("PEDIDO_JA_REGISTADO")

    def test_o_job_repetido_depois_do_velho_da_uma(self) -> None:
        velho, novo = self._velho_e_novo()
        self.conversa.turno(botao=velho)
        entrada = TestUmaEncomendaPorConfirmacao._confirmar_com_o_envio_a_falhar(self, novo)
        final = asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))

        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertRecusado(self.conversa.turno(botao=novo), encomendas=1)

    def test_sem_carrinho_valido_a_frase_nao_promete(self) -> None:
        """Vencido, gasto, cancelado: a recusa nao mostra nem promete carrinho."""
        casos = {
            "vencido": lambda b: self.conversa.relogio.avancar(nos_mod.TTL_DO_CARRINHO_S),
            "gasto": lambda b: self.conversa.turno(botao=b),
            "cancelado": lambda b: self.conversa.turno(botao="cancelar"),
        }
        for nome, tornar_velho in casos.items():
            with self.subTest(caso=nome):
                self.setUp()
                botao = self.conversa.propor()
                tornar_velho(botao)
                propostas = self.com.contar("propose-cart")
                final = self.conversa.turno(botao=botao)

                self.assertIn("STALE_CONFIRMATION", final["avisos"])
                self.assertEqual(final["stage"], "browsing")
                self.assertEqual(self.com.contar("propose-cart"), propostas)
                self.assertNaoPromete("PEDIDO_JA_REGISTADO" if nome == "gasto" else "STALE_CONFIRMATION")

    def test_a_proposta_que_falha_na_recusa_nao_promete_e_o_novo_continua(self) -> None:
        velho, novo = self._velho_e_novo()
        self.com.avarias["/internal/propose-cart"] = [(409, "OUT_OF_STOCK")]
        final = self.conversa.turno(botao=velho)

        self.assertRecusado(final)
        self.assertIn("OUT_OF_STOCK", final["avisos"])
        self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertNaoPromete("STALE_CONFIRMATION")
        self.conversa.turno(botao=novo)
        self.assertEqual(len(self.com.encomendas), 1)


class TestOPrecoQueMudouNaConfirmacao(ComAMensagem):
    """KAM-290, criterio 5: o valor novo, de um *fact* do COM, e um botao que o cita."""

    def _o_preco_muda_e_toca(self) -> tuple[str, dict[str, Any]]:
        antigo = self.conversa.propor()
        self.com.preco_minor += 100_000
        return antigo, self.conversa.turno(botao=antigo)

    def test_responde_com_o_valor_novo_e_o_botao(self) -> None:
        antigo, final = self._o_preco_muda_e_toca()

        self.assertIn("PRICE_CHANGED", final["avisos"])
        self.assertEqual(len(self.com.encomendas), 0)
        novo = self.assertMostraOCarrinho(final, "PRICE_CHANGED")
        self.assertNotEqual(novo, antigo)
        self.assertEqual(final["cart"]["total_minor"], 1_350_000)
        self.assertIn("Total: 13 500 Kz", self.ultima()[0])

    def test_o_botao_antigo_nao_confirma_ao_preco_novo(self) -> None:
        antigo, _final = self._o_preco_muda_e_toca()
        final = self.conversa.turno(botao=antigo)

        self.assertRecusado(final)
        self.assertEqual(self.com.contar("create-order"), 1)  # so o do PRICE_CHANGED
        # E o carrinho ao preco novo continua a espera, mostrado outra vez.
        self.assertMostraOCarrinho(final, "STALE_CONFIRMATION")

    def assertRecusado(self, final: dict[str, Any], encomendas: int = 0) -> None:
        # Aqui o `create-order` do `PRICE_CHANGED` conta como chamada sem encomenda.
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(self.com.encomendas), encomendas)

    def test_o_botao_novo_cria_uma_ao_preco_novo(self) -> None:
        _antigo, final = self._o_preco_muda_e_toca()
        novo = f"confirm:{final['cart']['cart_id']}"
        self.conversa.turno(botao=novo)
        self.conversa.turno(botao=novo)

        self.assertEqual(len(self.com.encomendas), 1)
        aceites = [
            p["corpo"]["total_esperado_minor"]
            for p in self.com.pedidos
            if p["rota"] == "/internal/create-order"
        ]
        self.assertEqual(aceites, ["1250000", "1350000"])

    def test_ao_mesmo_preco_a_recusa_nao_diz_que_mudou(self) -> None:
        velho = self.conversa.propor()
        self.conversa.propor("quero comprar 3 unidades da camisa azul")
        final = self.conversa.turno(botao=velho)
        self.assertNotIn("PRICE_CHANGED", final["avisos"])

    def test_a_criacao_incerta_nao_ganha_botao_novo(self) -> None:
        """A encomenda nasceu no COM e o AGR nao o soube; depois o preco muda.

        O COM deste ensaio mede o preco antes do recibo da intencao, como o de
        producao fazia ate ao KAM-451, e devolve `PRICE_CHANGED` em vez da encomenda
        que ja existe. E o pior caso: um botao novo criava a segunda.
        """
        botao = self.conversa.propor()
        self.com.perder_a_resposta = True
        perdido = self.conversa.turno(botao=botao)
        self.com.perder_a_resposta = False
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertTrue(perdido["cart"]["criacao_incerta"])

        self.com.preco_minor += 100_000
        propostas = self.com.contar("propose-cart")
        final = self.conversa.turno(botao=botao)
        for tocar in [b for b in self.ultima()[1]]:
            self.conversa.turno(botao=tocar)

        self.assertEqual(self.com.contar("propose-cart"), propostas)
        self.assertEqual(len(self.com.encomendas), 1)
        if "PRICE_CHANGED" in final["avisos"]:
            self.assertNaoPromete("PRICE_CHANGED")

    def test_um_upstream_na_proposta_vai_a_handoff_com_o_motivo(self) -> None:
        antigo = self.conversa.propor()
        self.com.preco_minor += 100_000
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 2
        final = self.conversa.turno(botao=antigo)

        self.assertIn("UPSTREAM_DOWN", final["avisos"])
        self.assertEqual(final["handoff_motivo"], nos_mod.MOTIVO_UPSTREAM)
        self.assertEqual(len(self.com.encomendas), 0)

    def test_sem_proposta_a_frase_nao_promete(self) -> None:
        antigo = self.conversa.propor()
        self.com.preco_minor += 100_000
        self.com.avarias["/internal/propose-cart"] = [(409, "OUT_OF_STOCK")]
        final = self.conversa.turno(botao=antigo)

        self.assertIn("PRICE_CHANGED", final["avisos"])
        self.assertIn("OUT_OF_STOCK", final["avisos"])
        self.assertEqual(len(self.com.encomendas), 0)
        self.assertNaoPromete("PRICE_CHANGED")


class LojaManual:
    """A `PortaDePagamentoManual`, so com a leitura do KAM-361."""

    def __init__(self, manual: bool = True, erro: Exception | None = None) -> None:
        self.manual = manual
        self.erro = erro
        self.pedidos: list[tuple[str, int]] = []

    async def cobra_pela_manual(
        self, tenant_id: str, total_minor: int, *, escolhida: bool = False, numerario: bool = False
    ) -> bool:
        del escolhida, numerario
        self.pedidos.append((tenant_id, total_minor))
        if self.erro is not None:
            raise self.erro
        return self.manual


class TestPedidoRegistadoDaCobrancaManual(unittest.TestCase):
    """KAM-361, defeito 2: com cobranca manual, o registo anuncia as instrucoes.

    O `MSG_PEDIDO_REGISTADO` dizia «a loja confirma o pagamento» e a mensagem
    seguinte pedia «paguei». O texto novo foi aprovado pelo fundador (D1), e sai atras da flag.
    """

    PROPOSTO = nos_mod.TEXTOS_DO_REGISTO["pedido_registado_manual"]

    def registo(self, confirmacao_dono: str = "nao_aplicavel", **portas: Any) -> str:
        conversa = Conversa(**portas)
        conversa.com.confirmacao_dono = confirmacao_dono
        botao = conversa.propor()
        antes = len(conversa.saida.enviadas)
        final = conversa.turno(botao=botao)
        self.assertTrue(final["draft"]["ok"], final["draft"])
        [(texto, _chave, _botoes)] = conversa.saida.enviadas[antes:]
        return texto

    def test_a_cobranca_manual_anuncia_as_instrucoes(self) -> None:
        loja = LojaManual()
        texto = self.registo(pagamento_depois_do_registo=True, pagamentos_manuais=loja)
        self.assertIn(self.PROPOSTO, texto)
        self.assertNotIn(nos_mod.MSG_PEDIDO_REGISTADO, texto)
        # O total que o COM devolveu, para a base o medir contra os dois tectos.
        self.assertEqual(loja.pedidos, [(test_com.TENANT, 1_250_000)])

    def test_fora_da_manual_o_texto_nao_muda(self) -> None:
        casos = {
            "sem a flag": {"pagamentos_manuais": LojaManual()},
            "loja com o facilitador": {
                "pagamento_depois_do_registo": True,
                "pagamentos_manuais": LojaManual(manual=False),
            },
            "sem a porta": {"pagamento_depois_do_registo": True},
            # Na duvida, a frase de sempre: a leitura nao tira o turno.
            "a leitura falha": {
                "pagamento_depois_do_registo": True,
                "pagamentos_manuais": LojaManual(erro=RuntimeError("base em baixo")),
            },
        }
        for nome, portas in casos.items():
            with self.subTest(caso=nome):
                texto = self.registo(**portas)
                self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, texto)
                self.assertNotIn(self.PROPOSTO, texto)

    def test_com_a_confirmacao_do_dono_por_fazer_o_texto_nao_muda(self) -> None:
        """O `pay` nao emite cobranca enquanto o dono nao confirma: nao ha instrucoes a seguir."""
        for confirmacao in ("pendente", ""):
            with self.subTest(confirmacao_dono=confirmacao):
                loja = LojaManual()
                texto = self.registo(
                    confirmacao, pagamento_depois_do_registo=True, pagamentos_manuais=loja
                )
                self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, texto)
                self.assertEqual(loja.pedidos, [], "nem se le a loja")


if __name__ == "__main__":
    unittest.main()
