"""KAM-509: a nota que quem atende na loja le ao abrir uma conversa que lhe passaram."""

from __future__ import annotations

import asyncio
import time
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

from kamba_agr import pagamento_por_concluir as pc
from kamba_agr.encomendas_abertas import EncomendaAberta, EncomendasPorLer
from kamba_agr.nota_do_colega import FRASE_DO_MOTIVO, FRASE_SEM_MOTIVO, frase_do_motivo, nota_do_pedido
from kamba_agr.tls.preparacao import MOTIVO_DA_FALTA
from kamba_agr.tls.saida_da_encomenda import MOTIVO_DA_PASSAGEM
from kamba_agr.verticais.vendedor import encomendas, nos
from kamba_agr.verticais.vendedor.apoio import MOTIVOS_DE_HANDOFF, Dependencias

N = "M87ARMRH"
PEDIU = "O cliente pediu para falar com uma pessoa."


def pedido(numero: str = N, estado: str = "aguarda_pagamento", **mais: Any) -> EncomendaAberta:
    return EncomendaAberta(f"id-{numero}", numero, estado, 750_000, **mais)


class Com:
    """O filtro e a pagina do COM: sem `com_concluidas` so vem as por concluir, e nunca mais de vinte."""

    def __init__(self, *pedidos: EncomendaAberta, falha: bool = False, demora: float = 0) -> None:
        self.pedidos, self.falha, self.demora, self.lidas = pedidos, falha, demora, []

    def ler(self, **quais: Any) -> tuple[EncomendaAberta, ...]:
        self.lidas.append(quais)
        if self.falha:
            raise EncomendasPorLer("com_indisponivel")
        time.sleep(self.demora)
        fechados = () if quais.get("com_concluidas") else ("entregue", "cancelada", "expirada", "reembolsada")
        return tuple(p for p in self.pedidos if p.estado not in fechados)[:20]


def nota(com: Com | None = None, **estado: Any) -> str:
    deps = replace(Dependencias(tools=None, saida=None), relogio=lambda: 1_000.0, encomendas_abertas=com)
    base = {
        "tenant_id": "t", "contact_id": "c", "turn_id": "m", "vertical": "vendedor", "persona": "cliente",
        "handoff_motivo": "pedido_humano", "intent": "humano", "stage": "awaiting_payment", "avisos": ("NOT_FOUND",),
    }
    return asyncio.run(nos._nota(deps, {**base, **estado}))


