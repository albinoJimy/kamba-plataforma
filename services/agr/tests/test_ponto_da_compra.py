"""KAM-589: o ponto da compra calcula-se pelo que falta ao carrinho, e segue-o em cada passo."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import Mapping
from dataclasses import replace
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
#: KAM-673. A quem nunca comprou, o nome e o numero pedem-se com o carrinho, antes do «Confirmar».
_CARRINHO: Final = (*_LEVANTA, "#Loja Talatona")
_DADOS: Final = (*_CARRINHO, "Zuleica Ndembo")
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
    NOME: _CARRINHO,
    CONTACTO: _DADOS,
    OUTROS_DADOS: _COMPLETO,
    POR_CONFIRMAR: _COMPLETO,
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

    def test_o_nome_escrito_depois_do_que_nao_se_percebeu_ainda_se_le(self) -> None:
        """KAM-673. Sem leitura do modelo, só as opções do carrinho deixavam a pergunta por responder."""
        self.ir_ate(NOME)
        self.assertEqual(self.ponto(self.fala("Rua 9, portão azul")), NOME)
        self.assertEqual(self.ponto(self.fala("Zuleica Ndembo")), CONTACTO)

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


class TestDepoisDeCancelar(NosPontos):
    """KAM-597: o que a tabela do KAM-589 mostrou."""

    def test_um_sim_ou_um_numero_nao_repoe_o_artigo_cancelado(self) -> None:
        for ponto, larga in ((POR_CONFIRMAR, "cancelar"), (ZONA, "cancelar"), (QUANTIDADE, "não quero")):
            for frase in ("sim", "2", "duas", "ok então", "sim, por favor"):
                with self.subTest(ponto=ponto, frase=frase):
                    self.ir_ate(ponto)
                    self.assertEqual(self.ponto(self.fala(larga)), SEM_CARRINHO)
                    self.assertEqual(self.carrinho(self.fala(frase)), {})

    def test_o_que_vem_pelo_meio_nao_o_traz_de_volta(self) -> None:
        for meio in ("onde fica a loja?", "ver carrinho", "#modo:entrega"):
            with self.subTest(meio):
                self.ir_ate(MODALIDADE)
                botao = self.no_ecra(meio[1:]) if meio[0] == "#" else None
                self.fala("cancelar")
                self.conversa.turno(botao=botao) if botao else self.fala(meio)
                self.assertEqual(self.carrinho(self.fala("sim")), {})

    def test_um_ok_pelo_meio_nao_impede_de_o_querer(self) -> None:
        self.ir_ate(POR_CONFIRMAR)
        for frase in ("cancelar", "ok", "sim"):
            self.fala(frase)
        self.assertEqual(sum(self.carrinho(self.fala("quero essa")).values()), 1)

    def test_quem_volta_a_falar_do_artigo_compra_o(self) -> None:
        for frase, quantas in (("quero essa", 1), ("sim, quero", 1), ("quero 2", 2), ("2 unidades", 2)):
            with self.subTest(frase):
                self.ir_ate(POR_CONFIRMAR)
                self.fala("cancelar")
                self.assertEqual(sum(self.carrinho(self.fala(frase)).values()), quantas)
                self.assertEqual(sum(self.carrinho(self.fala("3")).values()), 3, "a quantidade volta a corrigir-se")

    def test_cancelar_e_perguntar_no_mesmo_lote(self) -> None:
        self.ir_ate(POR_CONFIRMAR)
        self.fala("cancela", "onde fica a loja?")
        self.assertEqual(self.carrinho(self.fala("sim")), {})


class TestNaListaDosPontos(NosPontos):
    def test_um_numero_solto_e_o_ponto_e_nao_a_quantidade(self) -> None:
        for *ditas, onde in (("2", "Loja 2 Viana"), ("1", "Loja Talatona"), ("o 2", "Loja 2 Viana"), ("ok, 2 por favor", "Loja 2 Viana"),
                            ("2", "obrigado", "Loja 2 Viana")):
            with self.subTest(ditas):
                tinha = self.carrinho(self.ir_ate(PONTO_DE_LEVANTAMENTO))
                final = self.fala(*ditas)
                self.assertEqual((self.carrinho(final), self.ponto(final)), (tinha, NOME))
                self.assertIn(f"Levantar em: {onde}", self.texto)

    def test_o_que_diz_a_quantidade_continua_a_ser_a_quantidade(self) -> None:
        for frase, quantas in (("quero 2", 2), ("2 unidades", 2), ("5", 5)):
            with self.subTest(frase):
                self.ir_ate(PONTO_DE_LEVANTAMENTO)
                final = self.fala(frase)
                self.assertEqual((sum(self.carrinho(final).values()), self.ponto(final)), (quantas, PONTO_DE_LEVANTAMENTO))


class TestComUmPedidoPorPagar(NosPontos):
    def pergunta(self, frase: str) -> dict[str, Any]:
        self.ir_ate(POR_PAGAR)
        self.encomendas.lidas = tuple(replace(e, cancelamento="cliente") for e in self.encomendas.lidas)
        return self.fala(frase)

    def test_cancelar_pergunta_pelo_pedido_e_nao_se_esquece_dele(self) -> None:
        final = self.pergunta("cancelar")
        self.assertRegex(self.texto, r"Quer cancelar o pedido \w+\?$")
        self.assertEqual(self.ponto(final), POR_PAGAR)
        self.assertEqual(self.ponto(self.fala("não")), POR_PAGAR)

    def test_nao_quero_e_deixa_estar_dizem_que_ele_continua(self) -> None:
        for frase in ("não quero", "deixa estar"):
            with self.subTest(frase):
                self.assertEqual(self.ponto(self.pergunta(frase)), POR_PAGAR)
                self.assertIn("continua registado", self.texto)


if __name__ == "__main__":
    unittest.main()
