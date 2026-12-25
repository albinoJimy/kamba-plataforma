"""KAM-475: um aviso ao cliente que nasce fora do modo `bot` guarda-se, e sai na volta.

Pelo consumidor real, com a base e o COM em duplo. O SQL contra o PostgreSQL esta em
`db/tests_agr/test_avisos_guardados.py`; o guarda do envio e a nota no Chatwoot, no `core-ts` e no
`worker-canal`.
"""

from __future__ import annotations

import asyncio
import unittest
import uuid
from dataclasses import replace
from dataclasses import replace
from typing import Any
from unittest import mock

from base_de_eventos import NotaEspia
from kamba_agr import metricas as m
from kamba_agr.eventos import guardados as g
from kamba_agr.eventos import handlers
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.eventos.encomenda import EncomendaPorLer
from kamba_agr.eventos.notificacao import NotificacaoIndisponivel
from kamba_agr.handoff.portas import HandoffIndisponivel
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls import preparacao as p
from test_eventos import CONTACTO, CONVERSA, TENANT, com_conversa, envelope_cru, envelope_do_pagamento, tabela_do_registo
from test_preparacao_da_encomenda import AS_LINHAS_DO_PONTO, Passagens, falta, lida, passo
from test_referencia_ao_cliente import (
    ORDEM,
    TEXTO_ESPERADO,
    EncomendaFixa,
    OutboundEspiao,
    envelope_da_referencia,
    envelope_de_paga,
    leitura,
    monta,
)

T = p.TEXTOS_DA_PREPARACAO

#: Como a conversa pode nao estar com o assistente, e o motivo que fica escrito.
FORA_DO_BOT: dict[str, tuple[dict[str, Any], str]] = {
    "com um colega": ({"modo": "humano"}, "modo_humano"),
    "com o dono": ({"modo": "dono"}, "modo_dono"),
    "em pausa": ({"modo": "pausada"}, "modo_pausada"),
    "passagem a espera": ({"modo": "bot", "handoff_a_espera": True}, "passagem_a_espera"),
}


def simples(tipo: str, versao: int = 1, **payload: Any) -> dict[str, Any]:
    return envelope_cru(tipo=tipo, versao=versao, payload={"order_id": ORDEM, **payload})


SAIDAS = ("seguir_sem_ele", "pedir_reembolso")

#: Os avisos do ticket, um por linha da tabela dele, com a encomenda como o COM a le.
AVISOS: dict[str, tuple[dict[str, Any], Any]] = {
    "pago": (envelope_de_paga(), leitura("paga")),
    "a ser preparado": (passo("em_preparacao"), lida(estado="em_preparacao")),
    "pronto": (passo(), lida()),
    "artigo em falta": (falta(), lida(estado="em_preparacao", saidas=SAIDAS)),
    "referencia": (envelope_da_referencia(), leitura()),
    "expirado": (simples("order.expired", expira_at="2026-11-04T14:03:11.482Z"), leitura("expirada")),
    "cancelado pela loja": (simples("order.cancelled", motivo="dono_recusa"), leitura("cancelada")),
    "referencia recusada": (
        simples("payment.reference_failed", 3, motivo="falha_tecnica"),
        leitura(),
    ),
}


