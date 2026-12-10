"""O publicador do worker-canal como processo, da base para a fila.

`services/worker-canal/src/publicador.ts` ja corre no gate 8, no `tests_entrada`
(`test_produtor`, KAM-279), dentro do circuito da encomenda. Aqui entra na lista
uniforme do gate 5 com a ida mais curta que atravessa as duas dependencias: um
evento emitido pela base (`platform.evt_emitir`) e publicado pelo processo, com
o *job* na fila do consumidor subscrito e a linha do outbox marcada.
"""

from __future__ import annotations

import json
import secrets
import string

from tests_entrada import node
from tests_eventos import fila as fila_mod
from tests_integracao.base import ComServico, esperar_por, porta_livre, url_da_base

CONSUMIDOR = "gate5-ensaio"
TIPO = "order.created"


class TestOPublicadorDaBaseParaAFila(ComServico):
    SERVICO = "worker-canal"

    @classmethod
    def arrancar(cls) -> None:
        cursor = cls.admin.cursor()
        cursor.execute("DELETE FROM platform.evt_subscricoes WHERE consumer = %s", (CONSUMIDOR,))
        cursor.execute(
            "INSERT INTO platform.evt_subscricoes "
            "(consumer, tipo, versao_max, finalidade, activo, exige_ordem) "
            "VALUES (%s, %s, 1, 'transacao', true, false)",
            (CONSUMIDOR, TIPO),
        )
        cls.porta = porta_livre()
        cls.publicador = node.lancar(
            "services/worker-canal",
            "src/publicador.ts",
            {
                "KAMBA_PUBLICADOR_DB_URL": url_da_base("batch"),
                "KAMBA_QUEUE_URL": node.url_da_fila(),
                "KAMBA_ENV": "dev",
                "PUBLICADOR_PORT": str(cls.porta),
            },
            "publicador",
            porta=cls.porta,
        )
        cls.processos.append(cls.publicador)
        cls.esperar_que_responda(cls.publicador, cls.porta)

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "admin", None) is not None:
            cls.admin.cursor().execute(
                "DELETE FROM platform.evt_subscricoes WHERE consumer = %s", (CONSUMIDOR,)
            )
        super().tearDownClass()

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_um_evento_emitido_pela_base_chega_a_fila_e_fica_publicado(self) -> None:
        # Letras e nao hexadecimal: a guarda de PII do `evt_emitir` le doze
        # digitos que comecem por `2449` como telefone (`tests_eventos/base.py`).
        agregado = "gate5-" + "".join(secrets.choice(string.ascii_lowercase) for _ in range(20))
        cursor = self.cursor()
        cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, gen_random_uuid(), 'order', %s, "
            "%s::jsonb, 'P1', ARRAY['transacao']::text[])",
            (TIPO, agregado, json.dumps({"order_id": agregado})),
        )
        evento = str(cursor.fetchone()[0])

        def publicado() -> bool:
            cursor.execute(
                "SELECT publicado_at IS NOT NULL, particao FROM platform.events_outbox "
                " WHERE event_id = %s",
                (evento,),
            )
            linha = cursor.fetchone()
            return linha is not None and bool(linha[0])

        self.assertTrue(
            esperar_por(publicado, 60),
            f"o evento nao ficou publicado{self.publicador.diagnostico()}",
        )
        cursor.execute(
            "SELECT particao FROM platform.events_outbox WHERE event_id = %s", (evento,)
        )
        fila = f"evt.{CONSUMIDOR}.p{int(cursor.fetchone()[0])}"
        with fila_mod.Fila() as cliente:
            self.assertIn(evento, cliente.jobs(fila), f"o job nao esta na fila {fila}")
