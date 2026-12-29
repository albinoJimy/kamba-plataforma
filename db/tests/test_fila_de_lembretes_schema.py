"""A revisao da fila de lembretes contra a base (KAM-438).

O que so uma base prova: uma linha por coisa a lembrar, os estados que se dizem por
inteiro (um emitido tem chave, um saltado tem motivo), o que cada papel pode mudar, e a
descida. O percurso com os processos esta em `db/tests_servicos/test_lembretes.py`.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import bootstrap
import ligacao
from tests import factories
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ComBase,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)

TABELA = "platform.reminders"
#: A revisao de baixo, lida do ficheiro: o numero desta e provisorio.
[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_fila_de_lembretes.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, contact_id, tipo, referencia_id, enviar_at, proxima_at, validade_ate) "
    "VALUES (%s, %s, %s, %s, now(), now(), now() + make_interval(mins => %s)) RETURNING reminder_id::text"
)


class TestFilaDeLembretes(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = self.ligar("admin").cursor()
        self.tenant = factories.tenant(self.admin)
        self.contacto = factories.contacto(self.admin, self.tenant)

    def _como(self, papel: str, tenant: str | None) -> None:
        self.admin.execute("SAVEPOINT papel")
        self.admin.execute(f"SET LOCAL ROLE {papel}")
        factories.contexto(self.admin, tenant)

    def _de_volta(self) -> None:
        self.admin.execute("RESET ROLE")
        self.admin.execute("RELEASE SAVEPOINT papel")

    def lembrete(self, tipo: str = "marcacao", referencia: str | None = None, minutos: int = 60) -> str:
        self.admin.execute(INSERIR, (self.tenant, self.contacto, tipo, referencia or str(uuid.uuid4()), minutos))
        return self.admin.fetchone()[0]

    def test_um_lembrete_por_referencia_e_por_tipo(self) -> None:
        referencia = str(uuid.uuid4())
        self.lembrete("marcacao", referencia)
        self.lembrete("carrinho", referencia)
        self.assertErroSql(VIOLACAO_DE_UNICIDADE, self.admin, INSERIR,
                           (self.tenant, self.contacto, "marcacao", referencia, 60))

    def test_o_tipo_e_a_validade_sao_da_base(self) -> None:
        ref = str(uuid.uuid4())
        for tipo, minutos in (("aniversario", 60), ("marcacao", 0), ("marcacao", -1)):
            with self.subTest(tipo=tipo, minutos=minutos):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, self.contacto, tipo, ref, minutos))

    def test_o_contacto_e_da_loja_do_lembrete(self) -> None:
        outra = factories.tenant(self.admin)
        self.assertErroSql(VIOLACAO_DE_FK, self.admin, INSERIR, (outra, self.contacto, "marcacao", str(uuid.uuid4()), 60))

    def test_cada_estado_diz_o_que_aconteceu(self) -> None:
        ident = self.lembrete()
        for sql in (
            "estado = 'emitido', tratado_at = now()",
            "estado = 'pendente', chave = 'k'",
            "estado = 'saltado', tratado_at = now()",
            "estado = 'cancelado'",
            "tratado_at = now()",
            "motivo = 'frase com espacos'",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {TABELA} SET {sql} WHERE reminder_id = %s", (ident,))
        for sql in ("motivo = 'WINDOW_CLOSED'", "estado = 'saltado', tratado_at = now()"):
            self.admin.execute(f"UPDATE {TABELA} SET {sql} WHERE reminder_id = %s", (ident,))

    def test_a_aplicacao_nao_muda_quem_se_lembra_nem_ve_a_outra_loja(self) -> None:
        self.lembrete()
        self._como("kamba_app", self.tenant)
        for coluna in ("tenant_id = tenant_id", "contact_id = contact_id", "tipo = tipo", "referencia_id = referencia_id"):
            with self.subTest(coluna=coluna):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {TABELA} SET {coluna}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"DELETE FROM {TABELA}")
        factories.contexto(self.admin, str(uuid.uuid4()))
        self.admin.execute(f"SELECT count(*) FROM {TABELA}")
        self.assertEqual(self.admin.fetchone()[0], 0)
        self._de_volta()

    def test_o_lote_le_os_vencidos_e_nao_le_o_resto(self) -> None:
        self.lembrete()
        self._como("kamba_batch", None)
        self.admin.execute(f"SELECT reminder_id, tipo, referencia_id FROM {TABELA} WHERE tenant_id = %s "
                           "AND estado = 'pendente' AND proxima_at <= now()", (self.tenant,))
        self.assertEqual(len(self.admin.fetchall()), 1)
        # O identificador interno le-o desde a 0202 (KAM-576), para apagar os lembretes de quem pediu; o resto nao.
        self.admin.execute(f"SELECT contact_id FROM {TABELA} WHERE tenant_id = %s", (self.tenant,))
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"SELECT chave FROM {TABELA}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.admin, f"UPDATE {TABELA} SET estado = 'cancelado'")
        self._de_volta()


class TestDowngrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    def test_desce_e_volta(self) -> None:
        conexao = ligacao.ligar("admin")
        self.addCleanup(conexao.close)
        c = conexao.cursor()
        # Ate a de baixo desta: as que vieram depois descem primeiro.
        alembic_ok("downgrade", ANTES)
        try:
            c.execute("SELECT to_regclass(%s) IS NULL, NOT EXISTS (SELECT 1 FROM information_schema.columns "
                      "WHERE table_name = 'agent_replies' AND column_name = 'validade_ate')", (TABELA,))
            self.assertEqual(tuple(c.fetchone()), (True, True))
            conexao.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