class ComGuardados(unittest.TestCase):
    #: Os consumidores. `None` sao os do Vendedor real.
    tabela: Any = None
    #: As flags do consumidor, para os avisos que so existem com uma.
    flags: dict[str, Any] = {}

    def setUp(self) -> None:
        self.comecar()

    def comecar(self, **conversa: Any) -> None:
        m.METRICAS.repor()
        self.servidor = com_conversa(**conversa)
        self.outbound = OutboundEspiao()
        self.passagens = Passagens()
        self.nota = NotaEspia()
        self.encomendas = EncomendaFixa()

    def entrega(self, envelope: dict[str, Any], *, tentativas: int = 1) -> str:
        """Uma entrega. O envelope fica no arquivo, como a relay o deixa."""
        self.servidor.arquivo[envelope["id"]] = envelope
        consumidor = monta(
            self.servidor,
            encomendas=self.encomendas,
            outbound=self.outbound,
            passagens=self.passagens,
            nota=self.nota,
            tabela=self.tabela,
            **self.flags,
        )
        pedido = {
            "event_id": envelope["id"], "tenant_id": TENANT, "envelope": envelope, "tentativas": tentativas,
        }
        return asyncio.run(consumidor.entregar(pedido)).desfecho

    def aviso(self, envelope: dict[str, Any], leitura_: Any = None, **mais: Any) -> str:
        """Um evento novo, com um id seu."""
        if leitura_ is not None:
            self.encomendas.resposta = leitura_
        return self.entrega({**envelope, "id": str(uuid.uuid4())}, **mais)

    def _da_conversa(self, tipo: str, versao: int, payload: dict[str, str], **mais: Any) -> str:
        return self.entrega(
            envelope_cru(
                id=str(uuid.uuid4()), tipo=tipo, versao=versao,
                agregado={"tipo": "conversation", "id": CONVERSA, "seq": 1},
                payload={"thread_id": f"{TENANT}:{CONTACTO}", **payload},
            ),
            **mais,
        )

    def ficou_por_dar(self, **mais: Any) -> str:
        """O `conversation.notice_held` que o aviso guardado emitiu."""
        return self._da_conversa(
            "conversation.notice_held", 1, {"conversation_id": CONVERSA, "contact_id": CONTACTO}, **mais
        )

    def passa_a(self, modo: str, **mais: Any) -> str:
        """A conversa muda de maos, e o evento da mudanca chega."""
        [conversa] = self.servidor.conversas
        conversa.modo, conversa.handoff_a_espera = modo, False
        return self._da_conversa("conversation.mode_changed", 3, {"modo": modo}, **mais)

    @property
    def textos(self) -> list[str]:
        return [c["notificacao"].texto for c in self.outbound.chamadas]

    @property
    def linhas(self) -> list[tuple[str, str]]:
        return [(l["estado"], l["motivo"]) for l in self.servidor.guardados.values()]


class TestATabelaDoTicket(ComGuardados):
    def test_nenhum_aviso_sai_fora_do_bot_e_cada_um_fica_guardado(self) -> None:
        for quem, (conversa, motivo) in FORA_DO_BOT.items():
            for nome, (envelope, resposta) in AVISOS.items():
                with self.subTest(conversa=quem, aviso=nome):
                    self.comecar(**conversa)
                    self.assertEqual(self.aviso(envelope, resposta), "guardado")
                    self.assertEqual((self.textos, self.passagens.pedidos, self.nota.textos), ([], [], []))
                    self.assertEqual(self.linhas, [("guardado", motivo)])
                    [linha] = self.servidor.guardados.values()
                    self.assertEqual(
                        (linha["order_id"], linha["contact_id"], linha["conversation_id"]),
                        (ORDEM, CONTACTO, CONVERSA),
                    )
                    self.assertEqual(len(self.servidor.emitidos), 1, "alguem tem de vir tratar dele")

    def test_so_um_colega_recebe_a_nota(self) -> None:
        for quem, (conversa, _) in FORA_DO_BOT.items():
            for nome, (envelope, resposta) in AVISOS.items():
                with self.subTest(conversa=quem, aviso=nome):
                    self.comecar(**conversa)
                    self.aviso(envelope, resposta)
                    com_colega = quem in ("com um colega", "passagem a espera")
                    self.assertEqual(self.ficou_por_dar(), "entregue_ao_hnd" if com_colega else "aplicado")
                    self.assertEqual(len(self.nota.textos), int(com_colega))
                    self.assertEqual((self.textos, self.linhas[0][0]), ([], "guardado"))
                    if com_colega:
                        self.assertTrue(self.nota.textos[0].startswith(g.NOTA_ABERTURA))
                        self.assertTrue(self.nota.textos[0].endswith(g.NOTA_FECHO))
                        self.assertIn("K7Q2M9XA", self.nota.textos[0])

    def test_numa_fusao_o_colega_da_conversa_antiga_continua_a_saber(self) -> None:
        """KAM-482: os dois contactos ja tinham conversa, e a do antigo fica onde estava."""
        self.comecar(modo="humano")
        self.aviso(*AVISOS["pronto"])
        ficou = str(uuid.uuid4())
        [antiga] = self.servidor.conversas
        self.servidor.conversas.append(replace(antiga, id=str(uuid.uuid4()), contact_id=ficou, modo="bot"))
        self.servidor.fundidos = {CONTACTO: ficou}
        self.assertEqual(self.ficou_por_dar(), "entregue_ao_hnd")
        self.assertEqual(len(self.nota.textos), 1)

    def test_numa_fusao_em_que_a_conversa_mudou_de_contacto_o_aviso_sai_na_volta(self) -> None:
        self.comecar(modo="humano")
        self.aviso(*AVISOS["pronto"])
        ficou = str(uuid.uuid4())
        self.servidor.conversas[0].contact_id = ficou
        self.servidor.fundidos = {CONTACTO: ficou}
        self.assertEqual(self.passa_a("bot"), "aplicado")
        self.assertEqual([c["notificacao"].contact_id for c in self.outbound.chamadas], [ficou])

    def test_na_volta_sai_o_mesmo_que_saia_em_bot(self) -> None:
        for nome, (envelope, resposta) in AVISOS.items():
            with self.subTest(aviso=nome):
                self.comecar()
                self.aviso(envelope, resposta)
                em_bot = [c["notificacao"] for c in self.outbound.chamadas]
                self.assertEqual(len(em_bot), 1)
                for conversa, _ in FORA_DO_BOT.values():
                    self.comecar(**conversa)
                    self.aviso(envelope, resposta)
                    self.assertEqual(self.passa_a("bot"), "aplicado")
                    self.assertEqual([c["notificacao"] for c in self.outbound.chamadas], em_bot)
                    self.assertEqual(self.linhas, [("enviado", "conversa_voltou")])


