"""O GWY e o processo de entrada do worker-canal, contra a fila e a base reais.

Os dois processos de producao — `services/gwy/src/server.ts` e
`services/worker-canal/src/entrada.ts` — ja correm no gate 8, no `tests_entrada`,
que prova os criterios do KAM-013 (idempotencia, 503 com a fila parada, o anel do
segredo, o tecto do corpo). O 8 fica como esta. Aqui entram na lista uniforme do
gate 5 com **uma** ida que atravessa os dois servicos e as duas dependencias: um
POST assinado ao GWY (fila), consumido pela entrada (base), ate a linha em
`platform.inbound_events`.

A assinatura calcula-se em Python, pela biblioteca padrao: uma segunda
implementacao, e nao o modulo TypeScript que se mede.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets

from tests_entrada import node
from tests_integracao.base import (
    ComServico,
    esperar_por,
    pedir,
    porta_livre,
    url_da_base,
)

APP_SECRET = f"gate5-{secrets.token_hex(12)}"
VERIFY_TOKEN = f"gate5-{secrets.token_hex(8)}"

#: Identificadores sinteticos: o indicativo `999` nao e de pais nenhum.
WABA = "109000000000335"
PNID = "123000000000335"
TELEFONE = "999123450335"


def _corpo(wamid: str) -> bytes:
    carga = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": WABA,
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": TELEFONE,
                                "phone_number_id": PNID,
                            },
                            "contacts": [{"wa_id": TELEFONE, "profile": {"name": "Ensaio"}}],
                            "messages": [
                                {
                                    "from": TELEFONE,
                                    "id": wamid,
                                    "timestamp": "1765400000",
                                    "type": "text",
                                    "text": {"body": "gate 5"},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(carga, separators=(",", ":")).encode("utf-8")


class TestOGwyEAEntradaContraAFilaEABase(ComServico):
    SERVICO = "gwy"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.porta_interna = porta_livre()
        cls.gwy = node.lancar(
            "services/gwy",
            "src/server.ts",
            {
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "KAMBA_AMBIENTE": "dev",
                "KAMBA_SECRET_META_APP_SECRET": APP_SECRET,
                "KAMBA_SECRET_META_VERIFY_TOKEN": VERIFY_TOKEN,
                "PORT": str(cls.porta),
                "GWY_METRICS_PORT": str(cls.porta_interna),
                "HOST": "127.0.0.1",
            },
            "gwy",
            porta=cls.porta,
            porta_das_metricas=cls.porta_interna,
        )
        cls.processos.append(cls.gwy)
        cls.esperar_que_responda(cls.gwy, cls.porta)

        cls.porta_da_entrada = porta_livre()
        cls.entrada = node.lancar(
            "services/worker-canal",
            "src/entrada.ts",
            {
                "KAMBA_ENTRADA_DB_URL": url_da_base("app"),
                "KAMBA_CHR_RESOLVER_DB_URL": url_da_base("resolver"),
                "KAMBA_CHR_IDENTITY_DB_URL": url_da_base("identity"),
                # A guarda do ADR-011 corre antes de aceitar trabalho, e sem a
                # fase o processo nao arranca.
                "KAMBA_FASE": "piloto",
                "KAMBA_ENV": "dev",
                **node.chaves_de_identidade(),
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "ENTRADA_PORT": str(cls.porta_da_entrada),
            },
            "entrada",
            porta=cls.porta_da_entrada,
        )
        cls.processos.append(cls.entrada)
        cls.esperar_que_responda(cls.entrada, cls.porta_da_entrada)

    def test_o_healthz_dos_dois_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta_interna, "gwy")
        self.assertHealthzConforme(self.porta_da_entrada, "worker-canal")

    def test_uma_mensagem_assinada_chega_a_base_pela_fila(self) -> None:
        wamid = f"wamid.gate5{secrets.token_hex(12)}"
        corpo = _corpo(wamid)
        assinatura = "sha256=" + hmac.new(
            APP_SECRET.encode("utf-8"), corpo, hashlib.sha256
        ).hexdigest()
        codigo, resposta = pedir(
            "POST",
            self.porta,
            "/wa/webhook",
            corpo=corpo,
            cabecalhos={"content-type": "application/json", "x-hub-signature-256": assinatura},
        )
        self.assertEqual(codigo, 200, f"{resposta!r}{self.gwy.diagnostico()}")
        cursor = self.cursor()

        def chegou() -> bool:
            cursor.execute(
                "SELECT count(*) FROM platform.inbound_events "
                " WHERE waba_id = %s AND position(%s IN event_key) > 0",
                (WABA, wamid),
            )
            return int(cursor.fetchone()[0]) == 1

        self.assertTrue(
            esperar_por(chegou, 60),
            f"a mensagem nao chegou a inbound_events{self.entrada.diagnostico()}",
        )
