"""Os avisos ao dono de um registo contra a base (KAM-531 e KAM-538).

A lista fechada e a do codigo; o `kamba_app` escreve so que um aviso da loja do contexto saiu; e a descida.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import ligacao
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    ComBase,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)
from tests.test_kyc_schema import _dominio, _lista_ts, caso

CONTRATO = Path(__file__).resolve().parents[2] / "packages" / "core-ts" / "src" / "revisao" / "contrato.ts"
AVISOS = "platform.onboarding_aviso"
INSERIR = f"INSERT INTO {AVISOS} (onboarding_id, tenant_id, aviso, motivo_publico) VALUES (%s, %s, %s, %s) RETURNING id::text"


class TestAvisosDoRegisto(ComBase):
    def test_a_lista_e_a_do_codigo_e_so_dois_pedem_motivo(self) -> None:
        cursor = self.ligar("admin").cursor()
        avisos = _lista_ts(CONTRATO, "AVISOS")
        self.assertEqual(_dominio(cursor, "onboarding_aviso_aviso_ck"), tuple(sorted(avisos)))
        registo, tenant = caso(cursor)
        for aviso in avisos:
            with self.subTest(aviso=aviso):
                if aviso in ("rejeitado", "pedir_info"):
                    self.assertErroSql(VIOLACAO_DE_CHECK, cursor, INSERIR, (registo, tenant, aviso, None))
                else:
                    cursor.execute(INSERIR, (registo, tenant, aviso, None))

    def test_a_aplicacao_so_diz_que_saiu_e_so_na_loja_do_contexto(self) -> None:
        conexao = self.ligar("admin")
        cursor = conexao.cursor()
        linhas = []
        for _ in range(2):
            registo, tenant = caso(cursor)
            cursor.execute(INSERIR, (registo, tenant, "cancelado", None))
            linhas.append((cursor.fetchone()[0], tenant))
        cursor.execute("SET LOCAL ROLE kamba_app")
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (linhas[0][1],))
        for coluna in ("aviso", "motivo_publico", "tentativas"):
            self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"SELECT {coluna} FROM {AVISOS}")
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, cursor, f"UPDATE {AVISOS} SET tentativas = 0")
        cursor.execute(f"UPDATE {AVISOS} SET enviado_at = clock_timestamp() RETURNING id::text")
        self.assertEqual([x[0] for x in cursor.fetchall()], [linhas[0][0]])


class TestDescida(unittest.TestCase):
    """Desce com linhas dos dois avisos novos, que a regra de antes nao admite, e volta a subir."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def test_desce_com_linhas_e_volta(self) -> None:
        conexao = ligacao.ligar("admin")
        try:
            cursor = conexao.cursor()
            registo, tenant = caso(cursor)
            for aviso in ("aprovado", "ligar_numero", "cancelado"):
                cursor.execute(INSERIR, (registo, tenant, aviso, None))
            conexao.commit()
            alembic_ok("downgrade", "0172")
            cursor.execute(f"SELECT aviso FROM {AVISOS} WHERE onboarding_id = %s", (registo,))
            self.assertEqual([x[0] for x in cursor.fetchall()], ["aprovado"])
            conexao.commit()
            alembic_ok("upgrade", "head")
        finally:
            conexao.close()


if __name__ == "__main__":
    unittest.main()