class TestANota(ComGuardados):
    def setUp(self) -> None:
        self.comecar(modo="humano")

    def test_a_nota_da_pronta_leva_o_ponto_e_o_horario(self) -> None:
        self.aviso(passo(), lida())
        self.ficou_por_dar()
        self.assertEqual(
            self.nota.textos,
            [
                f"{g.NOTA_ABERTURA}\n\n{T['pronto_para_levantar']}\nPedido: K7Q2M9XA\n"
                f"{AS_LINHAS_DO_PONTO}\n\n{g.NOTA_FECHO}"
            ],
        )

    def test_a_nota_da_referencia_nao_leva_os_numeros(self) -> None:
        self.aviso(*AVISOS["referencia"])
        self.ficou_por_dar()
        [nota] = self.nota.textos
        self.assertIn(g.NOTA_DA_REFERENCIA, nota)
        for numero in ("999 000 123", "999000123", "09999", "24 500"):
            self.assertNotIn(numero, nota)

    def test_a_nota_da_falta_leva_o_artigo_e_as_saidas(self) -> None:
        self.aviso(*AVISOS["artigo em falta"])
        self.ficou_por_dar()
        [nota] = self.nota.textos
        self.assertIn("2 x Pilhas AA 1,5V", nota)
        for saida in SAIDAS:
            self.assertIn(f"«{titulo_do_botao(f'falta:{saida}:x')}»", nota)
        self.assertNotIn(p.COLEGA, nota)

    def test_uma_falta_sem_saidas_da_so_a_nota(self) -> None:
        """Em `bot` passava a conversa a um colega, e ja la esta um."""
        self.aviso(falta(), lida(estado="em_preparacao", saidas=()))
        self.ficou_por_dar()
        [nota] = self.nota.textos
        self.assertIn(g.NOTA_SEM_SAIDAS, nota)
        self.assertNotIn(T["falta_colega"], nota)
        self.passa_a("bot")
        self.assertEqual((self.passagens.pedidos, self.textos), ([], []))
        self.assertEqual(self.linhas, [("calado", "tratado_pelo_colega")])

    def test_uma_falta_sem_saidas_que_ninguem_viu_passa_a_um_colega_na_volta(self) -> None:
        self.comecar(modo="pausada")
        self.aviso(falta(), lida(estado="em_preparacao", saidas=()))
        self.passa_a("bot")
        self.assertEqual([x["motivo"] for x in self.passagens.pedidos], ["artigo_em_falta"])
        self.assertEqual(self.linhas, [("enviado", "conversa_voltou")])

    def test_so_se_anota_uma_vez_cada_aviso(self) -> None:
        self.aviso(*AVISOS["pago"])
        self.ficou_por_dar()
        self.assertEqual(self.ficou_por_dar(), "aplicado")
        self.assertEqual(len(self.nota.textos), 1)
        self.aviso(passo(), lida())
        self.ficou_por_dar()
        self.assertEqual(len(self.nota.textos), 2)
        self.assertNotIn(handlers.TEXTOS[("vendedor", "order.paid")], self.nota.textos[1])

    def test_o_que_estava_com_o_dono_anota_se_quando_passa_a_um_colega(self) -> None:
        self.comecar(modo="dono")
        self.aviso(*AVISOS["pago"])
        self.ficou_por_dar()
        self.assertEqual(self.nota.textos, [])
        self.assertEqual(self.passa_a("humano"), "entregue_ao_hnd")
        self.assertEqual(len(self.nota.textos), 1)

    def test_o_chatwoot_em_baixo_repete_a_nota_e_nao_toca_no_aviso(self) -> None:
        self.nota.erro = HandoffIndisponivel("nota_503")
        self.assertEqual(self.aviso(*AVISOS["pago"]), "guardado")
        with self.assertRaises(EntregaPorRepetir):
            self.ficou_por_dar()
        self.assertEqual(self.linhas, [("guardado", "modo_humano")])
        self.assertEqual(len(self.servidor.consumidos), 1, "so o do pagamento")
        # Esgotada a escada nao abre a fila de mortos: a volta do lote torna a pedir a nota.
        self.assertEqual(self.ficou_por_dar(tentativas=6), "aplicado")
        self.assertEqual((self.linhas, self.servidor.dlq), ([("guardado", "modo_humano")], []))
        self.nota.erro = None
        self.assertEqual(self.ficou_por_dar(), "entregue_ao_hnd")
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 1)

    def test_sem_conversa_aberta_com_um_colega_a_nota_nao_conta(self) -> None:
        self.nota.saiu = False
        self.aviso(*AVISOS["pago"])
        self.assertEqual(self.ficou_por_dar(), "aplicado")
        self.assertEqual([l["nota"] for l in self.servidor.guardados.values()], [False])


