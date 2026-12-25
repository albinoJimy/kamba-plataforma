"""A entrada da DLQ diz porque falhou a ultima tentativa (KAM-456)."""

from __future__ import annotations

import asyncio
import json
import unittest

import pg8000.exceptions
from base_de_eventos import Servidor
from test_eventos import com_conversa, corpo, envelope_cru, monta

from kamba_agr import metricas as m
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import notificacao as notif
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.eventos.handlers import MarcacaoPorResolver, ReferenciaRecusada
from kamba_core.eventos import TENTATIVAS, Adiar
from kamba_core.eventos.falha import codigo_da_falha

TELEFONE = "+999100000001"
REFERENCIA = "102345678"


class Levanta:
    """Uma porta que levanta o que se lhe der: serve de Outbound e de contactos."""

    def __init__(self, erro: Exception, causa: Exception | None = None) -> None:
        self.erro, self.causa = erro, causa

    def notificar(self, **_argumentos):
        raise self.erro from self.causa

    def contacto_de(self, *_args, **_argumentos):
        raise self.erro from self.causa


def na_ultima(servidor: Servidor, **portas) -> dict:
    """Entrega na sexta tentativa e devolve a entrada que ficou."""
    desfecho = asyncio.run(monta(servidor, **portas).entregar(corpo(tentativas=TENTATIVAS)))
    assert desfecho.desfecho == "para_dlq", desfecho
    [entrada] = servidor.dlq
    return entrada