class TestANota(unittest.TestCase):
    def test_a_da_volta_no_telefone_diz_que_o_pedido_foi_entregue(self) -> None:
        """26/12: «motivo=pedido_humano; intencao=humano; estagio=awaiting_payment», com o pedido entregue."""
        com = Com(pedido(estado="entregue"), pedido("AAAA2222", "cancelada"))
        self.assertEqual(nota(com), f"{PEDIU}\nÚltimo pedido, {N}: entregue.")
        quem = {"tenant_id": "t", "contact_id": "c", "turn_id": "m"}
        self.assertEqual(com.lidas, [quem, {**quem, "com_concluidas": True}])

    def test_um_por_concluir_atras_de_vinte_fechados_aparece(self) -> None:
        com = Com(*(pedido(f"AAAA22{i}", "cancelada") for i in range(22, 42)), pedido(estado="paga"))
        self.assertEqual(nota(com), f"{PEDIU}\nPedido {N}: pago.")

    def test_um_com_lento_nao_trava_a_passagem(self) -> None:
        with mock.patch.object(encomendas, "PRAZO_DA_NOTA_S", 0.02):
            self.assertIn("não conseguiu ver os pedidos", nota(Com(pedido(), demora=0.2)))

    def test_diz_o_ponto_de_cada_pedido_por_concluir(self) -> None:
        parte = pc.PagamentoPorConcluir("parcial", 250_000, 500_000, "2099-01-01T00:00:00Z")
        for um, dito in (
            (pedido(), "à espera do pagamento"),
            (pedido(cobranca_vencida=True), "prazo de pagamento terminado"),
            (pedido(pagamento=parte), "falta pagar uma parte"),
            (pedido(estado="paga", preparacao="em_preparacao"), "em preparação, pago"),
            (pedido(estado="em_entrega"), "a caminho"),
        ):
            with self.subTest(dito):
                self.assertEqual(nota(Com(um, pedido("AAAA2222", "entregue"))), f"{PEDIU}\nPedido {N}: {dito}.")

    def test_com_muitos_diz_tres_e_que_ha_mais(self) -> None:
        linhas = nota(Com(*(pedido(f"AAAA222{i}") for i in range(4)))).split("\n")
        self.assertEqual(len(linhas), 5)
        self.assertEqual(linhas[-1], "Tem mais pedidos por concluir. Veja-os no painel.")
        self.assertEqual(len(nota(Com(*(pedido(f"AAAA222{i}") for i in range(3)))).split("\n")), 4)

    def test_sem_pedidos_e_sem_os_poder_ler(self) -> None:
        self.assertEqual(nota(Com()), f"{PEDIU}\nAinda não tem pedidos nesta loja.")
        # Um estado que nao conhecemos nao e «nao tem pedidos».
        self.assertEqual(nota(Com(pedido(estado="novo_estado"))), PEDIU)
        self.assertIn("não conseguiu ver os pedidos", nota(Com(falha=True)))
        self.assertEqual(nota(None), PEDIU)

    def test_o_carrinho_por_pedir(self) -> None:
        carrinho = {"linhas": [{"sku": "s"}], "ofertas": [{"sku": "s"}], "expira_at": 2_000.0}
        frase = "Tem artigos no carrinho, ainda por pedir."
        self.assertIn(frase, nota(Com(), cart=carrinho))
        self.assertNotIn(frase, nota(Com(), cart={**carrinho, "expira_at": 999.0}))
        self.assertNotIn(frase, nota(Com(), cart={**carrinho, "draft_gasto": True}))

    def test_o_orcamento_e_o_que_quis_cancelar(self) -> None:
        dita = nota(
            Com(pedido()), handoff_motivo="orcamento_aceite", orcamento={"referencia": "ORC-ABCD"},
            cancelamento_pedido={"em": 999.0, "quer": True, "pedidos": [N]},
        )
        varios = nota(Com(), cancelamento_pedido={"em": 999.0, "quer": True, "pedidos": ["A", "B", "C"]})
        self.assertIn("O cliente quer cancelar os pedidos A, B e C.", varios)
        self.assertEqual(
            dita.split("\n"),
            [FRASE_DO_MOTIVO["orcamento_aceite"], "Orçamento: ORC-ABCD.", f"O cliente quer cancelar o pedido {N}.",
             f"Pedido {N}: à espera do pagamento."],
        )

    def test_o_dono_e_os_servicos_nao_leem_pedidos(self) -> None:
        com = Com(pedido())
        self.assertEqual(nota(com, persona="dono"), "O dono da loja pediu, no assistente, para falar com uma pessoa.")
        for motivo in FRASE_DO_MOTIVO:
            self.assertNotIn("cliente", nota(com, persona="dono", handoff_motivo=motivo))
        self.assertEqual(nota(com, vertical="servicos"), PEDIU)
        self.assertEqual(com.lidas, [])


class TestAsFrases(unittest.TestCase):
    def test_um_assunto_recusado_nao_passa_por_saude(self) -> None:
        """O motivo `saude` e tambem o da cerveja, das apostas e do credito."""
        self.assertNotIn("saúde", nota(Com(), handoff_motivo="saude"))

    def test_cada_motivo_tem_a_dele_e_nenhuma_leva_codigos(self) -> None:
        self.assertEqual(set(FRASE_DO_MOTIVO), {*MOTIVOS_DE_HANDOFF, MOTIVO_DA_FALTA, MOTIVO_DA_PASSAGEM})
        self.assertEqual(frase_do_motivo("outro"), FRASE_SEM_MOTIVO)
        for motivo in (*FRASE_DO_MOTIVO, "outro"):
            dita = nota(Com(pedido(estado="paga")), handoff_motivo=motivo) + nota_do_pedido(motivo, N)
            self.assertNotRegex(dita, r"[_=;]")


if __name__ == "__main__":
    unittest.main()
