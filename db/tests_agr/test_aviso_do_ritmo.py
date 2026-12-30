"""O aviso do ritmo contra o PostgreSQL (KAM-603), com o papel da aplicacao.

O que so a base diz: que as duas replicas do AGR, a gravar ao mesmo tempo, dao um
aviso so; e que uma conversa numa pessoa nao o recebe.
"""

from __future__ import annotations

import concurrent.futures

import ligacao
import tests_agr.test_agent_replies as resposta_do_agr
from kamba_agr.aviso_do_ritmo import MSG_MUITAS_MENSAGENS, avisar_sincrono
from kamba_agr.contexto import InvocacaoDoAgente


class TestAvisoDoRitmo(resposta_do_agr.ComSaida):
    def _invocacao(self, wamid: str) -> InvocacaoDoAgente:
        c = self.conversa
        return InvocacaoDoAgente(
            tenant_id=self.tenant, contact_id=str(c.contact_id), conversation_id=str(c.conversation_id),
            channel_id="canal", wamid=wamid, type="text", modo="bot",
            thread_id=f"{self.tenant}:{c.contact_id}", vertical="vendas",
        )  # fmt: skip

    def _avisar(self, wamid: str) -> bool:
        return avisar_sincrono(lambda: ligacao.ligar("app"), self._invocacao(wamid))

    def _avisos(self) -> list[str]:
        self.semente.execute(
            "SELECT chave, texto, botoes FROM platform.agent_replies WHERE tenant_id = %s", (self.tenant,)
        )
        linhas = self.semente.fetchall()
        for _, texto, botoes in linhas:
            self.assertEqual((texto, botoes), (MSG_MUITAS_MENSAGENS, []))
        return [linha[0] for linha in linhas]

    def test_grava_uma_resposta_e_emite_um_evento(self) -> None:
        self.assertTrue(self._avisar("wamid.A"))
        self.assertEqual(self._avisos(), ["wamid.A:ritmo"])
        self.assertEqual(len(self._eventos()), 1)

    def test_as_duas_replicas_ao_mesmo_tempo_dao_um_aviso(self) -> None:
        with concurrent.futures.ThreadPoolExecutor(8) as executor:
            saiu = list(executor.map(self._avisar, [f"wamid.{n}" for n in range(8)]))
        self.assertEqual(sum(saiu), 1)
        self.assertEqual(len(self._avisos()), 1)

    def test_passado_o_minuto_ha_outro(self) -> None:
        self.assertTrue(self._avisar("wamid.A"))
        self.semente.execute(
            "UPDATE platform.agent_replies SET criado_at = criado_at - interval '61 seconds' WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.assertTrue(self._avisar("wamid.B"))

    def test_uma_resposta_do_assistente_nao_conta_como_aviso(self) -> None:
        self.emitir()
        self.assertTrue(self._avisar("wamid.A"))

    def test_numa_conversa_com_uma_pessoa_nao_sai(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET mode = 'humano' WHERE id = %s", (self.conversa.conversation_id,)
        )
        self.assertFalse(self._avisar("wamid.A"))
        self.assertEqual(self._avisos(), [])