class TestUltimaFalha(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()
        self.addCleanup(m.METRICAS.repor)

    def test_seis_falhas_por_falta_de_conversa(self) -> None:
        servidor = Servidor()
        consumidor = monta(servidor)
        for tentativa in range(1, TENTATIVAS):
            with self.assertRaises(EntregaPorRepetir):
                asyncio.run(consumidor.entregar(corpo(tentativas=tentativa)))
        self.assertEqual(servidor.dlq, [])
        asyncio.run(consumidor.entregar(corpo(tentativas=TENTATIVAS)))
        self.assertEqual(servidor.dlq[0]["erro"], "tentativas_esgotadas")
        self.assertEqual(servidor.dlq[0]["ultima_falha"], "sem_conversa")

    def test_a_base_em_baixo_e_a_ultima_com_ela_de_volta(self) -> None:
        """Conta a causa da **ultima** tentativa, e nao a das cinco anteriores."""
        servidor = Servidor()
        em_baixo = monta(
            servidor, contactos=Levanta(pg8000.exceptions.InterfaceError("network error"))
        )
        for tentativa in range(1, TENTATIVAS):
            with self.assertRaises(EntregaPorRepetir):
                asyncio.run(em_baixo.entregar(corpo(tentativas=tentativa)))
        self.assertEqual(na_ultima(servidor)["ultima_falha"], "sem_conversa")

    def test_cada_causa_da_o_seu_codigo(self) -> None:
        rede = pg8000.exceptions.InterfaceError("network error")
        casos = {
            "base_indisponivel": Levanta(notif.NotificacaoIndisponivel("sem ligacao"), rede),
            "servico_indisponivel": Levanta(enc.EncomendaSemResposta("com_indisponivel")),
            "servico_recusou": Levanta(enc.EncomendaPorLer("com_NOT_FOUND")),
            "sem_marcacao": Levanta(MarcacaoPorResolver("agenda_por_ligar")),
            "referencia_recusada": Levanta(ReferenciaRecusada("sem_entidade")),
            "precondicao_por_cumprir": Levanta(Adiar(5, "ainda nao")),
        }
        for codigo, porta in casos.items():
            with self.subTest(codigo=codigo):
                entrada = na_ultima(com_conversa(), outbound=porta)
                self.assertEqual(entrada["ultima_falha"], codigo)
                self.assertEqual(entrada["erro"], "tentativas_esgotadas")

    def test_o_contacto_que_nao_se_resolve(self) -> None:
        from kamba_agr.eventos.handlers import ContactoPorLigar

        entrada = na_ultima(com_conversa(), contactos=ContactoPorLigar())
        self.assertEqual(entrada["ultima_falha"], "sem_contacto")

    def test_o_envelope_que_o_arquivo_nao_tem(self) -> None:
        servidor = com_conversa()
        pedido = corpo(tentativas=TENTATIVAS)
        pedido["envelope"] = None
        asyncio.run(monta(servidor).entregar(pedido))
        self.assertEqual(servidor.dlq[0]["ultima_falha"], "envelope_em_falta")

    def test_um_erro_desconhecido_com_dados_do_cliente_so_deixa_a_classe(self) -> None:
        avisos: list[tuple[str, str]] = []
        entrada = na_ultima(
            com_conversa(),
            outbound=Levanta(ValueError(f"{TELEFONE} pagou {REFERENCIA}: quero a azul")),
            aviso_da_dlq=lambda *a: avisos.append(a),
        )
        self.assertEqual(entrada["ultima_falha"], "desconhecido")
        self.assertEqual(entrada["ultima_falha_classe"], "ValueError")
        tudo = json.dumps([entrada, avisos], ensure_ascii=False) + m.METRICAS.exposicao()
        for dado in (TELEFONE, TELEFONE[4:], REFERENCIA, "azul"):
            self.assertNotIn(dado, tudo)

    def test_a_metrica_e_o_aviso_continuam_so_com_o_motivo(self) -> None:
        avisos: list[tuple[str, str]] = []
        na_ultima(Servidor(), aviso_da_dlq=lambda *a: avisos.append(a))
        self.assertEqual(avisos, [("evt_dlq", "tentativas_esgotadas")])
        self.assertNotIn("sem_conversa", m.METRICAS.exposicao())

    def test_os_outros_motivos_ficam_sem_codigo(self) -> None:
        servidor = com_conversa()
        asyncio.run(monta(servidor).entregar(corpo(envelope_cru(versao=2), tentativas=TENTATIVAS)))
        self.assertEqual(servidor.dlq[0]["erro"], "versao_desconhecida")
        self.assertIsNone(servidor.dlq[0]["ultima_falha"])


class TestOComEmBaixoNaoSeConfundeComUmaRecusa(unittest.TestCase):
    """A classe sai do codigo do COM, na `EncomendaPeloCom`."""

    def _erro(self, falha: Exception) -> enc.EncomendaPorLer:
        class Cliente:
            def chamar(self, *_args):
                raise falha

        with self.assertRaises(enc.EncomendaPorLer) as apanhado:
            enc.EncomendaPeloCom(Cliente()).ler(tenant_id="t", order_id="o", event_id="e")
        return apanhado.exception

    def test_pelo_cliente_verdadeiro(self) -> None:
        """Um 401 e o COM a responder: ler `servico_indisponivel` mandava reprocessar em vao."""
        from kamba_agr.tls.com import ClienteDoCom, RespostaDoCom

        def cliente(estado: int, corpo: dict, credencial=lambda: "x") -> ClienteDoCom:
            return ClienteDoCom("http://com", credencial, lambda *_a: RespostaDoCom(estado, corpo))

        def sem_segredo() -> str:
            raise KeyError("com_internal_token")

        for porta, codigo in (
            (cliente(401, {"error": "unauthorized"}), "servico_recusou"),
            (cliente(500, {}), "servico_recusou"),
            (cliente(409, {"tipo": "conflito"}), "servico_recusou"),
            (cliente(503, {}), "servico_indisponivel"),
            (cliente(500, {"erro": "UPSTREAM_DOWN"}), "servico_indisponivel"),
            (cliente(200, {}, sem_segredo), "desconhecido:KeyError"),
        ):
            with self.subTest(codigo=codigo), self.assertRaises(enc.EncomendaPorLer) as erro:
                enc.EncomendaPeloCom(porta).ler(tenant_id="t", order_id="o", event_id="e")
            self.assertEqual(codigo_da_falha(erro.exception), codigo)

    def test_os_dois(self) -> None:
        from kamba_agr.tls.especificacoes import ErroDeBackend

        casos = (
            (ErroDeBackend("UPSTREAM_DOWN"), "servico_indisponivel"),
            (ErroDeBackend("UPSTREAM_TIMEOUT"), "servico_indisponivel"),
            (ConnectionError("recusada"), "servico_indisponivel"),
            (ErroDeBackend("NOT_FOUND"), "servico_recusou"),
        )
        for falha, codigo in casos:
            with self.subTest(falha=falha):
                self.assertEqual(self._erro(falha).codigo_da_falha, codigo)


if __name__ == "__main__":
    unittest.main()
