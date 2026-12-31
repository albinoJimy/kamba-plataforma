"""KAM-587: conversas inteiras ao acaso, e em cada passo a conversa, o pedido e o pagamento concordam.

Os outros ensaios escrevem a conversa que alguem imaginou. Aqui ninguem a imagina: frases soltas, botoes de agora e
botoes antigos em qualquer ordem, com um modelo que responde **ao acaso**, que se cala e que falha. Se uma leitura
errada do modelo pudesse mudar o carrinho, um pedido ou um pagamento, era aqui que se via.

A semente e o numero da conversa, e um erro diz a conversa toda. `KAMBA_CONVERSAS=2000` corre mais.
"""

from __future__ import annotations

import os
import random
import unittest
from collections import Counter
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any
from unittest import mock

import test_carrinho_de_varias_linhas as linhas
from kamba_agr import pagamento_por_concluir as ppc
from kamba_agr.dados_do_cliente import DadosDoCliente
from kamba_agr.guardas.prompt import como_dados
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.moradas_de_entrega import MoradasPeloCom
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.tls.erros import ToolResult
from kamba_agr.verticais.vendedor import pagamento
from kamba_agr.verticais.vendedor.apoio import TOOLS_DO_VENDEDOR, TTL_DO_CARRINHO_S
from kamba_agr.verticais.vendedor.classificador import INTENCOES_DO_MODELO, PERIGO, interpretar
from kamba_agr.verticais.vendedor.entrega import separar_a_morada
from kamba_agr.verticais.vendedor.identificacao import separar
from kamba_agr.verticais.vendedor.ponto_da_compra import COM_CARRINHO, ponto_da_compra
from test_dados_do_cliente import ComDosDados, _ClienteDaConversa, pelo_turno
from test_entrega_ao_domicilio import ComDasEntregas
from test_menu_de_entrada import ComMenu, aberta
from test_menu_de_entrada import pagamento as por_concluir
from test_revisao_da_encomenda import ComDaRevisao, ComRevisao

CONVERSAS = int(os.environ.get("KAMBA_CONVERSAS", "60"))
PASSOS = 16

#: O que diz com as letras todas que se larga o carrinho, ou parte dele.
LARGAM = ("cancelar", "quero cancelar o pedido", "esvazia o carrinho", "tira a camisa azul")
#: Compram, e so elas podem juntar.
COMPRAM = ("quero comprar uma camisa azul", "quero 3 camisa azul", "2 perfume rosa", "3", "quero mais uma")
PAGARAM = ("já paguei", "paguei agora", "fiz a transferência")
PEDEM_UM_COLEGA = ("falar com um colega", "quero falar com o dono")
#: Vagas, da loja, do pedido e do bairro. **Nenhuma muda o carrinho, um pedido ou um pagamento.**
NAO_MUDAM = (
    "ola", "obrigado", "menu", "voltar", "e a outra?", "bué fixe mano", "mudei de ideias", "não percebi nada",
    "tem camisa azul?", "quanto custa a camisa azul?", "quero saber se já saiu", "quanto tempo falta?",
    "não quero esta cor", "deixa estar", "não quero", "não", "os meus pedidos", "onde está o meu pedido?",
    "quero pagar", "como pago?", "quero mudar a morada", "quanto custa a entrega?", "quero devolver",
    "quero corrigir o meu nome", "qual é o horário?", "confirmar", "pode avançar", "chama a chefia", "mano, e então?",
    "Rua 5, junto ao banco", "é Rua 9", "Maianga", "levantar na loja",
)  # fmt: skip
#: Nenhum se guarda como morada, bairro ou nome.
COMANDOS = ("menu", "voltar", "cancelar", "ver carrinho")
#: Ficam de fora da comparacao: respondem a uma pergunta nossa, e a resposta depende dela.
RESPONDEM = ("ok", "sim", "o segundo", "ver carrinho")
FRASES = (*LARGAM, *COMPRAM, *COMPRAM, *COMPRAM, *PAGARAM, *NAO_MUDAM, *RESPONDEM)

DE_UM_COLEGA = ("falar_com_humano", "menu:humano")
#: So estes toques registam um pedido.
REGISTAM = ("confirm:", "meio:")
#: O caminho ate la, e o que se declara depois.
A_COMPRA = (*REGISTAM, "modo:", "ponto:", "dados:numero:whatsapp", "dados:saltar:", "pago:")


class Com(ComDosDados, ComDasEntregas, ComDaRevisao):
    """O COM, com um numero e um total por pedido: o do duplo e sempre o mesmo."""

    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.registados: dict[str, int] = {}
        self.declarados: list[str] = []

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if resposta.estado == 200 and corpo["entrega_modo"] == "entrega":
            resposta.corpo["valor"].pop("levantamento", None)
        return resposta

    def transporte(self, url: str, cabecalhos: Any, corpo: dict[str, Any], timeout: float) -> RespostaDoCom:
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if url.endswith("/internal/create-order") and resposta.estado == 200:
            ordem = list(self.encomendas.values()).index(resposta.corpo["valor"]["orderId"])
            numero = f"K7H3Q{'ABCDEFGHJK'[ordem // 10]}{'ABCDEFGHJK'[ordem % 10]}Z"
            resposta.corpo["valor"]["numeroPublico"] = numero
            self.registados.setdefault(numero, int(corpo["total_esperado_minor"]))
        return resposta


