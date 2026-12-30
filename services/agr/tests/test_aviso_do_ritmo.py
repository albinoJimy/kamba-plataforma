"""O aviso a quem passa das 20 mensagens num minuto (KAM-603), sem base.

A chave, a tranca e a leitura da outra replica correm contra o PostgreSQL no
`db/tests_agr/test_aviso_do_ritmo.py`. Aqui: quem recebe, quantas vezes, e que
um aviso falhado nao mexe no descarte.
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

from apoio import CREDENCIAL, Relogio, TrancaFalsa, como_json, invocacao_crua, pedir
from kamba_agr import aviso_do_ritmo as aviso
from kamba_agr.admissao import JANELA_DO_RITMO_S, Admissao, Tectos
from kamba_agr.api_interna import CABECALHO, rotas
from kamba_agr.app import create_app
from kamba_agr.contexto import ler_invocacao
from kamba_agr.turno import DesfechoDoTurno, Palavra


class TestNaRota(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.relogio = Relogio()
        self.avisados: list = []
        self.executados: list = []
        self.quem = invocacao_crua()

        async def executar(invocacao):
            self.executados.append(invocacao.wamid)
            return DesfechoDoTurno(desfecho="executado", turn_id=invocacao.wamid)

        self.falha = False

        async def avisar(invocacao):
            self.avisados.append(invocacao.wamid)
            return not self.falha

        self.app = create_app(
            rotas_internas=rotas(
                credencial=lambda: CREDENCIAL,
                executar=executar,
                admissao=Admissao(relogio=self.relogio),
                trancas=TrancaFalsa(),
                avisar_o_cliente=avisar,
            )
        )

    async def escrever(self, quantas: int = 1, **par) -> list[str]:
        desfechos = []
        for _ in range(quantas):
            de_quem = {c: self.quem[c] for c in ("tenant_id", "contact_id", "conversation_id")}
            corpo = invocacao_crua(**{**de_quem, **par})
            estado, _, resposta = await pedir(
                self.app, "/internal/turn", "POST", como_json(corpo), {CABECALHO: CREDENCIAL}
            )
            self.assertEqual(estado, 200)
            desfechos.append(json.loads(resposta)["outcome"])
        return desfechos

    async def test_o_limite_continua_nas_vinte_e_o_aviso_sai_uma_vez(self) -> None:
        self.assertEqual(await self.escrever(20), ["executado"] * 20)
        self.assertEqual(self.avisados, [])
        self.assertEqual(await self.escrever(30), ["descartado"] * 30)
        self.assertEqual(len(self.avisados), 1)
        self.assertEqual(len(self.executados), 20)

    async def test_o_que_o_aviso_diz_e_verdade_passado_um_minuto(self) -> None:
        await self.escrever(25)
        self.relogio.avancar(JANELA_DO_RITMO_S)
        self.assertEqual(await self.escrever(), ["executado"])

    async def test_quem_esperou_e_volta_a_passar_le_outro(self) -> None:
        await self.escrever(22)
        self.relogio.avancar(JANELA_DO_RITMO_S)
        await self.escrever(22)
        self.assertEqual(len(self.avisados), 2)

    async def test_uma_reaccao_perdida_nao_avisa_nem_gasta_o_aviso(self) -> None:
        await self.escrever(20)
        await self.escrever(type="reaction")
        self.assertEqual(self.avisados, [])
        await self.escrever()
        self.assertEqual(len(self.avisados), 1)

    async def test_se_falhou_a_mensagem_seguinte_tenta_outra_vez(self) -> None:
        self.falha = True
        self.assertEqual(await self.escrever(22), ["executado"] * 20 + ["descartado"] * 2)
        self.falha = False
        await self.escrever(5)
        self.assertEqual(len(self.avisados), 3)

    async def test_em_dois_canais_da_loja_le_o_em_cada_um(self) -> None:
        await self.escrever(22)
        await self.escrever(3, conversation_id=invocacao_crua()["conversation_id"])
        self.assertEqual(len(self.avisados), 2)

    async def test_o_dono_nao_recebe(self) -> None:
        await self.escrever(25, persona="dono")
        self.assertEqual(self.avisados, [])


class TestQuemOGrava(unittest.IsolatedAsyncioTestCase):
    async def _correr(self, **par) -> list[str]:
        registo: list[str] = []
        with mock.patch.object(aviso, "avisar_sincrono", **par):
            await aviso.avisador(lambda: None, aviso=registo.append)(ler_invocacao(invocacao_crua()))
        return registo

    async def test_uma_falha_regista_se_e_nao_sobe(self) -> None:
        self.assertEqual(await self._correr(side_effect=OSError("sem base")), ["ritmo_aviso_falhou"])

    async def test_o_registo_diz_se_saiu(self) -> None:
        self.assertEqual(await self._correr(return_value=True), ["ritmo_cliente_avisado"])
        self.assertEqual(await self._correr(return_value=False), ["ritmo_sem_aviso"])


class TestQuandoNaoSai(unittest.TestCase):
    def _sai(self, palavra: Palavra | None, bloqueado: bool = False) -> bool:
        cursor = mock.MagicMock()
        cursor.fetchone.return_value = None
        with (
            mock.patch.object(aviso, "ler_palavra_sincrono", return_value=palavra),
            mock.patch.object(aviso, "contacto_bloqueado_sincrono", return_value=bloqueado),
            mock.patch.object(aviso.tenant_guard, "tx") as tx,
            mock.patch.object(aviso, "gravar_resposta", return_value="r") as gravar,
        ):
            tx.return_value.__enter__.return_value = cursor
            ligacao = mock.MagicMock()
            saiu = aviso.avisar_sincrono(lambda: ligacao, ler_invocacao(invocacao_crua()))
            ligacao.close.assert_called_once_with()
            self.assertEqual(gravar.called, saiu)
        return saiu

    def test_so_quando_o_assistente_tem_a_palavra(self) -> None:
        self.assertTrue(self._sai(Palavra("bot", False)))
        for modo in ("dono", "humano", "pausada"):
            self.assertFalse(self._sai(Palavra(modo, False)), modo)
        self.assertFalse(self._sai(Palavra("bot", True)), "uma pessoa da loja a caminho")
        self.assertFalse(self._sai(None), "sem conversa")
        self.assertFalse(self._sai(Palavra("bot", False), bloqueado=True))


class TestOTexto(unittest.TestCase):
    def test_o_minuto_do_texto_e_o_do_limite(self) -> None:
        self.assertIn("Espere um minuto", aviso.MSG_MUITAS_MENSAGENS)
        self.assertEqual(JANELA_DO_RITMO_S, 60.0)
        self.assertEqual(Tectos().ritmo_por_contacto, 20)


if __name__ == "__main__":
    unittest.main()
