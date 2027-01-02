"""KAM-492: a espera por uma resposta por entregar acaba no tecto, e nao gasta tentativas.

Em `staging`, a 2026-12-25, uma cobranca das 14:26:40 so deu instrucoes as 14:39:22: outra mensagem, que o
WhatsApp recusou, prendeu a volta seguinte ao degrau de 600 s da escada. Aqui a fila e fingida, com o relogio de
ensaio e a regra da `eventos/ponte.ts`; a contagem do BullMQ a serio mede-se em `db/tests_eventos_consumo`.
"""

from __future__ import annotations

import asyncio
import math
import unittest
import uuid
from typing import Any

from kamba_agr import metricas as m
from kamba_agr.eventos.consultas import TECTO_DA_ESPERA_S
from kamba_agr.eventos.consumo import EntregaPorRepetir
from kamba_agr.eventos.encomenda import EncomendaPorLer
from kamba_agr.eventos.espera import VALIDADE_S, espera_de
from kamba_core.eventos.consumo import TENTATIVAS, atraso_da_tentativa_do_consumidor

from base_de_eventos import OutboundEspiao
from test_avisos_guardados import AVISOS, ComGuardados
from test_eventos import CONTACTO, CONVERSA, TENANT, com_conversa, corpo, envelope_cru
from test_referencia_ao_cliente import EncomendaFixa, envelope_manual, leitura_manual, monta

#: A volta curta que o criterio 1 admite por cima do tecto, com o arredondamento do `Retry-After`.
VOLTA_CURTA_S = 5


class Fila:
    """A fila e a ponte: volta quando lhe dizem, e so conta a tentativa se nao for uma espera."""

    def __init__(self, relogio: Any, *, ponte_antiga: bool = False) -> None:
        self.relogio, self.ponte_antiga = relogio, ponte_antiga
        self.tentativas, self.espera_desde = 1, None if ponte_antiga else "0"
        self.atrasos: list[int] = []

    def correr(self, entregar: Any, *, antes: Any = lambda: None) -> float:
        """Entrega ate deixar de voltar, e diz quantos segundos passaram."""
        inicio = self.relogio.agora
        for _ in range(60):
            antes()
            try:
                self.desfecho = entregar(self.tentativas, self.espera_desde)
                return self.relogio.agora - inicio
            except EntregaPorRepetir as volta:
                segundos = max(1, math.ceil(volta.atraso_ms / 1_000))
                self.atrasos.append(segundos)
                desde = volta.espera_desde
                if desde is None or self.ponte_antiga:
                    self.tentativas += 1
                if desde is not None and not self.ponte_antiga:
                    self.espera_desde = desde
                self.relogio.agora += segundos
        raise AssertionError(f"a fila nao parou: {self.atrasos}")


class Relogio:
    agora = 1_793_000_000.0


