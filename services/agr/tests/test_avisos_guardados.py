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
from datetime import datetime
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
    revisao = False

    def setUp(self) -> None:
        self.comecar()

    def comecar(self, **conversa: Any) -> None:
        m.METRICAS.repor()
        self.servidor = com_conversa(**conversa)
        self.outbound = OutboundEspiao()
        self.passagens = Passagens()
        self.nota = NotaEspia()
        self.encomendas = EncomendaFixa()
        self.agora = self.servidor.agora

    def passam(self, segundos: float) -> None:
        self.agora = self.servidor.agora = self.agora + segundos

    def entrega(self, envelope: dict[str, Any], *, tentativas: int = 1, espera_desde: str | None = None) -> str:
        """Uma entrega. O envelope fica no arquivo, como a relay o deixa."""
        self.servidor.arquivo[envelope["id"]] = envelope
        consumidor = monta(
            self.servidor,
            encomendas=self.encomendas,
            outbound=self.outbound,
            passagens=self.passagens,
            nota=self.nota,
            tabela=self.tabela,
            **{"agora": self.agora, "revisao": self.revisao, **self.flags},
        )
        pedido = {
            "event_id": envelope["id"], "tenant_id": TENANT, "envelope": envelope, "tentativas": tentativas,
        }
        return asyncio.run(consumidor.entregar(pedido, espera_desde=espera_desde)).desfecho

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
                if self.aviso(envelope, resposta) == "guardado":
                    # KAM-477: em `bot`, um pedido que expirou sai ao fim de um minuto.
                    self.passam(g.ESPERA_PARA_JUNTAR_S)
                    self.ficou_por_dar()
                em_bot = [c["notificacao"] for c in self.outbound.chamadas]
                self.assertEqual(len(em_bot), 1)
                for conversa, _ in FORA_DO_BOT.values():
                    self.comecar(**conversa)
                    self.aviso(envelope, resposta)
                    self.passam(g.ESPERA_PARA_JUNTAR_S)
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

    def test_a_recusa_de_cancelar_nao_apaga_o_pronto(self) -> None:
        recusa = simples("order.exception", 4, excepcao="cancelamento_recusado", cancelamento_id=str(uuid.uuid4()))
        self.aviso(recusa, lida())
        self.aviso(*AVISOS["pronto"])
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)
        self.assertEqual({estado for estado, _ in self.linhas}, {"enviado"})
        self.assertTrue(any(t.startswith(T["pronto_para_levantar"]) for t in self.textos))

    def test_o_dinheiro_a_mais_nao_apaga_a_resposta_da_loja_nem_o_contrario(self) -> None:
        """KAM-554: a loja aceitou cancelar, e a seguir entrou um segundo pagamento."""
        aceite = simples("order.exception", 4, excepcao="cancelamento_aceite", cancelamento_id=str(uuid.uuid4()))
        a_mais = simples("order.exception", 5, excepcao="pagamento_duplicado", evento_pagamento_id=str(uuid.uuid4()))
        self.aviso(aceite, leitura("reembolso_pendente"))
        self.aviso(a_mais, leitura("reembolso_pendente"))
        self.passa_a("bot")
        self.assertEqual({estado for estado, _ in self.linhas}, {"enviado"})
        self.assertEqual([t.split("\n")[0] for t in self.textos], [
            "A loja aceitou cancelar o seu pedido.", "Recebemos mais um pagamento de um pedido que já estava pago."])

    def test_o_dinheiro_a_mais_sai_depois_do_pago_e_nao_o_cala(self) -> None:
        """KAM-554: ao contrario, o cliente lia «confirmado» como se fosse o pagamento a mais."""
        a_mais = simples("order.exception", 5, excepcao="pagamento_duplicado", evento_pagamento_id=str(uuid.uuid4()))
        for voltou_antes in (False, True):
            with self.subTest(voltou_antes=voltou_antes):
                self.setUp()
                self.aviso(*AVISOS["pago"])
                if voltou_antes:  # o aviso novo chega antes de se tratar a volta
                    self.servidor.conversas[0].modo = "bot"
                self.aviso(a_mais, leitura("paga"))
                self.passa_a("bot")
                self.assertEqual({estado for estado, _ in self.linhas}, {"enviado"})
                self.assertEqual(len(self.textos), 2)
                self.assertEqual("mais um pagamento" in self.textos[-1], not voltou_antes)

    def test_o_dinheiro_a_mais_nao_apaga_o_pronto(self) -> None:
        """KAM-554: sai a seguir a ele, e nao em vez dele."""
        a_mais = simples("order.exception", 5, excepcao="pagamento_duplicado", evento_pagamento_id=str(uuid.uuid4()))
        self.aviso(*AVISOS["pronto"])
        self.aviso(a_mais, lida())
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 2)
        self.assertTrue(self.textos[0].startswith(T["pronto_para_levantar"]), self.textos)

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
            "pago": leitura("reembolsada"),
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
                self.passam(g.ESPERA_PARA_JUNTAR_S)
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


