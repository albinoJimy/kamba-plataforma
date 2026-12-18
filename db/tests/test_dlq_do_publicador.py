"""O publicador poe na DLQ o envelope que recusa ao fim do tecto (KAM-372).

Corre o `SQL_OUTBOX_PARA_DLQ` do modulo (e nao uma copia) contra a base, com o
papel do publicador (`kamba_batch`), e prova as tres propriedades que o ensaio de
TypeScript, com uma base falsa, nao alcanca:

* a linha sai do outbox e entra na `platform.events_dlq`, com o motivo e as
  tentativas, numa so instrucao;
* sobre uma entrada aberta do mesmo evento, nao duplica (o `ON CONFLICT` da
  unicidade parcial da `0005` infere-se);
* o `kamba_app`, que produz, nao a pode correr: o `DELETE` no outbox e do lote.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from tests.base import PRIVILEGIO_INSUFICIENTE, ComBase, ConsultaDoTypeScript

CONSULTAS = (
    Path(__file__).resolve().parents[2]
    / "packages" / "core-ts" / "src" / "eventos" / "consultas.ts"
)


class TestOutboxParaDlq(ComBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.para_dlq = ConsultaDoTypeScript("SQL_OUTBOX_PARA_DLQ", CONSULTAS)

    def setUp(self) -> None:
        super().setUp()
        self.cursor = self.ligar("admin").cursor()
        self.tenant = str(uuid.uuid4())
        self.event_id = str(uuid.uuid4())
        envelope = {
            "id": self.event_id,
            "tipo": "conversation.mode_changed",
            "versao": 3,
            "tenant_id": self.tenant,
            "produtor": "",
            "classe_pii": "P0",
            "finalidades": ["operacao"],
            "payload": {},
        }
        self.cursor.execute(
            "INSERT INTO platform.events_outbox (event_id, tipo, versao, tenant_id, "
            " agregado_tipo, agregado_id, agregado_seq, particao, envelope, tentativas) "
            "VALUES (%s, 'conversation.mode_changed', 3, %s, 'conversation', 'conv-1', 1, 0, "
            " %s::jsonb, 19) RETURNING id",
            (self.event_id, self.tenant, json.dumps(envelope)),
        )
        self.id = self.cursor.fetchone()[0]

    def como(self, papel: str, *ids) -> int:
        self.cursor.execute(f"SET LOCAL ROLE {papel}")
        try:
            self.cursor.execute(
                self.para_dlq.sql, self.para_dlq.args(list(ids), "envelope_invalido")
            )
            return int(self.cursor.rowcount)
        finally:
            self.cursor.execute("RESET ROLE")

    def no_outbox(self) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE event_id = %s", (self.event_id,)
        )
        return int(self.cursor.fetchone()[0])

    def na_dlq(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT consumer, erro, tentativas, estado, versao FROM platform.events_dlq "
            " WHERE event_id = %s ORDER BY id",
            (self.event_id,),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def test_a_linha_sai_do_outbox_e_entra_na_dlq(self) -> None:
        self.assertEqual(self.como("kamba_batch", self.id), 1)
        self.assertEqual(self.no_outbox(), 0)
        self.assertEqual(
            self.na_dlq(), [("publicador", "envelope_invalido", 20, "aberta", 3)]
        )

    def test_sobre_uma_entrada_aberta_nao_duplica(self) -> None:
        self.cursor.execute(
            "INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, "
            " envelope, erro, tentativas) "
            "VALUES ('publicador', %s, 'conversation.mode_changed', 3, %s, '{}'::jsonb, "
            " 'antes', 1)",
            (self.event_id, self.tenant),
        )
        self.assertEqual(self.como("kamba_batch", self.id), 0)
        self.assertEqual(self.no_outbox(), 0)
        self.assertEqual([e[1] for e in self.na_dlq()], ["antes"])

    def test_o_kamba_app_nao_a_pode_correr(self) -> None:
        self.cursor.execute("SET LOCAL ROLE kamba_app")
        try:
            self.assertErroSql(
                PRIVILEGIO_INSUFICIENTE,
                self.cursor,
                self.para_dlq.sql,
                self.para_dlq.args([self.id], "envelope_invalido"),
            )
        finally:
            self.cursor.execute("RESET ROLE")
