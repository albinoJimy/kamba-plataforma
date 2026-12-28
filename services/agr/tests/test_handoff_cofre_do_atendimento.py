"""De onde o AGR le o segredo do bot de cada loja (KAM-448).

**Canario:** `test_com_token_le_do_projecto_e_nunca_do_ambiente`.
"""

from __future__ import annotations

import json
import math
import re
import unittest
from pathlib import Path

from kamba_agr.handoff import cofre_do_atendimento as alvo
from kamba_agr.handoff import espelho_do_projecto as espelhos
from kamba_agr.handoff.autenticacao import verificador
from kamba_core.secrets import (
    CofreInacessivelError,
    DopplerSecretProvider,
    EnvSecretProvider,
    RespostaHttp,
    SecretAusenteError,
    Secrets,
)

RAIZ = Path(__file__).resolve().parents[3]
LOJA = "11111111-1111-4111-8111-111111111111"
OUTRA = "22222222-2222-4222-8222-222222222222"
DA_LEITURA = "KAMBA_SECRET_DOPPLER_ATENDIMENTO_LEITURA"


def nome(tenant: str) -> str:
    return "KAMBA_SECRET_CHATWOOT_BOT_SECRET__" + tenant.replace("-", "_").upper()


class _Doppler:
    def __init__(self, conteudo: dict[str, str]) -> None:
        self.conteudo = conteudo
        self.urls: list[str] = []
        self.estado = 200

    def __call__(self, url, cabecalhos):
        self.urls.append(url)
        return RespostaHttp(self.estado, json.dumps(self.conteudo))


def montar(env: dict[str, str], doppler: _Doppler, processo: dict[str, str] | None = None):
    segredos = Secrets(servico="agr", provider=EnvSecretProvider("prod", env), obrigatorios=())
    return alvo.leitor_do_atendimento(
        "prod", segredos, servico="agr", ambiente_do_processo=processo or {}, transporte=doppler
    )


class TestDeOndeSeLe(unittest.TestCase):
    def test_sem_token_le_do_ambiente(self) -> None:
        doppler = _Doppler({})
        ler, motivo = montar({nome(LOJA).replace(nome(LOJA)[-36:], LOJA.replace("-", "_")): "do-ambiente"}, doppler)
        self.assertEqual(motivo, "atendimento_do_ambiente")
        self.assertEqual(ler(f"chatwoot_bot_secret/{LOJA}"), "do-ambiente")
        self.assertEqual(doppler.urls, [])

    def test_com_token_le_do_projecto_e_nunca_do_ambiente(self) -> None:
        doppler = _Doppler({nome(LOJA): "do-projecto"})
        env = {DA_LEITURA: "chave-de-ensaio", nome(OUTRA): "do-ambiente"}
        ler, motivo = montar(env, doppler, {"KAMBA_ATENDIMENTO_PROJECTO": "projecto-de-ensaio"})
        self.assertEqual(motivo, "atendimento_do_projecto_proprio")
        self.assertEqual(ler(f"chatwoot_bot_secret/{LOJA}"), "do-projecto")
        with self.assertRaises(SecretAusenteError):
            ler(f"chatwoot_bot_secret/{OUTRA}")
        self.assertIn("project=projecto-de-ensaio", doppler.urls[0])
        self.assertIn("config=prd&", doppler.urls[0])

    def test_ler_nunca_vai_a_rede_e_passado_o_prazo_recusa(self) -> None:
        doppler = _Doppler({nome(LOJA): "valor"})
        relogio = [0.0]
        mudancas: list[str | None] = []

        def abrir() -> DopplerSecretProvider:
            return DopplerSecretProvider("prod", "p", "prd", "t", doppler, ttl_descarga_s=math.inf, agora=lambda: relogio[0])

        espelho = espelhos.EspelhoDoProjecto(abrir, lambda: relogio[0], mudancas.append)
        self.assertTrue(espelho.renovar())
        relogio[0] = espelhos.VALIDADE_S
        self.assertEqual(espelho.get(f"chatwoot_bot_secret/{LOJA}"), "valor")
        for _ in range(3):
            with self.assertRaises(SecretAusenteError):
                espelho.get(f"chatwoot_bot_secret/{OUTRA}")
        self.assertEqual(len(doppler.urls), 1, "so a renovacao vai a rede")
        doppler.estado = 503
        self.assertFalse(espelho.renovar())
        self.assertFalse(espelho.renovar())
        relogio[0] += 1
        with self.assertRaises(CofreInacessivelError):
            espelho.get(f"chatwoot_bot_secret/{LOJA}")
        doppler.estado = 200
        self.assertTrue(espelho.renovar())
        self.assertEqual(espelho.get(f"chatwoot_bot_secret/{LOJA}"), "valor")
        self.assertEqual(mudancas, ["CofreInacessivelError", None])

    def test_o_projecto_em_baixo_nao_impede_o_arranque(self) -> None:
        doppler = _Doppler({})
        doppler.estado = 503
        ler, _ = montar({DA_LEITURA: "t"}, doppler)
        with self.assertRaises(CofreInacessivelError):
            ler(f"chatwoot_bot_secret/{LOJA}")

    def test_os_prazos_sao_os_do_typescript(self) -> None:
        ts = (RAIZ / "packages/core-ts/src/secrets/espelho.ts").read_text(encoding="utf-8")
        self.assertIn(f"INTERVALO_DA_RENOVACAO_MS = {int(espelhos.INTERVALO_DA_RENOVACAO_S)}_000;", ts)
        self.assertIn(f"INTERVALO_DEPOIS_DE_FALHAR_MS = {int(espelhos.INTERVALO_DEPOIS_DE_FALHAR_S)}_000;", ts)
        self.assertIn(f"VALIDADE_MS = {int(espelhos.VALIDADE_S / 60)} * 60_000;", ts)

    def test_o_segredo_de_uma_loja_nao_abre_a_conversa_de_outra(self) -> None:
        ler, _ = montar({DA_LEITURA: "t"}, _Doppler({nome(LOJA): "segredo-da-loja"}))
        verificar = verificador(lambda tenant: ler(f"chatwoot_bot_secret/{tenant}"))
        sufixo = "wa:244:contacto"
        self.assertIsNone(verificar("segredo-da-loja", f"{LOJA}:{sufixo}"))
        self.assertEqual(verificar("segredo-da-loja", f"{OUTRA}:{sufixo}"), "secret_errado")

    def test_os_nomes_sao_os_do_typescript(self) -> None:
        ts = (RAIZ / "packages/core-ts/src/secrets/atendimento.ts").read_text(encoding="utf-8")
        for constante, valor in (
            ("PROJECTO_DO_ATENDIMENTO_POR_OMISSAO", alvo.PROJECTO_DO_ATENDIMENTO_POR_OMISSAO),
            ("VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO", alvo.VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO),
            ("REF_DA_LEITURA_DO_ATENDIMENTO", alvo.REF_DA_LEITURA_DO_ATENDIMENTO),
        ):
            with self.subTest(constante=constante):
                self.assertRegex(ts, rf'export const {constante} = "{re.escape(valor)}";')

    def test_o_arranque_verifica_o_bot_por_este_leitor(self) -> None:
        arranque = (RAIZ / "services/agr/src/kamba_agr/__main__.py").read_text(encoding="utf-8")
        self.assertIn('lambda tenant_id: ler_do_atendimento(f"{REF_SEGREDO_DO_BOT}/{tenant_id}")', arranque)
        self.assertNotIn('segredos.get(f"{REF_SEGREDO_DO_BOT}', arranque)


if __name__ == "__main__":
    unittest.main()
