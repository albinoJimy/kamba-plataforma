"""O `POST /internal/channels` no processo que corre, e nao so nos testes (KAM-443), e fora do *webhook* (KAM-515).

O defeito era de ligacao: a rota existia, os testes montavam-na a mao, e nenhum processo a servia. Aqui correm os dois
processos verdadeiros da imagem: o `canais_servidor.ts`, com as variaveis que o compose lhe da, e o `server.ts`, que
recebe a Internet e nao serve a rota **nem com as variaveis dela no ambiente**.

A troca do `code` com a Meta nao se faz neste processo (sem `app_id`, a rota responde 503 antes de o `code` sair). O
caminho inteiro, com a Graph falsa e a base a serio, corre no `services/gwy/tests_bd/canais_internos.bd.test.ts`, que
este ficheiro lanca.
"""

from __future__ import annotations

import base64
import json
import secrets
import signal
import time
import uuid

from tests_entrada import node
from tests_integracao.base import ComServico, esperar_por, pedir, porta_livre, url_da_base

CREDENCIAL = f"gate5-{secrets.token_hex(12)}"
CAMINHO = "/internal/channels"
V4 = {"sessionInfoVersion": "3", "extras": {"featureType": "whatsapp_business_app_onboarding"}}


class TestOsCanaisNoProcessoDoGwy(ComServico):
    SERVICO = "gwy"

    @classmethod
    def _canais(cls, rotulo: str, extra: dict[str, str]) -> tuple[node.Processo, int]:
        porta = porta_livre()
        processo = node.lancar(
            "services/gwy",
            "src/canais_servidor.ts",
            {
                "KAMBA_AMBIENTE": "dev",
                "KAMBA_LIGAR_NUMERO": "ligada",
                "KAMBA_SECRET_META_APP_SECRET": f"gate5-{secrets.token_hex(12)}",
                "GWY_CANAIS_PORT": str(porta),
                "HOST": "127.0.0.1",
                **extra,
            },
            rotulo,
            porta=porta,
        )
        cls.processos.append(processo)
        return processo, porta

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
        do_compose = {"KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"), "KAMBA_SECRET_GWY_CANAIS_TOKEN": CREDENCIAL}
        cls.com, cls.interna = cls._canais("gwy-canais", do_compose)
        cls.esperar_que_responda(cls.com, cls.interna)
        cls.webhook, cls.publica, cls.das_metricas = cls._gwy("gwy-webhook", do_compose)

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

    def test_o_processo_do_webhook_nao_tem_a_rota_em_porta_nenhuma(self) -> None:
        """Nem com a base e a credencial no ambiente dele: quem as la puser outra vez nao liga a rota com isso."""
        for porta in (self.publica, self.das_metricas):
            self.assertEqual(self._pedir(porta, V4)[0], 404)
        self.assertNotIn("canais_internos", self.webhook.texto())

    def test_sem_configuracao_o_processo_sai_com_1_e_diz_porque(self) -> None:
        batch = url_da_base("batch")
        for rotulo, extra, outcome in (
            ("canais-sem-nada", {}, "canais_internos_desligados"),
            ("canais-sem-base", {"KAMBA_SECRET_GWY_CANAIS_TOKEN": CREDENCIAL}, "sem_base"),
            ("canais-sem-credencial", {"KAMBA_GWY_CANAIS_DB_URL": batch}, "sem_credencial"),
        ):
            with self.subTest(rotulo):
                processo, _ = self._canais(rotulo, extra)
                self.assertEqual(processo.popen.wait(timeout=30), 1, processo.diagnostico())
                self.assertTrue(esperar_por(lambda: outcome in processo.texto(), 5), processo.diagnostico())  # noqa: B023

    def test_depois_do_sinal_ainda_atende_e_sai_com_zero(self) -> None:
        """Na troca de Pods, quem resolveu o nome ha instantes ainda chega a este processo."""
        processo, porta = self._canais(
            "canais-a-sair",
            {"KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"), "KAMBA_SECRET_GWY_CANAIS_TOKEN": CREDENCIAL},
        )
        self.esperar_que_responda(processo, porta)
        processo.popen.send_signal(signal.SIGTERM)
        time.sleep(1)
        self.assertEqual(self._pedir(porta, V4)[0], 503, processo.diagnostico())
        self.assertEqual(processo.popen.wait(timeout=30), 0, processo.diagnostico())

    def test_o_caminho_inteiro_com_a_graph_falsa(self) -> None:
        # O registo e o guia do numero novo (KAM-548) sao do `onboarding-web`: a ligacao do `gwy-canais` nao os escreve.
        numero = f"123{secrets.randbelow(10**12):012d}"
        waba = f"9{secrets.randbelow(10**14):014d}"
        cursor = self.admin.cursor()
        cursor.execute(
            "WITH c AS (INSERT INTO platform.onboarding_case (tenant_id, fase, origem, nome_negocio, categoria_declarada, "
            "  nif_enc, nif_hmac, phone_enc, phone_hmac) "
            "  VALUES (%s, 'aguarda_es', 'convite', 'Loja de ensaio', 'mercearia', '\\x01', sha256(convert_to(%s, 'UTF8')), '\\x01', sha256(convert_to(%s, 'UTF8'))) "
            "  RETURNING id, tenant_id) "
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, numero_ligado_at) "
            "SELECT id, tenant_id, 'verificado', %s, %s, true, now() FROM c",
            (self.tenants[0], waba, waba, numero, waba),
        )
        processo = node.lancar(
            "services/gwy",
            "tests_bd/canais_internos.bd.test.ts",
            {
                "KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"),
                "ENSAIO_URL_APP": url_da_base("app"),
                "ENSAIO_TENANT_A": self.tenants[0],
                "ENSAIO_TENANT_B": self.tenants[1],
                "ENSAIO_NUMERO_NOVO": numero,
                "ENSAIO_WABA_NOVO": waba,
            },
            "gwy-canais-bd",
        )
        self.processos.append(processo)
        self.assertEqual(processo.popen.wait(timeout=120), 0, processo.diagnostico(8000))
        # Um ficheiro sem casos tambem sai com zero.
        self.assertIn("pass 9", processo.texto(), processo.diagnostico(8000))

    def test_os_tokens_guardados_passam_para_a_chave_nova(self) -> None:
        """KAM-619: com o cofre a falhar em cada pedido, a vez."""
        processo = node.lancar(
            "services/gwy",
            "tests_bd/passar_tokens.bd.test.ts",
            {"KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch"), "ENSAIO_TENANT_B": self.tenants[1]},
            "gwy-passar-tokens-bd",
        )
        self.processos.append(processo)
        self.assertEqual(processo.popen.wait(timeout=120), 0, processo.diagnostico(8000))
        self.assertIn("pass 5", processo.texto(), processo.diagnostico(8000))

    def test_o_comando_que_os_passa_recusa_sem_o_cofre_e_nao_da_contagem(self) -> None:
        do_servico = {
            "KAMBA_AMBIENTE": "staging",
            "KAMBA_SECRET_KEK_TOKEN_CLIENTE": f"ensaio:{base64.b64encode(secrets.token_bytes(32)).decode()}",
        }
        for rotulo, extra, codigo in (
            ("passar-sem-base", {}, "sem_ligacao"),
            ("passar-sem-cofre", {"KAMBA_GWY_CANAIS_DB_URL": url_da_base("batch")}, "sem_token_de_escrita"),
        ):
            with self.subTest(rotulo):
                processo = node.lancar("services/gwy", "src/passar_tokens.ts", {**do_servico, **extra}, rotulo)
                self.processos.append(processo)
                self.assertEqual(processo.popen.wait(timeout=30), 1, processo.diagnostico())
                self.assertIn(codigo, processo.texto())
                self.assertNotIn("por_passar_", processo.texto())
