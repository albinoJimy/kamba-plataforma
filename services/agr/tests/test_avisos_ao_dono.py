"""O aviso ao dono no consumo dos eventos, sem base (KAM-434).

O que sai, o que espera e o que se cala mede-se contra a base, em
`db/tests_agr/test_pagamento_avisos_ao_dono.py`. Aqui mede-se a ligacao: que o modo da conversa do cliente
nao cala o dono, que a metrica so conta o que saiu, e que juntar avisos nao gasta tentativas de
quem tambem fala com o cliente.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import types
import unittest
from pathlib import Path

from base_de_eventos import HndEspiao, OutboundEspiao
from kamba_agr import __main__ as arranque
from kamba_agr import metricas as m
from kamba_agr.contexto import PERSONA_CLIENTE, PERSONA_DONO
from kamba_agr.eventos import ao_dono, handlers
from kamba_agr.eventos import notificacao as notif
from kamba_agr.eventos.consumo import TENTATIVAS, EntregaPorRepetir
from kamba_core.eventos import Adiar
from test_eventos import com_conversa, corpo, envelope_cru, monta, tabela_do_registo

RAIZ = Path(__file__).resolve().parents[3]
EXEMPLO = json.loads((RAIZ / "contratos/eventos/order.created/exemplo.json").read_text(encoding="utf-8"))
NOVA = envelope_cru(tipo="order.created", payload=EXEMPLO["payload"], finalidades=EXEMPLO["finalidades"])


def contadas(desfecho: str) -> int:
    return m.METRICAS.ler().get(f"agr_evt_notificacoes_total:{desfecho}", 0)


class TestNoConsumo(unittest.TestCase):
    def setUp(self) -> None:
        m.METRICAS.repor()

    def entregar(self, hnd: HndEspiao, *, modo: str = "bot", tabela=None):
        servidor = com_conversa(modo=modo)
        consumidor = monta(servidor, hnd=hnd, outbound=OutboundEspiao(), tabela=tabela)
        return servidor, asyncio.run(consumidor.entregar(corpo(NOVA)))

    def test_o_modo_da_conversa_do_cliente_nao_cala_o_dono(self) -> None:
        for modo in ("bot", "dono", "humano", "pausada"):
            with self.subTest(modo=modo):
                hnd = HndEspiao()
                _, desfecho = self.entregar(hnd, modo=modo)
                self.assertEqual(desfecho.desfecho, "aplicado")
                self.assertEqual(len(hnd.chamadas), 1)

    def test_uma_subscricao_que_fala_com_os_dois_avisa_o_dono_com_a_conversa_num_colega(self) -> None:
        """Nenhuma o faz hoje; o ramo do colega tem de avisar o dono no dia em que uma o fizer."""
        os_dois = tuple(
            dataclasses.replace(c, notifica=("cliente", "dono"))
            for c in tabela_do_registo()
            if (c.vertical, c.tipo) == ("vendedor", "order.paid")
        )
        for modo in ("bot", "humano"):
            with self.subTest(modo=modo):
                hnd = HndEspiao()
                servidor = com_conversa(modo=modo)
                asyncio.run(monta(servidor, hnd=hnd, tabela=os_dois).entregar(corpo()))
                self.assertEqual(len(hnd.chamadas), 1)
                self.assertEqual(hnd.chamadas[0]["tentativa"], TENTATIVAS)

    def test_a_metrica_so_conta_o_que_saiu(self) -> None:
        for resposta, dono, pendente in ((("dono", 3), 3, 0), (("dono_pendente", 1), 0, 1), (("dono", 0), 0, 0)):
            with self.subTest(resposta=resposta):
                m.METRICAS.repor()
                self.entregar(HndEspiao(resposta=resposta))
                self.assertEqual((contadas("dono"), contadas("dono_pendente")), (dono, pendente))

    def test_com_a_flag_desligada_nada_se_regista_nem_se_conta(self) -> None:
        porta = notif.Notificador(cliente=OutboundEspiao())
        porta.registar_para_o_dono(consumidor="agr_vendedor", envelope=None)
        porta.ao_dono(bd=None, tenant_id="t", tentativa=1)
        self.assertEqual((contadas("dono"), contadas("dono_pendente")), (0, 0))

    def test_juntar_avisos_adia_a_entrega_e_nao_consome_o_evento(self) -> None:
        servidor = com_conversa()
        consumidor = monta(servidor, hnd=HndEspiao(resposta=Adiar(120, "a juntar")))
        with self.assertRaises(EntregaPorRepetir) as espera:
            asyncio.run(consumidor.entregar(corpo(NOVA)))
        self.assertEqual(espera.exception.atraso_ms, 120_000)
        self.assertEqual((len(servidor.consumidos), servidor.dlq), (0, []))

    def test_o_registo_que_falha_nao_consome_o_evento(self) -> None:
        class SemBase(HndEspiao):
            def guardar(self, **_):
                raise RuntimeError("base em baixo")

        hnd, servidor = SemBase(), com_conversa()
        with self.assertRaises(EntregaPorRepetir):
            asyncio.run(monta(servidor, hnd=hnd).entregar(corpo(NOVA)))
        self.assertEqual((hnd.chamadas, len(servidor.consumidos)), ([], 0))


class TestAVoltaDoDono(unittest.TestCase):
    def volta(self, persona: str, abrir) -> tuple[int, list[str]]:
        avisos: list[str] = []
        porta = ao_dono.AvisosAoDono(abrir, aviso=avisos.append)
        invocacao = types.SimpleNamespace(persona=persona, tenant_id="t")
        return asyncio.run(porta.ao_dono_escrever(invocacao)), avisos

    def test_a_mensagem_de_um_cliente_nem_abre_ligacao(self) -> None:
        def abrir():
            raise AssertionError("abriu")

        self.assertEqual(self.volta(PERSONA_CLIENTE, abrir), (0, []))

    def test_uma_falha_aqui_nao_tira_a_resposta_ao_dono(self) -> None:
        def abrir():
            raise RuntimeError("base em baixo")

        self.assertEqual(self.volta(PERSONA_DONO, abrir), (0, ["avisos_ao_dono_falharam"]))


class TestOsTextosEOsNumeros(unittest.TestCase):
    def test_o_limiar_e_o_do_com(self) -> None:
        contrato = (RAIZ / "services/com/src/produtos/contrato.ts").read_text(encoding="utf-8")
        [limiar] = re.findall(r"STOCK_BAIXO_LIMIAR = (\d+);", contrato)
        self.assertEqual(ao_dono.STOCK_BAIXO_LIMIAR, int(limiar))

    def test_o_que_nao_cabe_diz_se(self) -> None:
        blocos = ["x" * 1_000] * 6
        mensagem, escritos = ao_dono._mensagem(blocos, 0)
        self.assertEqual(escritos, 3)
        self.assertLess(len(mensagem), 4_096)
        self.assertTrue(mensagem.endswith("E mais 3. Veja tudo no painel da loja."), mensagem[-60:])

    def test_uma_subscricao_com_dono_e_sem_texto_reprova_o_arranque(self) -> None:
        tabela = [
            dataclasses.replace(c, notifica=("dono",))
            for c in tabela_do_registo()
            if (c.vertical, c.tipo) == ("vendedor", "order.cancelled")
        ]
        with self.assertRaisesRegex(handlers.SemHandlerError, "TIPOS_PARA_O_DONO"):
            handlers.exigir_handlers(tabela)

    def test_a_flag_tem_o_nome_da_configuracao(self) -> None:
        self.assertEqual(arranque.VARIAVEL_DOS_AVISOS_AO_DONO, "KAMBA_AVISOS_AO_DONO")


if __name__ == "__main__":
    unittest.main()