class ModeloAoAcaso:
    """Le mal de proposito: uma palavra qualquer da lista, `nao_sei`, lixo, ou uma avaria."""

    def __init__(self, sorte: random.Random) -> None:
        self.sorte, self.vistos, self.perigo = sorte, [], False

    def com_estado(self, texto: str, _estado: Mapping[str, Any], ponto: str | None = None) -> str | None:
        self.vistos.append((texto, ponto))
        dito = self.sorte.choice((*INTENCOES_DO_MODELO, "nao_sei", "confirmar", "cancelar", None))
        self.perigo = dito == PERIGO
        if dito is None:
            raise TempoEsgotado("ensaio")
        return interpretar(dito)


class Geradas(ComMenu, ComRevisao):
    COM = Com
    PORTAS = {
        **ComRevisao.PORTAS,
        "entrega": True,
        "comprovativo": True,
        "paguei_escolhe_o_pedido": True,
        "estado_da_conversa": True,
        "tools_permitidas": (*TOOLS_DO_VENDEDOR, "declarar_pagamento"),
    }

    def setUp(self) -> None:
        remendo = mock.patch("kamba_agr.dados_do_cliente.com_tenant", lambda *_a, **_k: None)
        remendo.start()
        self.addCleanup(remendo.stop)
        invocar = pagamento._invocar

        async def com_o_pagamento(deps: Any, estado: Any, nome: str, argumentos: dict[str, Any], **mais: Any) -> Any:
            return self._declarar(argumentos) if nome == "declarar_pagamento" else await invocar(deps, estado, nome, argumentos, **mais)

        remendo = mock.patch.object(pagamento, "_invocar", com_o_pagamento)
        remendo.start()
        self.addCleanup(remendo.stop)
        super().setUp()

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        caso, self.vezes = self, 0

        class Porta:
            def __getattr__(self, nome: str) -> Any:
                return getattr(MoradasPeloCom(caso.com.cliente()), nome)

        dados = DadosDoCliente(
            _ClienteDaConversa(self), abrir_ligacao=lambda: None, aviso=lambda *_: None, com_copia=True
        )
        super().nova_conversa(produtos, **{"moradas": Porta(), "dados_do_cliente": dados, **portas})

    def _declarar(self, argumentos: dict[str, Any]) -> ToolResult:
        por_pagar = [n for n in self.com.registados if n not in self.com.declarados]
        qual = argumentos.get("pedido") or (por_pagar[0] if len(por_pagar) == 1 else None)
        if qual is None or qual not in self.com.registados:
            return ToolResult(ok=True, data={"desfecho": "qual_pedido"})
        if qual in self.com.declarados:
            return ToolResult(ok=True, data={"desfecho": "ja_declarado", "numero_publico": qual})
        self.com.declarados.append(qual)
        return ToolResult(ok=True, data={"desfecho": "declarado", "numero_publico": qual})

    def fala(self, *frases: str) -> dict[str, Any]:
        self.vezes += 1
        return pelo_turno(
            self.conversa, f"m{self.vezes}", frases,
            dados=lambda g, thread, textos: separar(g, thread, textos, self.conversa.relogio()),
            morada=separar_a_morada,
        )  # fmt: skip

    def deps(self) -> Any:
        """So o que o `ponto_da_compra` le das portas da conversa."""
        return SimpleNamespace(
            relogio=self.conversa.relogio, ttl_do_carrinho_s=TTL_DO_CARRINHO_S, entrega=True, variantes=True
        )

    def carrinho(self, final: Mapping[str, Any]) -> dict[str, int]:
        """As linhas do carrinho a que ainda se pode juntar."""
        c = final.get("cart") or {}
        if not c.get("cart_id") or c.get("draft_gasto") or float(c.get("expira_at") or 0) <= self.conversa.relogio():
            return {}
        return {l["sku"]: l["qty"] for l in c.get("linhas") or ()}

    def conversar(self, semente: int) -> tuple[Counter[str], int]:
        """Uma conversa. Devolve o que se contou, e quantas vezes se chamou o modelo."""
        sorte = random.Random(semente)
        modelo = ModeloAoAcaso(sorte)
        self.nova_conversa(linhas._loja(), classificador=modelo)
        if sorte.random() < 0.8:
            # Um cliente que ja deu os dados: a compra fica a tres toques, e chega-se ao pedido e ao pagamento.
            self.com.ficha = {"nome": ("dado", "Zuleica Ndembo"), "numero": ("whatsapp", None)}
        vistos: dict[str, int] = {}
        historia: list[str] = []
        antes: dict[str, int] = {}
        contas: Counter[str] = Counter()
        for passo in range(PASSOS):
            saida, enviadas = self.conversa.saida, len(self.conversa.saida.enviadas)
            pedidos, declarados = dict(self.com.registados), list(self.com.declarados)
            chamadas = len(modelo.vistos)
            self.encomendas.lidas = tuple(
                aberta(n, total_minor=t, pagamento=por_concluir(ppc.EM_VERIFICACAO if n in declarados else ppc.EM_PROCESSAMENTO))
                for n, t in pedidos.items()
            )
            if sorte.random() < 0.04:
                self.conversa.relogio.avancar(2 * 86_400)  # o carrinho venceu
                antes = {}
            botao = frase = ""
            de_agora = [b for b, quando in vistos.items() if quando == passo - 1]
            ids = de_agora if de_agora and sorte.random() < 0.8 else list(vistos)
            if sorte.random() < 0.95:
                ids = [b for b in ids if b not in DE_UM_COLEGA]  # um colega acaba a conversa
            if len(declarados) < len(pedidos) and sorte.random() < 0.3:
                frase = sorte.choice(PAGARAM)  # senao declara-se em tres conversas de 350 (KAM-599)
                historia.append(frase)
                final = self.fala(frase)
            elif ids and sorte.random() < 0.6:
                botao = sorte.choices(ids, [4 if b.startswith(A_COMPRA) else 1 for b in ids])[0]
                historia.append(f"[{botao}]")
                final = self.conversa.turno(botao=botao)
            else:
                frase = sorte.choice(FRASES if sorte.random() < 0.98 else PEDEM_UM_COLEGA)
                historia.append(frase)
                final = self.fala(frase)
            onde = f"semente {semente}: " + " / ".join(historia)
            novas = saida.enviadas[enviadas:]
            for i, (_texto, _chave, botoes) in enumerate(novas, start=enviadas):
                ids = [b if isinstance(b, str) else b["id"] for b in botoes] + [l["id"] for l in saida.listas[i]]
                vistos.update(dict.fromkeys(ids, passo))
                # O «Confirmar» que sai e o do carrinho que se ve.
                for b in ids:
                    if b.startswith("confirm:"):
                        self.assertEqual(b.removeprefix("confirm:"), (final.get("cart") or {}).get("cart_id"), onde)
            depois, passou = self.carrinho(final), bool(final.get("handoff"))

            self.assertTrue(novas or passou, f"calado. {onde}")
            self.assertEqual(final.get("stage") == "awaiting_confirm", bool(depois), f"o ponto e o carrinho. {onde}")
            self.assertEqual(ponto_da_compra(self.deps(), final) in COM_CARRINHO, bool(depois), f"o ponto da compra. {onde}")
            if self.com.registados != pedidos:
                self.assertTrue(botao.startswith(REGISTAM), f"registou sem o toque. {onde}")
                self.assertEqual(len(self.com.registados), len(pedidos) + 1, onde)
                self.assertEqual(depois, {}, f"registou e ficou com o carrinho. {onde}")
                contas["pedidos"] += 1
            if self.com.declarados != declarados:
                self.assertTrue(frase in PAGARAM or botao.startswith("pago:"), f"declarou sem o dizer. {onde}")
                contas["declarados"] += 1
            if frase in NAO_MUDAM:
                self.assertEqual(depois, antes, f"mudou o carrinho. {onde}")
            escrito = [m.get(c) for m in self.com.moradas.values() for c in ("bairro", "referencia")]
            escrito += [valor for _, valor in self.com.ficha.values()]
            self.assertFalse(set(COMANDOS) & set(escrito), f"guardou um comando. {onde}")
            if passou:
                # KAM-607: a leitura do perigo e a unica do modelo que passa a conversa sem perguntar.
                do_perigo = modelo.perigo and len(modelo.vistos) > chamadas and final["handoff_motivo"] == PERIGO
                self.assertTrue(
                    do_perigo or frase in PEDEM_UM_COLEGA or frase in RESPONDEM or botao in DE_UM_COLEGA,
                    f"passou a um colega. {onde}",
                )
            contas["turnos"] += 1
            contas["textos"] += bool(frase)
            contas["com o modelo"] += len(modelo.vistos) > chamadas
            for _, ponto in modelo.vistos[chamadas:]:
                self.assertIsNotNone(ponto, onde)
                como_dados("ponto_da_conversa", str(ponto))
                self.assertNotRegex(str(ponto), r"\d", f"um valor ou um numero no que o modelo ve. {onde}")
            antes = depois
            if passou:
                break
        return contas, len(modelo.vistos)


class TestConversasGeradas(Geradas):
    def test_nenhuma_conversa_fica_num_estado_que_nao_bate_certo(self) -> None:
        contas: Counter[str] = Counter()
        for semente in range(CONVERSAS):
            desta, chamadas = self.conversar(semente)
            contas += desta
            self.assertLessEqual(chamadas, 2 * desta["textos"], "ate duas chamadas por mensagem")
        # Sem isto, um gerador que nao chegasse a comprar passava sempre.
        for oque in ("pedidos", "declarados", "com o modelo"):
            self.assertGreater(contas[oque], 0, contas)
        if os.environ.get("KAMBA_CONVERSAS"):
            print(contas)


if __name__ == "__main__":
    unittest.main()