class PorPedido(EncomendaFixa):
    """Cada pedido com o numero e o estado dele."""

    def __init__(self) -> None:
        super().__init__()
        self.por_id: dict[str, tuple[str, str]] = {}
        self.lidas: dict[str, Any] = {}

    def ler(self, **pedido: str) -> Any:
        super().ler(**pedido)
        if pedido["order_id"] in self.lidas:
            return self.lidas[pedido["order_id"]]
        numero, estado = self.por_id[pedido["order_id"]]
        return replace(leitura(estado, com_cobranca=False), order_id=pedido["order_id"], numero_publico=numero)


class TestExpiradosJuntos(ComGuardados):
    """KAM-477: um cliente nao recebe uma rajada, nem de noite."""

    #: 22:00 em Luanda. O relogio dos ensaios comeca as 08:33:20.
    ATE_AS_22H = 13 * 3_600 + 26 * 60 + 40

    def setUp(self) -> None:
        super().setUp()
        self.encomendas = PorPedido()

    def expira(self, numero: str, estado: str = "expirada") -> str:
        order_id = str(uuid.uuid4())
        self.encomendas.por_id[order_id] = (numero, estado)
        return self.aviso(simples("order.expired", expira_at="2026-10-26T07:00:00Z", order_id=order_id))

    def test_cinco_pedidos_em_sete_segundos_dao_uma_mensagem(self) -> None:
        for n in range(5):
            self.assertEqual(self.expira(f"PEDIDO{n}"), "guardado")
            self.passam(1.4)
        self.assertEqual(self.linhas, [("guardado", "a_juntar")] * 5)
        with self.assertRaises(EntregaPorRepetir) as espera:
            self.ficou_por_dar()
        self.assertEqual(espera.exception.atraso_ms, 53_000)
        self.assertEqual(self.textos, [])
        self.passam(53)
        self.assertEqual(self.ficou_por_dar(tentativas=2), "aplicado")
        self.assertEqual(
            self.textos,
            [
                "O prazo para pagar estes pedidos terminou, e os artigos deixaram de estar reservados:\n"
                "- PEDIDO0\n- PEDIDO1\n- PEDIDO2\n- PEDIDO3\n- PEDIDO4\n"
                "Se ainda quiser algum, diga-me o que procura."
            ],
        )
        self.assertEqual(self.linhas, [("enviado", "conversa_voltou")] * 5)
        # Os outros quatro `notice_held` ja nao encontram nada, e uma repeticao tambem nao.
        for _ in range(4):
            self.assertEqual(self.ficou_por_dar(), "aplicado")
        self.assertEqual(len(self.textos), 1)

    def test_um_so_leva_o_texto_de_sempre(self) -> None:
        self.expira("PEDIDO0")
        self.passam(60)
        self.ficou_por_dar()
        self.assertEqual(self.textos, [handlers.TEXTOS[("vendedor", "order.expired")]])

    def test_os_botoes_dizem_qual_se_refaz(self) -> None:
        self.revisao = True
        for n in range(3):
            self.expira(f"PEDIDO{n}")
        self.passam(60)
        self.ficou_por_dar()
        [aviso] = [c["notificacao"] for c in self.outbound.chamadas]
        self.assertTrue(aviso.texto.endswith(g.TEXTO_DE_REFAZER_UM))
        botoes, lista = aviso.accao()
        self.assertEqual(
            [(o["id"], o["titulo"]) for o in (*botoes, *lista)],
            [(f"refazer:PEDIDO{n}", f"Refazer PEDIDO{n}") for n in range(3)],
        )

    def test_mais_de_dez_cabem_numa_lista_e_diz_se_quantos_faltam(self) -> None:
        self.revisao = True
        for n in range(12):
            self.expira(f"PEDIDO{n}")
        self.passam(60)
        self.ficou_por_dar()
        [aviso] = [c["notificacao"] for c in self.outbound.chamadas]
        self.assertEqual(len(aviso.accao()[1]), 10)
        self.assertIn("- e mais 2\n", aviso.texto)
        self.assertEqual(self.linhas, [("enviado", "conversa_voltou")] * 12)

    def test_de_noite_espera_pelas_oito_e_sai_uma_vez(self) -> None:
        self.passam(self.ATE_AS_22H)
        for n in range(2):
            self.expira(f"PEDIDO{n}")
        self.assertEqual(self.linhas, [("guardado", "horas_de_silencio")] * 2)
        # Consome-se: ninguem fica dez horas a repetir a entrega.
        self.assertEqual(self.ficou_por_dar(), "aplicado")
        self.assertEqual(self.textos, [])
        for linha in self.servidor.guardados.values():
            self.assertEqual(linha["sai_apos"].timestamp(), self.agora + 10 * 3_600)
        self.passam(10 * 3_600)
        self.ficou_por_dar()
        self.assertEqual(len(self.textos), 1)

    def test_uma_conversa_que_volta_de_noite_nao_acorda_o_cliente(self) -> None:
        [conversa] = self.servidor.conversas
        conversa.modo = "humano"
        self.expira("PEDIDO0")
        self.passam(self.ATE_AS_22H)
        self.passa_a("bot")
        self.assertEqual((self.textos, self.linhas), ([], [("guardado", "horas_de_silencio")]))

    def test_de_noite_so_se_calam_os_expirados(self) -> None:
        self.passam(self.ATE_AS_22H)
        order_id = str(uuid.uuid4())
        self.encomendas.por_id[order_id] = ("PAGO", "paga")
        pago = envelope_de_paga()
        self.assertEqual(self.aviso({**pago, "payload": {**pago["payload"], "order_id": order_id}}), "aplicado")
        self.assertEqual(len(self.textos), 1)

    def test_a_janela_que_fecha_durante_a_noite_deixa_a_loja_por_avisar(self) -> None:
        self.passam(self.ATE_AS_22H)
        for n in range(2):
            self.expira(f"PEDIDO{n}")
        self.passam(10 * 3_600)
        self.outbound.desfecho = "sem_template"
        self.assertEqual(self.ficou_por_dar(), "aplicado")
        self.assertEqual((self.linhas, self.servidor.dlq), ([("por_avisar", "janela_fechada")] * 2, []))

    def test_o_que_entretanto_se_pagou_nao_entra_na_mensagem(self) -> None:
        self.expira("PEDIDO0")
        self.expira("PEDIDO1", "paga")
        self.expira("PEDIDO2")
        self.passam(60)
        self.ficou_por_dar()
        self.assertNotIn("PEDIDO1", self.textos[0])
        self.assertEqual(self.linhas[1], ("calado", "ja_nao_e_verdade"))

    def test_os_que_vao_juntos_apontam_o_que_leva_a_mensagem(self) -> None:
        """E por ele que o consumidor `outbound` os devolve todos, se o envio se calar."""
        for n in range(3):
            self.expira(f"PEDIDO{n}")
        self.passam(60)
        self.ficou_por_dar()
        [chamada] = self.outbound.chamadas
        leva = chamada["chave"].split(":")[1]
        self.assertEqual(
            [l["junto_a"] for l in self.servidor.guardados.values()], [None, leva, leva]
        )

    def test_um_pedido_que_expira_antes_da_repeticao_nao_muda_a_chave(self) -> None:
        """A resposta escreve-se noutra ligacao: se o processo cair antes do `COMMIT`, ela fica."""
        self.expira("PEDIDO0")
        self.expira("PEDIDO1")
        self.passam(60)
        antes = {k: dict(l) for k, l in self.servidor.guardados.items()}
        self.ficou_por_dar()
        self.servidor.guardados.update(antes)
        self.expira("PEDIDO2")
        self.ficou_por_dar()
        self.assertEqual(len({c["chave"] for c in self.outbound.chamadas}), 1)

    def test_o_que_sai_ja_nao_deixa_os_expirados_sem_quem_os_acorde(self) -> None:
        """O evento que envia o pago consome-se, e o expirado ainda espera pelos outros."""
        [conversa] = self.servidor.conversas
        conversa.modo = "humano"
        pago = str(uuid.uuid4())
        self.encomendas.por_id[pago] = ("PAGO", "paga")
        aviso = envelope_de_paga()
        self.aviso({**aviso, "payload": {**aviso["payload"], "order_id": pago}})
        self.expira("PEDIDO0")
        self.passam(10)
        antes = len(self.servidor.emitidos)
        self.passa_a("bot")
        self.assertEqual(len(self.textos), 1)
        self.assertEqual(len(self.servidor.emitidos), antes + 1)
        self.passam(50)
        self.ficou_por_dar()
        self.assertEqual((len(self.textos), len(self.servidor.emitidos)), (2, antes + 1))

    def test_o_que_veio_antes_do_expirado_nao_sai_por_ele(self) -> None:
        """De noite o expirado espera, e o aviso que ele substitui espera com ele."""
        [conversa] = self.servidor.conversas
        conversa.modo = "humano"
        pedido = str(uuid.uuid4())
        self.encomendas.por_id[pedido] = ("PEDIDO0", "expirada")
        for nome in ("referencia recusada", "expirado"):
            envelope = AVISOS[nome][0]
            self.aviso({**envelope, "payload": {**envelope["payload"], "order_id": pedido}})
        self.passam(self.ATE_AS_22H)
        self.passa_a("bot")
        self.assertEqual((self.textos, self.linhas), ([], [("guardado", "horas_de_silencio")] * 2))
        self.passam(10 * 3_600)
        self.ficou_por_dar()
        self.assertEqual(self.textos, [handlers.TEXTOS[("vendedor", "order.expired")]])

    def test_quem_fala_por_dois_canais_recebe_na_conversa_do_aviso(self) -> None:
        self.passam(self.ATE_AS_22H)
        self.expira("PEDIDO0")
        [conversa] = self.servidor.conversas
        self.servidor.conversas.append(replace(conversa, id=str(uuid.uuid4()), last_inbound_at=self.agora))
        self.passam(10 * 3_600)
        self.ficou_por_dar()
        self.assertEqual(len(self.textos), 1)

    def test_o_silencio_comeca_as_vinte_e_acaba_as_oito(self) -> None:
        def em(hora: str) -> datetime:
            return datetime.fromisoformat(f"2026-12-24T{hora}:00+01:00")

        for hora, sai in (
            ("07:59", "2026-12-24T08:00:00+01:00"), ("08:00", None), ("19:59", None),
            ("20:00", "2026-12-25T08:00:00+01:00"), ("00:21", "2026-12-24T08:00:00+01:00"),
        ):
            with self.subTest(hora):
                self.assertEqual(g.fora_do_silencio(em(hora)), datetime.fromisoformat(sai) if sai else em(hora))


class TestSemConversa(ComGuardados):
    """KAM-478: a um contacto sem conversa nao ha por onde falar, e quem o avisa e a loja."""

    def setUp(self) -> None:
        super().setUp()
        self.servidor.conversas.clear()

    def test_fica_por_avisar_a_primeira_e_sem_fila_de_mortos(self) -> None:
        for nome, (envelope, resposta) in AVISOS.items():
            with self.subTest(nome):
                self.comecar()
                self.servidor.conversas.clear()
                self.servidor.contactos.add((TENANT, CONTACTO))
                self.assertEqual(self.aviso(envelope, resposta), "guardado")
                self.assertEqual((self.linhas, self.textos), ([("por_avisar", "sem_conversa")], []))
                self.assertEqual((self.servidor.dlq, self.servidor.emitidos), ([], []))

    def test_um_contacto_que_nao_e_da_loja_continua_a_subir(self) -> None:
        with self.assertRaises(EntregaPorRepetir):
            self.aviso(*AVISOS["pago"])
        self.assertEqual((self.linhas, self.servidor.consumidos), ([], {}))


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
