"""KAM-291: o cliente que volta depois de a retencao apagar o *thread* compra de novo.

O `thread_id` e `tenant_id:contact_id` e sobrevive a tudo; o `turn_seq` vive no
*checkpoint* e a retencao do AGR apaga-o. Recomecado em 1, a proposta de quem
volta caia no mesmo ordinal, no mesmo `draft_id` e no mesmo `cart_id`, e o toque
devolvia a encomenda antiga (pela linha da TLS, ou pelo recibo da intencao no COM).

O COM e o `ComDoCarrinho` do KAM-283: o `cart_id` deriva da identidade do
rascunho e o recibo e por `(tenant, contacto, draft_id, draft_version)`, como no
`intents.ts`. A TLS e a falsa do `test_tls`, com a `tool_idempotency` em memoria:
apaga-la e a purga que a politica de retencao tem por agendar. A retencao e o
`adelete_thread` do *checkpointer*, que deixa o *thread* como a varredura o deixa
— sem nenhum *checkpoint*. As quatro combinacoes medidas na pilha, com o COM e a
base reais, estao no bloco; aqui correm sem a pilha.
"""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

import test_com
from kamba_agr.concierge import maquina
from kamba_agr.verticais.vendedor import entrada
from kamba_agr.verticais.vendedor import nos as nos_mod
from test_carrinho_entre_turnos import PEDIDO, Conversa

OUTRO = "quero comprar 3 unidades da camisa azul"
COMBINACOES = (
    ("com_linha", PEDIDO),
    ("com_linha", OUTRO),
    ("sem_linha", PEDIDO),
    ("sem_linha", OUTRO),
)


class TestQuemVoltaCompraDeNovo(unittest.TestCase):
    def setUp(self) -> None:
        self.conversa = Conversa()
        self.com = self.conversa.com

    def comprar(self, texto: str = PEDIDO) -> tuple[str, dict]:
        botao = self.conversa.propor(texto)
        return botao, self.conversa.turno(botao=botao)

    def reter(self) -> None:
        """O que a retencao do AGR faz ao *thread*: nenhum *checkpoint* fica."""
        thread = self.conversa.config["configurable"]["thread_id"]
        asyncio.run(self.conversa.grafo.checkpointer.adelete_thread(thread))
        self.assertIsNone(
            asyncio.run(self.conversa.grafo.checkpointer.aget_tuple(self.conversa.config))
        )

    def test_as_quatro_combinacoes_da_volta_dao_cada_uma_a_sua_encomenda(self) -> None:
        for linha, texto in COMBINACOES:
            with self.subTest(linha=linha, conteudo="igual" if texto == PEDIDO else "outro"):
                self.setUp()
                primeiro, final = self.comprar()
                self.assertEqual(len(self.com.encomendas), 1)
                self.reter()
                if linha == "sem_linha":
                    self.conversa.ligacao.idempotencia.clear()

                segundo, final = self.comprar(texto)

                self.assertNotEqual(segundo, primeiro)
                self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
                self.assertEqual(final["stage"], "awaiting_payment")
                self.assertEqual(len(self.com.encomendas), 2)
                self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, self.conversa.saida.enviadas[-1][0])

    def test_o_turn_seq_de_quem_volta_nao_e_o_da_primeira_conversa(self) -> None:
        """A causa, medida sem o COM: o primeiro ordinal sai do `turn_id`."""
        primeiro = self.conversa.turno("ola")
        self.reter()
        volta = self.conversa.turno("ola")
        self.assertNotEqual(volta["turn_seq"], primeiro["turn_seq"])
        self.assertEqual(volta["turn_seq"], maquina.primeiro_ordinal(volta["turn_id"]))

    def test_a_repeticao_do_toque_depois_da_volta_continua_uma_encomenda(self) -> None:
        self.comprar()
        self.reter()
        botao, _final = self.comprar()
        for _ in range(3):
            final = self.conversa.turno(botao=botao)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(self.com.encomendas), 2)


