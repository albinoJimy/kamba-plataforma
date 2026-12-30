"""KAM-589: o ponto da compra calcula-se pelo que falta ao carrinho, e segue-o em cada passo."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import Mapping
from typing import Any, Final

from kamba_agr.verticais.vendedor.apoio import TTL_DO_CARRINHO_S
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.identificacao import PRAZO_DA_PERGUNTA_S
from kamba_agr.verticais.vendedor.ponto_da_compra import (
    BAIRRO,
    COM_CARRINHO,
    CONTACTO,
    MODALIDADE,
    MORADA,
    NOME,
    OUTROS_DADOS,
    PONTO_DE_LEVANTAMENTO,
    PONTOS,
    POR_CONFIRMAR,
    POR_PAGAR,
    QUANTIDADE,
    SEM_CARRINHO,
    SEM_NADA_A_PERDER,
    VARIANTE,
    ZONA,
    ponto_da_compra,
)
from kamba_agr.verticais.vendedor.textos import TEXTOS_DAS_ESCOLHAS
from langgraph.types import Command
from test_carrinho_de_varias_linhas import _loja
from test_estado_da_conversa import ComEstado
from test_ficha_do_produto import Fichas
from test_menu_de_entrada import aberta
from test_ponto_de_levantamento import TALATONA
from test_ponto_de_levantamento import VIANA as LOJA_2
from test_variantes_na_conversa import POLO, STOCK_DO_POLO, Loja
from test_vendedor import Handoff

_PEDE: Final = ("quero comprar uma camisa azul",)
_ENTREGA: Final = (*_PEDE, "#modo:entrega")
_COM_ZONA: Final = (*_ENTREGA, "#Maianga")
_LEVANTA: Final = (*_PEDE, "#modo:levantamento")
_RESUMO: Final = (*_LEVANTA, "#Loja Talatona")
_DADOS: Final = (*_RESUMO, "#confirm:", "Zuleica Ndembo")
_COMPLETO: Final = (*_DADOS, "#dados:numero:whatsapp")

#: Como se chega a cada ponto: o que se escreve, e com `#` a opcao em que se toca, pelo id ou pelo titulo.
CAMINHOS: Final[Mapping[str, tuple[str, ...]]] = {
    SEM_CARRINHO: ("olá",),
    VARIANTE: ("quero comprar uma camisa polo",),
    QUANTIDADE: ("tem camisa azul?", "#art:comprar:"),
    MODALIDADE: _PEDE,
    ZONA: _ENTREGA,
    BAIRRO: _COM_ZONA,
    MORADA: (*_COM_ZONA, "#Cassenda"),
    PONTO_DE_LEVANTAMENTO: _LEVANTA,
    NOME: (*_RESUMO, "#confirm:"),
    CONTACTO: _DADOS,
    OUTROS_DADOS: _COMPLETO,
    POR_CONFIRMAR: _RESUMO,
    POR_PAGAR: (*_COMPLETO, "#confirm:"),
}


class NosPontos(ComEstado):
    """Uma conversa que chega a um ponto da compra, pelo grafo inteiro."""

    PORTAS = {**ComEstado.PORTAS, "pontos": True}

    def ir_ate(self, ponto: str) -> dict[str, Any]:
        polo = [Produto(c.sku, c.nome, "fixo", 1_000_000, STOCK_DO_POLO[c.sku]) for c in POLO.combinacoes]
        polo = [Produto("polo", "Camisa Polo", "a_partir_de", 1_000_000, 9), *polo]
        self.nova_conversa(polo if ponto == VARIANTE else _loja(), variantes=Loja(POLO), fichas=Fichas(), hnd=Handoff())
        self.com.pontos = [dict(TALATONA), dict(LOJA_2)]
        if ponto == OUTROS_DADOS:
            self.com.pede.append("email")
        final: dict[str, Any] = {}
        for passo in CAMINHOS[ponto]:
            final = self.conversa.turno(botao=self.no_ecra(passo[1:])) if passo[0] == "#" else self.fala(passo)
        self.encomendas.lidas = tuple(aberta(n, total_minor=t) for n, t in self.com.registados.items())
        return final

    def no_ecra(self, qual: str) -> str:
        saida = self.conversa.saida
        botoes = [(b, "") if isinstance(b, str) else (b["id"], b["titulo"]) for b in saida.enviadas[-1][2]]
        opcoes = [*botoes, *((l["id"], l["titulo"]) for l in saida.listas[-1])]
        serve = [i for i, titulo in opcoes if i.startswith(qual) or titulo == qual]
        self.assertTrue(serve, f"sem «{qual}» em {opcoes}: {self.texto}")
        return serve[0]

    def ponto(self, final: Mapping[str, Any]) -> str:
        return ponto_da_compra(self.deps(), final)


class TestOPonto(NosPontos):
    def test_cada_ponto_tem_um_caminho_e_o_caminho_acaba_nele(self) -> None:
        self.assertEqual(set(CAMINHOS), PONTOS, "um ponto novo diz como se la chega")
        for ponto in CAMINHOS:
            with self.subTest(ponto):
                final = self.ir_ate(ponto)
                self.assertEqual(self.ponto(final), ponto)
                self.assertIs(bool(self.carrinho(final)), ponto in COM_CARRINHO)

    def test_ha_carrinho_ou_nao_ha(self) -> None:
        self.assertFalse(COM_CARRINHO & SEM_NADA_A_PERDER)

    def test_uma_pergunta_a_meio_nao_muda_o_ponto(self) -> None:
        """O passo do KAM-416 mudava aqui, com o carrinho ainda aberto."""
        for ponto in (MODALIDADE, ZONA, MORADA, PONTO_DE_LEVANTAMENTO, POR_CONFIRMAR):
            for frase in ("tem perfume rosa?", "onde fica a loja?"):
                with self.subTest(ponto=ponto, frase=frase):
                    self.ir_ate(ponto)
                    self.assertEqual(self.ponto(self.fala(frase)), ponto)

    def test_um_carrinho_que_vence_deixa_de_contar(self) -> None:
        final = self.ir_ate(ZONA)
        self.conversa.relogio.avancar(TTL_DO_CARRINHO_S + 1)
        self.assertEqual(self.ponto(final), SEM_CARRINHO)

    def test_a_pergunta_do_nome_vence_antes_do_carrinho(self) -> None:
        final = self.ir_ate(NOME)
        final["cart"]["expira_at"] += PRAZO_DA_PERGUNTA_S  # um carrinho renovado por outro toque
        self.conversa.relogio.avancar(PRAZO_DA_PERGUNTA_S + 1)
        self.assertEqual(self.ponto(final), POR_CONFIRMAR)

    def test_a_zona_dita_com_o_com_em_baixo_ainda_e_a_zona(self) -> None:
        final = self.ir_ate(BAIRRO)
        final["cart"]["entrega"].pop("morada_id")
        self.assertEqual(self.ponto(final), ZONA)

    def test_um_artigo_novo_depois_de_um_pedido_registado(self) -> None:
        """O pedido fica por pagar, e a compra em curso e a do artigo a vista."""
        self.ir_ate(POR_PAGAR)
        final = self.fala("tem perfume rosa?")
        self.assertEqual((self.ponto(final), final["stage"]), (QUANTIDADE, "awaiting_payment"))
        self.assertEqual(self.ponto(self.fala("2")), MODALIDADE)

    def test_o_carrinho_continua_guardado_depois_de_um_colega_fechar_a_conversa(self) -> None:
        """**A unica resposta que o KAM-589 muda.** O `stage` fica `done` com o carrinho aberto, e pelo `stage` nao
        havia carrinho: «deixa estar» esvaziava-o sem perguntar, que era o que o KAM-587 veio impedir."""
        for desfecho in ("resolved", "timeout"):
            with self.subTest(desfecho):
                tinha = self.carrinho(self.ir_ate(ZONA))
                self.fala("falar com um colega")
                fechada = asyncio.run(
                    self.conversa.grafo.ainvoke(Command(resume={"outcome": desfecho}), self.conversa.config)
                )
                self.assertEqual((fechada["stage"], self.ponto(fechada)), ("done", ZONA))
                self.assertEqual(self.carrinho(self.fala("deixa estar")), tinha)
                self.assertEqual(self.texto, TEXTOS_DAS_ESCOLHAS["quer_esvaziar"])


if __name__ == "__main__":
    unittest.main()