class TestAsInstrucoesDePagamento(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()
        self.relogio = Relogio()
        self.saida = OutboundEspiao()
        self.servidor = com_conversa()
        self.encomendas = EncomendaFixa(leitura_manual())
        #: `(criada, entregue)` de cada resposta da conversa, em segundos desde a cobranca. `None` nunca sai.
        self.respostas: list[tuple[float, float | None]] = []
        self.inicio = self.relogio.agora

    def _ver_as_respostas(self) -> None:
        """O `EXISTS` do `SQL_CONVERSA_DO_CONTACTO`, sobre as respostas do ensaio."""
        t = self.relogio.agora - self.inicio
        self.servidor.conversas[0].resposta_por_entregar = any(
            t - TECTO_DA_ESPERA_S < criada <= t and (entregue is None or entregue > t)
            for criada, entregue in self.respostas
        )

    def _entregar(self, tentativas: int, desde: str | None) -> str:
        consumidor = monta(
            self.servidor, encomendas=self.encomendas, outbound=self.saida,
            pagamento_depois_do_registo=True, agora=self.relogio.agora,
        )
        pedido = corpo(envelope_manual(), tentativas=tentativas)
        return asyncio.run(consumidor.entregar(pedido, espera_desde=desde)).desfecho

    def correr(self, **fila: Any) -> float:
        self.fila = Fila(self.relogio, **fila)
        return self.fila.correr(self._entregar, antes=self._ver_as_respostas)

    def test_a_sequencia_de_staging_nao_chega_aos_dez_minutos(self) -> None:
        self.respostas = [(-1, None), (76, None)]
        self.assertLessEqual(self.correr(), TECTO_DA_ESPERA_S + VOLTA_CURTA_S)
        self.assertEqual((self.fila.desfecho, len(self.saida.chamadas)), ("aplicado", 1))

    def test_uma_resposta_nova_por_volta_nao_prolonga_a_espera(self) -> None:
        self.respostas = [(segundo, None) for segundo in range(-5, 1_200, 5)]
        self.assertLessEqual(self.correr(), TECTO_DA_ESPERA_S + VOLTA_CURTA_S)
        self.assertEqual((self.fila.tentativas, self.servidor.dlq), (1, []))

    def test_as_instrucoes_saem_depois_do_registo_mesmo_escrito_depois_da_cobranca(self) -> None:
        """A ordem do KAM-361: a resposta do turno pode nascer depois do evento."""
        for criada, entregue in ((-1, 3), (0, 20), (0, 90), (0, 119)):
            with self.subTest(criada=criada, entregue=entregue):
                self.setUp()
                self.respostas = [(criada, entregue)]
                self.assertGreaterEqual(self.correr(), entregue)
                self.assertEqual(len(self.saida.chamadas), 1)

    def test_o_reenvio_da_resposta_ve_se_logo_a_seguir_e_nao_no_tecto(self) -> None:
        """KAM-680: a resposta que so saiu, ou se perdeu de vez, no reenvio dos 60 s."""
        # Aos 3 s o que a Meta recusou pelo conteudo; aos 7 a mesma recusa, mas lenta ou com imagem; aos 60 o resto.
        for resolvida, instrucoes in ((4, 6), (7, 12), (62, 66)):
            with self.subTest(resolvida=resolvida):
                self.setUp()
                self.respostas = [(0, resolvida)]
                self.assertEqual(self.correr(), instrucoes)
                self.assertEqual(len(self.saida.chamadas), 1)

    def test_a_espera_nao_gasta_tentativas_e_uma_falha_a_seguir_comeca_a_escada(self) -> None:
        self.respostas = [(-1, None), (76, None)]
        falhas = [True, True]

        def entregar(tentativas: int, desde: str | None) -> str:
            passou = self.relogio.agora - self.inicio
            self.encomendas.erro = EncomendaPorLer("em baixo") if passou >= TECTO_DA_ESPERA_S and falhas and falhas.pop() else None
            return self._entregar(tentativas, desde)

        self.fila = Fila(self.relogio)
        self.fila.correr(entregar, antes=self._ver_as_respostas)
        self.assertEqual(self.fila.atrasos, [1, 5, 6, 24, 30, 54, 1, 5], "a falha comeca no primeiro degrau")
        self.assertEqual(self.fila.tentativas, 3)

    def test_uma_falha_verdadeira_segue_a_escada_e_acaba_na_fila_de_mortos(self) -> None:
        self.encomendas.erro = EncomendaPorLer("em baixo")
        self.correr()
        self.assertEqual(self.fila.atrasos, [atraso_da_tentativa_do_consumidor(n) // 1_000 for n in range(1, TENTATIVAS)])
        self.assertEqual((self.fila.desfecho, len(self.servidor.dlq)), ("para_dlq", 1))

    def test_com_a_ponte_antiga_o_tecto_tambem_vale(self) -> None:
        """Numa instalacao o AGR pode trocar antes da ponte, que conta a espera como tentativa."""
        self.respostas = [(-1, None), (76, None)]
        self.assertLessEqual(self.correr(ponte_antiga=True), TECTO_DA_ESPERA_S + VOLTA_CURTA_S)
        self.assertEqual((self.fila.desfecho, len(self.saida.chamadas), self.servidor.dlq), ("aplicado", 1, []))

    def test_uma_hora_absurda_no_cabecalho_nao_prende_nem_salta_a_espera(self) -> None:
        agora = int(self.relogio.agora)
        absurdas = ("", "ontem", "-1", "1e9", "9" * 40, "0", f"{agora + 600}000", f"{agora - VALIDADE_S - 60}000", "\u0661")
        for desde in absurdas:
            with self.subTest(desde=desde):
                self.setUp()
                self.respostas = [(segundo, None) for segundo in range(-5, 1_200, 5)]
                self._ver_as_respostas()
                with self.assertRaises(EntregaPorRepetir):
                    self._entregar(1, desde)
                self.fila = Fila(self.relogio)
                self.fila.espera_desde = desde
                passou = self.fila.correr(self._entregar, antes=self._ver_as_respostas)
                self.assertLessEqual(passou, TECTO_DA_ESPERA_S + VOLTA_CURTA_S)

    def test_duas_replicas_com_os_relogios_desacertados_nao_esperam_mais(self) -> None:
        self.respostas = [(segundo, None) for segundo in range(-5, 1_200, 5)]
        voltas = iter(range(60))

        def entregar(tentativas: int, desde: str | None) -> str:
            acerto = 3 if next(voltas) % 2 else 0
            self.relogio.agora -= acerto
            try:
                return self._entregar(tentativas, desde)
            finally:
                self.relogio.agora += acerto

        self.fila = Fila(self.relogio)
        passou = self.fila.correr(entregar, antes=self._ver_as_respostas)
        self.assertLessEqual(passou, TECTO_DA_ESPERA_S + 2 * VOLTA_CURTA_S)


class TestAsVoltas(unittest.TestCase):
    def test_as_voltas_sao_as_da_escada_ate_ao_tecto(self) -> None:
        agora, desde, atrasos = 1_000_000.0, None, []
        # Com um limite: se a conta recomecar a cada volta, falha em vez de nao acabar.
        while len(atrasos) < 10 and (espera := espera_de(desde, tentativas=1, agora=agora)):
            atrasos.append(espera.atraso_ms)
            agora, desde = agora + espera.atraso_ms / 1_000, espera.desde
        self.assertEqual(atrasos, [1_000, 5_000, 6_000, 24_000, 30_000, 54_000])

    def test_so_com_a_ponte_antiga_e_que_a_tentativa_diz_quanto_se_esperou(self) -> None:
        """Quatro recusas de 5 s (o tecto da loja cheio) gastam tentativas, e nao os 156 s da escada."""
        self.assertEqual(espera_de("0", tentativas=5, agora=1_000_000.0).atraso_ms, 1_000)
        self.assertIsNotNone(espera_de(None, tentativas=4, agora=1_000_000.0))
        self.assertIsNone(espera_de(None, tentativas=5, agora=1_000_000.0))


class TestOsAvisosGuardados(ComGuardados):
    def test_o_aviso_sai_no_tecto_e_nao_gasta_tentativas(self) -> None:
        for sinal in ("mensagem_por_responder", "resposta_por_entregar"):
            for ponte_antiga in (False, True):
                with self.subTest(sinal=sinal, ponte_antiga=ponte_antiga):
                    self.comecar(modo="dono")
                    self.aviso(*AVISOS["pago"])
                    [conversa] = self.servidor.conversas
                    conversa.modo = "bot"
                    setattr(self.servidor if sinal == "mensagem_por_responder" else conversa, sinal, True)
                    fila = Fila(self, ponte_antiga=ponte_antiga)
                    volta = str(uuid.uuid4())
                    passou = fila.correr(lambda n, desde: self._volta(volta, n, desde))
                    self.assertLessEqual(passou, TECTO_DA_ESPERA_S + VOLTA_CURTA_S)
                    self.assertEqual((len(self.textos), self.servidor.dlq), (1, []))
                    if not ponte_antiga:
                        self.assertEqual(fila.tentativas, 1)

    def _volta(self, event_id: str, tentativas: int, desde: str | None) -> str:
        envelope = envelope_cru(
            id=event_id, tipo="conversation.mode_changed", versao=3,
            agregado={"tipo": "conversation", "id": CONVERSA, "seq": 1},
            payload={"thread_id": f"{TENANT}:{CONTACTO}", "modo": "bot"},
        )
        return self.entrega(envelope, tentativas=tentativas, espera_desde=desde)


if __name__ == "__main__":
    unittest.main()