class TestOPrimeiroTurnoRepetido(unittest.TestCase):
    """O primeiro turno de um *thread* que nasce, repetido antes de o *checkpoint* chegar.

    O *job* repete o turno desde o inicio (`turno.py`), e se o processo morreu
    antes de o *checkpoint* do `ingest` chegar a base o *thread* volta a nascer,
    com o mesmo `wamid`. O primeiro ordinal tem de ser o mesmo nas duas voltas:
    um primeiro ordinal pelo relogio — a alternativa que o bloco recusa — dava
    outro rascunho e outro botao, e este ensaio fica vermelho com ela (medido
    pela revisao adversarial, que pos o relogio no lugar do `turn_id`).
    """

    def test_o_primeiro_turno_repetido_da_o_mesmo_rascunho(self) -> None:
        conversa = Conversa()
        thread = conversa.config["configurable"]["thread_id"]
        wamid = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggREPETIDO"
        primeira = conversa.turno(PEDIDO, wamid=wamid)
        botao = conversa.saida.enviadas[-1][2]
        # O *checkpoint* que nunca chegou a base: o *thread* volta a nascer.
        asyncio.run(conversa.grafo.checkpointer.adelete_thread(thread))
        segunda = conversa.turno(PEDIDO, wamid=wamid)

        self.assertEqual(segunda["turn_seq"], primeira["turn_seq"])
        self.assertEqual(segunda["cart"]["draft_id"], primeira["cart"]["draft_id"])
        self.assertEqual(conversa.saida.enviadas[-1][2], botao)
        # E o botao da primeira volta, que pode ja ter saido, cria a encomenda.
        final = conversa.turno(botao=next(b for b in botao if b.startswith("confirm:")))
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEqual(len(conversa.com.encomendas), 1)


class TestORascunhoGravadoAntesDaMudanca(unittest.TestCase):
    """O carrinho proposto com o ordinal de antes, e confirmado depois.

    Um *thread* que ja tem `turn_seq` continua a subir de um em um, e o
    `draft_id` do carrinho esta no `cart` do *checkpoint* — nao se rederiva. O
    carrinho de antes e o que a versao anterior gravava: `turn_seq` a 1 no
    primeiro turno, e o `draft_id` dele.
    """

    def test_o_botao_do_carrinho_de_antes_cria_a_encomenda(self) -> None:
        conversa = Conversa()
        thread = conversa.config["configurable"]["thread_id"]
        # O `ingest` de antes dava 1 ao primeiro turno: e esse o estado gravado.
        with mock.patch.object(
            entrada, "ordinal_seguinte", lambda e: int(e.get("turn_seq") or 0) + 1
        ):
            botao = conversa.propor()
        gravado = asyncio.run(conversa.grafo.aget_state(conversa.config)).values
        self.assertEqual(gravado["turn_seq"], 1)
        self.assertEqual(gravado["cart"]["draft_id"], maquina.draft_id(thread, 1))

        final = conversa.turno(botao=botao)

        self.assertEqual(final["turn_seq"], 2)
        self.assertNotIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEqual(len(conversa.com.encomendas), 1)
        (chave,) = conversa.com.encomendas
        self.assertEqual(chave[2], maquina.draft_id(thread, 1))


class TestOPrimeiroOrdinal(unittest.TestCase):
    def test_e_estavel_para_o_mesmo_turno(self) -> None:
        """O turno repete-se desde o inicio (`turno.py`): o ordinal nao pode mudar."""
        self.assertEqual(maquina.primeiro_ordinal("wamid.A"), maquina.primeiro_ordinal("wamid.A"))

    def test_turnos_diferentes_dao_ordinais_diferentes(self) -> None:
        vistos = {maquina.primeiro_ordinal(f"wamid.{i}") for i in range(2_000)}
        self.assertEqual(len(vistos), 2_000)

    def test_cabe_na_coluna_da_0024_com_folga(self) -> None:
        """A `draft_decisions.turn_seq` e `integer` com `CHECK (turn_seq >= 0)`."""
        for i in range(2_000):
            ordinal = maquina.primeiro_ordinal(f"wamid.{i}")
            self.assertGreaterEqual(ordinal, 1)
            self.assertLessEqual(ordinal, maquina.TECTO_DO_PRIMEIRO_ORDINAL)
        # Mil milhoes de turnos de folga ate ao tecto do `integer`.
        self.assertLessEqual(maquina.TECTO_DO_PRIMEIRO_ORDINAL + 10**9, 2**31 - 1)

    def test_o_seguinte_de_um_thread_que_ja_existe_sobe_um(self) -> None:
        self.assertEqual(maquina.ordinal_seguinte({"turn_seq": 7, "turn_id": "wamid.A"}), 8)

    def test_o_de_um_thread_que_nasce_e_o_primeiro(self) -> None:
        for vazio in ({}, {"turn_seq": None}, {"turn_seq": 0}):
            with self.subTest(vazio=vazio):
                self.assertEqual(
                    maquina.ordinal_seguinte({**vazio, "turn_id": "wamid.A"}),
                    maquina.primeiro_ordinal("wamid.A"),
                )

    def test_sem_turn_id_fica_o_um_de_antes(self) -> None:
        self.assertEqual(maquina.ordinal_seguinte({}), 1)


if __name__ == "__main__":
    unittest.main()