class TestAVolta(ComGuardados):
    def setUp(self) -> None:
        self.comecar(modo="humano")

    def test_pago_a_preparar_e_pronto_dao_uma_mensagem_so_a_de_pronto(self) -> None:
        for nome in ("pago", "a ser preparado", "pronto"):
            self.aviso(*AVISOS[nome])
        self.passa_a("bot")
        [texto] = self.textos
        self.assertTrue(texto.startswith(T["pronto_para_levantar"]))
        self.assertEqual(
            sorted(self.linhas),
            [("calado", "substituido"), ("calado", "substituido"), ("enviado", "conversa_voltou")],
        )

    def test_dois_pedidos_dao_uma_mensagem_cada(self) -> None:
        outro = str(uuid.uuid4())

        class PorPedido(EncomendaFixa):
            def ler(self, **pedido: str) -> Any:
                super().ler(**pedido)
                return replace(leitura("paga"), order_id=pedido["order_id"])

        self.encomendas = PorPedido()
        self.aviso(envelope_de_paga())
        pago = envelope_de_paga()
        self.aviso({**pago, "payload": {**pago["payload"], "order_id": outro}})
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)

    def test_os_dados_para_pagar_saem_mesmo_com_o_pronto(self) -> None:
        """Em numerario fica pronto por pagar; se o cliente muda de meio, precisa das duas coisas."""
        por_pagar = lida("aguarda_pagamento")
        self.aviso(*AVISOS["referencia"])
        self.aviso(passo(), por_pagar)
        self.encomendas.resposta = replace(leitura(), preparacao=por_pagar.preparacao)
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)
        self.assertEqual({l[0] for l in self.linhas}, {"enviado"})

    def com_um_pedido_que_nao_se_le(self) -> tuple[dict[str, Any], str]:
        mau = str(uuid.uuid4())

        class SoUm(EncomendaFixa):
            def ler(self, **pedido: str) -> Any:
                super().ler(**pedido)
                if pedido["order_id"] == mau:
                    raise EncomendaPorLer("NOT_FOUND")
                return leitura("paga")

        pago = envelope_de_paga()
        self.aviso(pago)
        self.aviso({**pago, "payload": {**pago["payload"], "order_id": mau}})
        self.encomendas = SoUm()
        return pago, mau

    def test_um_pedido_que_nao_se_le_nao_prende_os_outros(self) -> None:
        self.com_um_pedido_que_nao_se_le()
        emitidos = len(self.servidor.emitidos)
        self.assertEqual(self.passa_a("bot"), "aplicado")
        self.assertEqual(len(self.textos), 1)
        self.assertEqual(sorted(self.linhas), [("enviado", "conversa_voltou"), ("guardado", "modo_humano")])
        # O outro segue a escada num evento so dele, e no fim a loja ve-o no painel.
        self.assertEqual(len(self.servidor.emitidos), emitidos + 1)
        with self.assertRaises(EntregaPorRepetir):
            self.ficou_por_dar()
        self.assertEqual(self.ficou_por_dar(tentativas=6), "aplicado")
        self.assertEqual(sorted(self.linhas), [("enviado", "conversa_voltou"), ("por_avisar", "nao_saiu")])
        self.assertEqual((len(self.textos), self.servidor.dlq), (1, []))

    def test_o_colega_sabe_do_pedido_que_nao_se_le(self) -> None:
        self.com_um_pedido_que_nao_se_le()
        self.assertEqual(self.ficou_por_dar(), "entregue_ao_hnd")
        with self.assertRaises(EntregaPorRepetir):
            self.ficou_por_dar()
        self.assertEqual(self.ficou_por_dar(tentativas=6), "entregue_ao_hnd")
        self.assertIn("Veja o pedido no painel", self.nota.textos[-1])
        self.assertTrue(all(l["nota"] for l in self.servidor.guardados.values()))

    def test_a_pergunta_da_falta_prende_o_pedido_e_sai_ela(self) -> None:
        self.aviso(*AVISOS["pago"])
        self.aviso(*AVISOS["artigo em falta"])
        self.passa_a("bot")
        [chamada] = self.outbound.chamadas
        self.assertTrue(chamada["notificacao"].texto.startswith(T["falta"]))
        self.assertEqual(len(chamada["notificacao"].opcoes), 3)

    def test_o_que_ja_nao_e_verdade_cala_se_com_o_motivo(self) -> None:
        depois = {
            "pago": leitura("entregue"),
            "a ser preparado": lida(),
            "pronto": lida("entregue"),
            "artigo em falta": lida(estado="em_preparacao"),
            "referencia": leitura("paga"),
            "expirado": leitura("paga"),
            "cancelado pela loja": leitura("reembolsada"),
            "referencia recusada": leitura("paga"),
        }
        self.assertEqual(set(depois), set(AVISOS))
        for nome, agora in depois.items():
            with self.subTest(aviso=nome):
                self.comecar(modo="humano")
                self.aviso(*AVISOS[nome])
                self.encomendas.resposta = agora
                self.passa_a("bot")
                self.assertEqual((self.textos, self.linhas), ([], [("calado", "ja_nao_e_verdade")]))

    def test_sem_o_envelope_no_arquivo_cala_se(self) -> None:
        self.aviso(*AVISOS["pago"])
        self.servidor.arquivo.clear()
        self.passa_a("bot")
        self.assertEqual((self.textos, self.linhas), ([], [("calado", "sem_arquivo")]))

    def test_um_evento_da_volta_atrasado_ve_a_conversa_de_agora(self) -> None:
        """O `bot` ja passou outra vez a um colega: nao se escreve por cima dele."""
        self.aviso(*AVISOS["pago"])
        self.passa_a("humano")
        self.assertEqual(self._da_conversa("conversation.mode_changed", 3, {"modo": "bot"}), "aplicado")
        self.assertEqual((self.textos, self.linhas), ([], [("guardado", "modo_humano")]))

    def test_o_colega_que_sai_antes_de_o_guardado_se_tratar_nao_o_perde(self) -> None:
        """O aviso guardou-se e a conversa voltou logo: trata-o o `notice_held` do proprio aviso."""
        self.aviso(*AVISOS["pago"])
        [conversa] = self.servidor.conversas
        conversa.modo = "bot"
        self.ficou_por_dar()
        self.assertEqual(len(self.textos), 1)

    def test_a_resposta_a_mensagem_do_cliente_sai_primeiro(self) -> None:
        for sinal in ("mensagem_por_responder", "resposta_por_entregar"):
            with self.subTest(sinal=sinal):
                self.comecar(modo="dono")
                self.aviso(*AVISOS["pago"])
                alvo = self.servidor if sinal == "mensagem_por_responder" else self.servidor.conversas[0]
                setattr(alvo, sinal, True)
                with self.assertRaises(EntregaPorRepetir):
                    self.passa_a("bot")
                self.assertEqual((self.textos, self.linhas[0][0]), ([], "guardado"))
                setattr(alvo, sinal, False)
                self.passa_a("bot")
                self.assertEqual(len(self.textos), 1)

    def test_um_cliente_que_nao_para_de_escrever_nao_prende_o_aviso(self) -> None:
        self.aviso(*AVISOS["pago"])
        self.servidor.mensagem_por_responder = True
        self.assertEqual(self.passa_a("bot", tentativas=5), "aplicado")
        self.assertEqual(len(self.textos), 1)
        self.assertEqual(self.servidor.dlq, [])

    def test_depois_de_parar_nada_sai_ate_continuar(self) -> None:
        self.comecar(modo="pausada")
        self.aviso(*AVISOS["pago"])
        self.ficou_por_dar()
        self.assertEqual((self.textos, self.linhas), ([], [("guardado", "modo_pausada")]))
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 1)

    def test_a_janela_fechada_deixa_o_cliente_por_avisar_sem_fila_de_mortos(self) -> None:
        self.aviso(passo(), lida())
        self.outbound.desfecho = "sem_template"
        self.assertEqual(self.passa_a("bot"), "aplicado")
        self.assertEqual((self.linhas, self.servidor.dlq), ([("por_avisar", "janela_fechada")], []))

    def test_em_bot_com_a_janela_fechada_tambem_se_ve_no_painel(self) -> None:
        self.comecar()
        self.outbound.desfecho = "sem_template"
        self.assertEqual(self.aviso(passo(), lida()), "para_dlq")
        self.assertEqual(self.linhas, [("por_avisar", "janela_fechada")])
        self.outbound.desfecho = "livre"
        # Nem o pago nem os dados para pagar dizem que esta pronto: a loja continua a ve-lo por avisar.
        for nome in ("pago", "referencia"):
            self.assertEqual(self.aviso(*AVISOS[nome]), "aplicado")
            self.assertEqual(self.linhas, [("por_avisar", "janela_fechada")])
        # Um passo mais novo, ou o fim do pedido, tira-o de la.
        self.assertEqual(self.aviso(*AVISOS["cancelado pela loja"]), "aplicado")
        self.assertEqual(self.linhas, [("calado", "substituido")])


