"""O `POST /internal/channels` no processo do GWY, e nao so nos testes (KAM-443).

O defeito era de ligacao: a rota existia, os testes montavam-na a mao, e o `server.ts` arrancava sem ela. Aqui corre o
`server.ts`, com as variaveis que o compose lhe da, e pede-se a rota por HTTP, pela porta interna e pela publica.

A troca do `code` com a Meta nao se faz neste processo (sem `app_id`, a rota responde 503 antes de o `code` sair). O
caminho inteiro, com a Graph falsa e a base a serio, corre no `services/gwy/tests_bd/canais_internos.bd.test.ts`, que
este ficheiro lanca.
"""

from __future__ import annotations

import json
import secrets
import uuid

from tests_entrada import node
from tests_integracao.base import ComServico, esperar_por, pedir, porta_livre, url_da_base

CREDENCIAL = f"gate5-{secrets.token_hex(12)}"
CAMINHO = "/internal/channels"
V4 = {"sessionInfoVersion": "3", "extras": {"featureType": "whatsapp_business_app_onboarding"}}


class TestOsCanaisNoProcessoDoGwy(ComServico):
    SERVICO = "gwy"

    @classmethod
    def _gwy(cls, rotulo: str, extra: dict[str, str]) -> tuple[node.Processo, int, int]:
        publica, interna = porta_livre(), porta_livre()
        processo = node.lancar(
            "services/gwy",
            "src/server.ts",
            {
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "KAMBA_AMBIENTE": "dev",
                "KAMBA_SECRET_META_APP_SECRET": f"gate5-{secrets.token_hex(12)}",
                "KAMBA_SECRET_META_VERIFY_TOKEN": f"gate5-{secrets.token_hex(8)}",
                "PORT": str(publica),
                "GWY_METRICS_PORT": str(interna),
                "HOST": "127.0.0.1",
                **extra,
            },
            rotulo,
            porta=publica,
            porta_das_metricas=interna,
        )
        cls.processos.append(processo)
        cls.esperar_que_responda(processo, publica)
        return processo, publica, interna

    @classmethod
    def arrancar(cls) -> None:
        cls.tenants = [str(uuid.uuid4()), str(uuid.uuid4())]
        cursor = cls.admin.cursor()
        for tenant in cls.tenants:
            cursor.execute(
                "INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', %s)",
                (tenant, f"Loja de ensaio KAM-443 {tenant[:8]}"),
            )
        cls.com, cls.publica, cls.interna = cls._gwy(
            "gwy-canais",
            {
                "KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"),
                "KAMBA_SECRET_GWY_CANAIS_TOKEN": CREDENCIAL,
            },
        )

    def _pedir(self, porta: int, session_info: dict, credencial: str | None = CREDENCIAL) -> tuple[int, bytes]:
        cabecalhos = {"content-type": "application/json"}
        if credencial is not None:
            cabecalhos["x-kamba-interno"] = credencial
        corpo = {
            "tenant_id": self.tenants[0],
            "code": f"gate5-{secrets.token_hex(12)}",
            "waba_id": "109000000000443",
            "phone_number_id": "123000000000443",
            "session_info": session_info,
        }
        return pedir("POST", porta, CAMINHO, corpo=json.dumps(corpo).encode("utf-8"), cabecalhos=cabecalhos)

    def _tentativas(self) -> int:
        cursor = self.cursor()
        cursor.execute(
            "SELECT count(*) FROM platform.channel_onboarding WHERE tenant_id = %s AND waba_id = '109000000000443'",
            (self.tenants[0],),
        )
        return int(cursor.fetchone()[0])

    def test_a_rota_responde_no_processo_e_chega_a_base(self) -> None:
        """Um ES que nao e v4 da 400, e a recusa vem depois de a contagem da janela ter corrido na base."""
        codigo, corpo = self._pedir(self.interna, {"sessionInfoVersion": "2"})
        self.assertEqual(codigo, 400, f"{corpo!r}{self.com.diagnostico()}")
        self.assertRegistou(self.com, "canais_internos_sem_meta")

    def test_sem_a_configuracao_da_meta_da_503_e_nao_deixa_nada_escrito(self) -> None:
        codigo, corpo = self._pedir(self.interna, V4)
        self.assertEqual(codigo, 503, f"{corpo!r}{self.com.diagnostico()}")
        self.assertEqual(self._tentativas(), 0)

    def test_sem_a_credencial_da_401(self) -> None:
        for credencial in (None, "outra"):
            codigo, _ = self._pedir(self.interna, V4, credencial)
            self.assertEqual(codigo, 401)

    def test_na_porta_publica_nao_ha_rota_nem_com_a_credencial(self) -> None:
        codigo, _ = self._pedir(self.publica, V4)
        self.assertEqual(codigo, 404)

    def test_sem_configuracao_o_webhook_arranca_e_o_registo_diz_que_a_rota_nao_existe(self) -> None:
        for rotulo, extra, outcome in (
            ("gwy-sem-canais", {}, "canais_internos_desligados"),
            (
                "gwy-meio-canais",
                {"KAMBA_SECRET_GWY_CANAIS_TOKEN": CREDENCIAL},
                "canais_internos_mal_configurados",
            ),
        ):
            with self.subTest(outcome):
                processo, publica, interna = self._gwy(rotulo, extra)
                self.assertTrue(
                    esperar_por(lambda: outcome in processo.texto(), 10),  # noqa: B023
                    processo.diagnostico(),
                )
                self.assertEqual(self._pedir(interna, V4)[0], 404)
                self.assertEqual(pedir("GET", publica, "/healthz")[0], 200)

    def test_o_caminho_inteiro_com_a_graph_falsa(self) -> None:
        processo = node.lancar(
            "services/gwy",
            "tests_bd/canais_internos.bd.test.ts",
            {
                "KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"),
                "ENSAIO_URL_APP": url_da_base("app"),
                "ENSAIO_TENANT_A": self.tenants[0],
                "ENSAIO_TENANT_B": self.tenants[1],
            },
            "gwy-canais-bd",
        )
        self.processos.append(processo)
        self.assertEqual(processo.popen.wait(timeout=120), 0, processo.diagnostico(8000))
        # Um ficheiro sem casos tambem sai com zero.
        self.assertIn("pass 5", processo.texto(), processo.diagnostico(8000))
