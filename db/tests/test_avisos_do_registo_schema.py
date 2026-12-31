"""Os avisos ao dono de um registo contra a base (KAM-531 e KAM-538).

A lista fechada e a do codigo; o `kamba_app` escreve so que um aviso da loja do contexto saiu; e a descida.
"""

from __future__ import annotations

import re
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

RAIZ = Path(__file__).resolve().parents[2]
CONTRATO = RAIZ / "packages" / "core-ts" / "src" / "revisao" / "contrato.ts"
AVISOS_TS = RAIZ / "services" / "onboarding-web" / "src" / "lote" / "documentos" / "avisos.ts"
AVISOS = "platform.onboarding_aviso"
INSERIR = f"INSERT INTO {AVISOS} (onboarding_id, tenant_id, aviso, motivo_publico) VALUES (%s, %s, %s, %s) RETURNING id::text"


def ultrapassado() -> str:
    """O `SQL_AVISO_ULTRAPASSADO` do servico, com as constantes que ele usa ja postas."""
    texto = AVISOS_TS.read_text(encoding="utf-8")
    achado = re.search(r"export const SQL_AVISO_ULTRAPASSADO = `(.*?)`;", texto, re.S)
    do_guia = re.search(r"const AVISO_DO_GUIA = `(.*?)`;", texto, re.S)
    horas = re.search(r"const HORAS_DO_LEMBRETE = (\d+);", texto)
    fases = re.search(r'const FASES_DO_GUIA = "(.*?)";', texto)
    assert achado is not None and do_guia is not None and horas is not None and fases is not None
    consulta = achado.group(1).replace("${AVISO_DO_GUIA}", do_guia.group(1)).replace("${HORAS_DO_LEMBRETE}", horas.group(1))
    # O `vai_fechar` pergunta pelo `abandono.ts`, e ensaia-se com ele em `tests_bd/abandono.bd.test.ts`.
    return consulta.replace("${FASES_DO_GUIA}", fases.group(1)).replace("${SQL_AVISO_DE_FECHO_VALE}", "false")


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

    def test_um_aviso_que_deixou_de_ser_verdade_nao_sai(self) -> None:
        """KAM-538: cada aviso so vale enquanto o registo estiver onde ele diz. Achado da revisao adversarial."""
        consulta = ultrapassado()
        cursor = self.ligar("admin").cursor()
        valem = {
            "aprovado": {"aprovado", "provisionando"}, "falta_aceitar": {"kyc_pendente", "em_revisao"}, "ligar_numero": {"aguarda_es"},
            "rejeitado": {"rejeitado"}, "pedir_info": {"kyc_pendente"}, "cancelado": {"cancelado"}, "abandonado": {"abandonado"},
            # KAM-550: os do guia ate a loja abrir.
            "reconectar": {"aguarda_es", "aguarda_catalogo", "aguarda_teste"},
        }
        fases = set().union(*valem.values()) | {"activo"}
        for aviso, certas in valem.items():
            registo, tenant = caso(cursor)
            motivo = "nao_foi_possivel_validar" if aviso in ("rejeitado", "pedir_info") else None
            cursor.execute(INSERIR, (registo, tenant, aviso, motivo))
            if aviso == "reconectar":
                cursor.execute("INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado) VALUES (%s, %s, 'desligado')", (registo, tenant))
            vale = set()
            for fase in fases:
                cursor.execute("UPDATE platform.onboarding_case SET fase = %s WHERE id = %s", (fase, registo))
                cursor.execute(f"SELECT NOT {consulta} FROM {AVISOS} a WHERE a.onboarding_id = %s", (registo,))
                if cursor.fetchone()[0]:
                    vale.add(fase)
            self.assertEqual(vale, certas, aviso)

    def test_ligar_o_numero_depois_do_passo_so_vale_a_quem_o_soltaram(self) -> None:
        """KAM-540. O guia fica sem numero quando uma pessoa o solta, e volta a te-lo quando o dono liga outro."""
        consulta = ultrapassado()
        cursor = self.ligar("admin").cursor()
        registo, tenant = caso(cursor)
        cursor.execute(INSERIR, (registo, tenant, "ligar_numero", None))
        cursor.execute(
            "INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo) VALUES (%s, %s, 'falhado', 'ligacao_recusada')",
            (registo, tenant))
        for numero, certas in ((None, {"aguarda_es", "aguarda_catalogo", "aguarda_teste"}), ("100000000000001", {"aguarda_es"})):
            cursor.execute("UPDATE platform.onboarding_guia SET phone_number_id = %s WHERE onboarding_id = %s", (numero, registo))
            vale = set()
            for fase in ("aguarda_es", "aguarda_catalogo", "aguarda_teste", "activo", "abandonado"):
                cursor.execute("UPDATE platform.onboarding_case SET fase = %s WHERE id = %s", (fase, registo))
                cursor.execute(f"SELECT NOT {consulta} FROM {AVISOS} a WHERE a.onboarding_id = %s", (registo,))
                if cursor.fetchone()[0]:
                    vale.add(fase)
            self.assertEqual(vale, certas, numero)

    def test_o_aviso_da_suspensao_so_sai_enquanto_a_loja_estiver_assim(self) -> None:
        """KAM-540. O «voltou» de ontem nao chega a quem foi suspenso outra vez hoje."""
        consulta = ultrapassado()
        cursor = self.ligar("admin").cursor()
        registo, tenant = caso(cursor)
        cursor.execute("INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', 'loja de ensaio')", (tenant,))
        cursor.execute(INSERIR, (registo, tenant, "loja_suspensa", None))
        # So o estado se mede: as transicoes dele tem ensaio proprio.
        cursor.execute("SET LOCAL session_replication_role = replica")
        cursor.execute(
            "INSERT INTO platform.ts_sanction (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, case_id, "
            "justificacao_salto) SELECT %s, 'caso:' || g, 'suspensao', 'humana', 'x', 'loja_suspensa', g::text, g, 'x' "
            "FROM gen_random_uuid() g", (tenant,))
        for estado, sai in (("suspenso", ["loja_suspensa"]), ("encerrado", []), ("ativo", ["loja_reposta"]), ("suspenso", [])):
            if estado == "ativo":
                cursor.execute(INSERIR, (registo, tenant, "loja_reposta", None))
            cursor.execute("UPDATE platform.tenants SET estado = %s WHERE id = %s", (estado, tenant))
            cursor.execute(f"SELECT a.aviso FROM {AVISOS} a WHERE a.onboarding_id = %s AND NOT {consulta}", (registo,))
            self.assertEqual([x[0] for x in cursor.fetchall()], sai, estado)


class TestDescida(unittest.TestCase):
    """Desce com linhas dos avisos da `0178` e da `0191`, que a regra de antes nao admite, e volta a subir."""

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
            for aviso in ("aprovado", "ligar_numero", "cancelado", "abandonado", "reconectar", "sincronizacao_falhou", "sincronizacao_lembrete"):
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