class TestAsRepeticoes(ComGuardados):
    def test_cinco_entregas_dao_uma_nota_um_guardado_e_uma_mensagem(self) -> None:
        self.comecar(modo="humano")
        self.encomendas.resposta = lida()
        tipos = (
            ({**passo(), "id": str(uuid.uuid4())}, "guardado"),
            (
                envelope_cru(
                    id=str(uuid.uuid4()), tipo="conversation.notice_held",
                    payload={"thread_id": f"{TENANT}:{CONTACTO}", "conversation_id": CONVERSA, "contact_id": CONTACTO},
                ),
                "entregue_ao_hnd",
            ),
        )
        for envelope, primeiro in tipos:
            self.assertEqual([self.entrega(envelope) for _ in range(5)], [primeiro, *["duplicado"] * 4])
        self.servidor.conversas[0].modo = "bot"
        volta = envelope_cru(
            id=str(uuid.uuid4()), tipo="conversation.mode_changed", versao=3,
            payload={"thread_id": f"{TENANT}:{CONTACTO}", "modo": "bot"},
        )
        self.assertEqual([self.entrega(volta) for _ in range(5)], ["aplicado", *["duplicado"] * 4])
        self.assertEqual((len(self.nota.textos), len(self.servidor.guardados), len(self.textos)), (1, 1, 1))

    def test_uma_volta_que_cai_a_meio_repete_com_a_mesma_chave(self) -> None:
        """A chave e a do evento original: quem envia nao manda a mensagem duas vezes."""
        self.comecar(modo="humano")
        self.aviso(*AVISOS["pago"])
        self.servidor.conversas[0].modo = "bot"
        enviar, caiu = self.outbound.notificar, []

        def cai_depois_de_enviar(**pedido: Any) -> str:
            enviar(**pedido)
            if not caiu:
                caiu.append(True)
                raise NotificacaoIndisponivel("caiu")
            return "livre"

        self.outbound.notificar = cai_depois_de_enviar  # type: ignore[method-assign]
        with self.assertRaises(EntregaPorRepetir):
            self.passa_a("bot")
        self.assertEqual(self.linhas, [("guardado", "modo_humano")])
        self.passa_a("bot")
        [primeira, segunda] = [c["chave"] for c in self.outbound.chamadas]
        self.assertEqual(primeira, segunda)
        self.assertEqual(self.linhas, [("enviado", "conversa_voltou")])

    def test_um_aviso_calado_no_envio_volta_a_sair_com_outra_chave(self) -> None:
        """O guarda do envio calou-o e voltou a guarda-lo: a chave antiga ja tem uma resposta morta."""
        self.comecar(modo="humano")
        self.aviso(*AVISOS["pago"])
        self.passa_a("bot")
        [linha] = self.servidor.guardados.values()
        linha.update(estado="guardado", motivo="calado_no_envio", supressoes=1)
        self.passa_a("bot")
        chaves = [c["chave"] for c in self.outbound.chamadas]
        self.assertEqual(len(set(chaves)), 2)


class TestPorDerivacao(ComGuardados):
    def test_um_tipo_novo_com_notifica_cliente_guarda_se_sem_mais_codigo(self) -> None:
        """So o `notifica` da subscricao e o texto do aviso mudam: a regra nao tem lista de tipos."""
        par = ("vendedor", "payment.confirmed")
        self.tabela = tuple(
            replace(c, notifica=("cliente",)) if (c.vertical, c.tipo) == par else c
            for c in tabela_do_registo()
            if c.vertical == "vendedor"
        )
        self.comecar(modo="humano")
        with mock.patch.dict(handlers.TEXTOS, {par: "Um aviso novo."}):
            novo = envelope_do_pagamento()
            self.assertEqual(self.aviso(novo, leitura("paga")), "guardado")
            self.assertEqual(self.ficou_por_dar(), "entregue_ao_hnd")
            self.assertIn("Um aviso novo.", self.nota.textos[0])
            self.passa_a("bot")
        self.assertEqual(self.textos, ["Um aviso novo."])

    def test_o_que_so_avisa_o_dono_nao_se_guarda(self) -> None:
        self.comecar(modo="humano")
        self.assertEqual(self.aviso(envelope_do_pagamento()), "aplicado")
        self.assertEqual(self.linhas, [])


class TestNotaPeloHnd(unittest.TestCase):
    def nota(self, estado: int = 200, corpo: dict[str, Any] | None = None, credencial: Any = None) -> Any:
        self.pedidos: list[tuple[Any, ...]] = []

        def transporte(*pedido: Any) -> tuple[int, dict[str, Any]]:
            self.pedidos.append(pedido)
            return estado, corpo or {}

        return g.NotaPeloHnd(
            base="http://hnd:8080/", credencial=credencial or (lambda: "segredo"), transporte=transporte
        )(tenant_id=TENANT, conversation_id=CONVERSA, texto="Pago.")

    def test_pede_a_nota_na_rede_interna_e_diz_se_saiu(self) -> None:
        self.assertIs(self.nota(corpo={"saiu": True}), True)
        [(url, cabecalhos, corpo, _)] = self.pedidos
        self.assertEqual((url, cabecalhos), ("http://hnd:8080/internal/nota", {"x-kamba-interno": "segredo"}))
        self.assertEqual(corpo, {"tenant_id": TENANT, "conversation_id": CONVERSA, "texto": "Pago."})
        for resposta in ({"saiu": False}, {}, {"saiu": "sim"}):
            self.assertIs(self.nota(corpo=resposta), False)

    def test_uma_recusa_ou_o_cofre_em_baixo_repete_se(self) -> None:
        def sem_cofre() -> str:
            raise OSError("cofre")

        for mais in ({"estado": 503}, {"estado": 401}, {"credencial": sem_cofre}):
            with self.subTest(mais=mais), self.assertRaises(HandoffIndisponivel):
                self.nota(**mais)


if __name__ == "__main__":
    unittest.main()
