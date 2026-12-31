"""KAM-058 e KAM-534: a revisao da regua da mensalidade, contra PostgreSQL.

O motor corre como `kamba_batch`, e o que ele faz (do fim do teste a retoma, com o
`correrRegua` verdadeiro) mede-se em `packages/core-ts/tests_bd/regua.bd.test.ts`
(suite `tests_lote`). O que fica aqui e o que so a revisao prova:

```text
criterio 1   UNIQUE (billing_cycle_id, passo); o passo e de um ciclo do mesmo tenant
resultado    so a paragem para; so um aviso que saiu tem canal; a entrega diz-se uma vez
RLS          FORCE pela tenant_iso: a auditoria ve o seu tenant e nao o dos outros
privilegios  o lote insere, e so muda o canal e a hora da entrega; a aplicacao so le ate onde os avisos chegaram
downgrade    desce e volta
```

**O nome do ficheiro ordena-o depois do `test_reembolsos_do_pay.py`** (que desce
a `0050`) e antes do `test_subscricao_e_billing.py`, pela razao escrita nele.
"""

from __future__ import annotations

import re
import unittest
import uuid
from pathlib import Path

import ligacao
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    ConsultaDoTypeScript,
    alembic_ok,
    em_head,
    exigir_base_descartavel,
)
from tests_pagamentos.test_subscricao_e_billing import PRECO, ComBilling

RAIZ = Path(__file__).resolve().parents[2]
MODULO = RAIZ / "packages" / "core-ts" / "src" / "pagamentos" / "regua.ts"
#: Por *glob* e nao pelo numero: o numero e provisorio e da-se na integracao.
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_regua_de_cobranca.py"))

GRAVAR = ConsultaDoTypeScript("SQL_REGUA_GRAVAR_PASSO", MODULO)
ENTREGUE = ConsultaDoTypeScript("SQL_REGUA_ENTREGUE", MODULO)

#: Os quatro passos, pela ordem do `PASSOS_DA_REGUA`. Escritos aqui e confrontados
#: com o modulo e com a revisao, e nao importados: um oraculo importado do alvo
#: nao e oraculo.
OS_PASSOS = ["pedido", "lembrete", "aviso", "paragem"]
TABELA = "platform.billing_dunning_steps"
INSERIR = (
    f"INSERT INTO {TABELA} (tenant_id, billing_cycle_id, passo, executado_at, resultado, "
    "canal, config_versao) VALUES (%s, %s, %s, now(), %s, %s, 'v')"
)


def _anterior() -> str:
    achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
    assert achado is not None, "a revisao da regua nao diz o down_revision"
    return achado.group(1)


class ComRegua(ComBilling):
    """Um ciclo emitido, o tenant activo, e as ligacoes do lote e da auditoria."""

    def setUp(self) -> None:
        super().setUp()
        self.ciclo = self.abrir()
        self.lote = self.cursor_papel("batch", self.tenant)

    def gravar(self, passo: str, resultado: str = "notificado") -> str | None:
        self.lote.execute(GRAVAR.sql, GRAVAR.args(self.tenant, self.ciclo, passo, "2026-12-04T09:00:00Z", resultado, "v1"))
        linha = self.lote.fetchone()
        return None if linha is None else str(linha[0])


class TestDominios(ComRegua):
    def test_os_passos_sao_os_do_modulo_e_os_da_revisao(self) -> None:
        texto = MODULO.read_text(encoding="utf-8")
        achado = re.search(r"PASSOS_DA_REGUA = \[([^\]]*)\]", texto)
        self.assertIsNotNone(achado)
        self.assertEqual(re.findall(r'"([a-z_]+)"', achado.group(1)), OS_PASSOS)
        for passo in OS_PASSOS:
            self.assertIsNotNone(self.gravar(passo, "parado" if passo == "paragem" else "notificado"))
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.admin, INSERIR,
            (self.tenant, self.ciclo, "d10", "cancelado", None),
        )


class TestCriterio1Unicidade(ComRegua):
    def test_um_passo_por_ciclo(self) -> None:
        self.gravar("lembrete")
        self.confirmar(self.lote, self.tenant)
        self.assertErroSql(
            VIOLACAO_DE_UNICIDADE, self.admin, INSERIR,
            (self.tenant, self.ciclo, "lembrete", "saltado", None),
        )

    def test_o_gravar_do_modulo_absorve_a_repeticao(self) -> None:
        self.assertIsNotNone(self.gravar("lembrete"))
        self.assertEqual([self.gravar("lembrete") for _ in range(4)], [None] * 4)

    def test_um_ciclo_pago_nao_leva_mais_passos(self) -> None:
        self.appendar(self.pay, self.cobranca_do_ciclo(self.ciclo), self.conta, "pagamento_confirmado",
                      p_valor_minor=PRECO, p_provider_event_id=f"evt-{uuid.uuid4()}")
        self.confirmar(self.pay, self.tenant)
        self.assertEqual(self.estado_do_ciclo(self.ciclo), "paga")
        self.assertIsNone(self.gravar("lembrete"))

    def test_o_passo_e_de_um_ciclo_do_mesmo_tenant(self) -> None:
        outro = self.criar_tenant()
        self.assertErroSql(
            VIOLACAO_DE_FK, self.admin, INSERIR, (outro, self.ciclo, "lembrete", "saltado", None)
        )
        self.assertErroSql(
            VIOLACAO_DE_FK, self.admin, INSERIR, (self.tenant, str(uuid.uuid4()), "lembrete", "saltado", None)
        )


class TestResultado(ComRegua):
    def test_so_a_paragem_para_e_so_um_aviso_que_saiu_tem_canal(self) -> None:
        recusados = (
            ("lembrete", "parado", "ops"),
            ("paragem", "notificado", "ops"),
            ("paragem", "parado", None),
            ("paragem", "suspenso", "ops"),
            ("lembrete", "suspenso", "ops"),
            ("aviso", "sem_transicao", None),
            ("suspensao", "notificado", "ops"),
            ("suspensao", "saltado", None),
            ("lembrete", "notificado", None),
            ("lembrete", "saltado", "ops"),
            ("suspensao", "sem_transicao", "ops"),
            ("lembrete", "notificado", "whatsapp"),
        )
        for passo, resultado, canal in recusados:
            with self.subTest(passo=passo, resultado=resultado, canal=canal):
                self.assertErroSql(
                    VIOLACAO_DE_CHECK, self.admin, INSERIR, (self.tenant, self.ciclo, passo, resultado, canal)
                )
        self.assertErroSql(
            VIOLACAO_DE_CHECK, self.admin,
            f"INSERT INTO {TABELA} (tenant_id, billing_cycle_id, passo, executado_at, resultado, "
            "config_versao) VALUES (%s, %s, 'aviso', now(), 'cancelado', '')",
            (self.tenant, self.ciclo),
        )
        # Quem entregou sem hora, ou uma entrega de um passo sem canal.
        for campos in ("entregue_por = 'ana'", "entregue_at = now(), canal = NULL, resultado = 'saltado'"):
            self.gravar("lembrete")
            self.confirmar(self.lote, self.tenant)
            self.assertErroSql(VIOLACAO_DE_CHECK, self.admin, f"UPDATE {TABELA} SET {campos} WHERE billing_cycle_id = %s", (self.ciclo,))


class TestPrivilegiosERls(ComRegua):
    def test_a_rls_esta_ligada_e_forcada(self) -> None:
        self.semente.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (TABELA,)
        )
        self.assertEqual(tuple(self.semente.fetchone()), (True, True))

    def test_a_auditoria_e_a_loja_leem_o_seu_tenant_e_nao_o_dos_outros(self) -> None:
        self.gravar("lembrete")
        self.confirmar(self.lote, self.tenant)
        outro = self.criar_tenant()
        for contexto, esperado in ((self.tenant, 1), (outro, 0), (None, 0)):
            with self.subTest(contexto=contexto):
                for papel in ("audit", "app"):
                    cursor = self.cursor_papel(papel, contexto)
                    cursor.execute(f"SELECT count(passo) FROM {TABELA} WHERE billing_cycle_id = %s", (self.ciclo,))
                    self.assertEqual(cursor.fetchone()[0], esperado, papel)
                    self.confirmar(cursor, contexto)

    def test_o_lote_so_insere_e_diz_que_chegou_e_a_aplicacao_nao_escreve(self) -> None:
        passo = self.gravar("lembrete")
        # A entrega diz-se uma vez: a segunda nao muda a hora da primeira.
        for hora in ("2026-12-04T09:00:05Z", "2026-12-05T09:00:00Z"):
            self.lote.execute(ENTREGUE.sql, ENTREGUE.args(passo, self.tenant, hora))
        self.lote.execute(f"SELECT canal, entregue_at = '2026-12-04T09:00:05Z' FROM {TABELA} WHERE id = %s", (passo,))
        self.assertEqual(tuple(self.lote.fetchone()), ("dono", True))
        self.confirmar(self.lote, self.tenant)
        for sql in (
            f"UPDATE {TABELA} SET resultado = 'cancelado' WHERE billing_cycle_id = %s",
            f"DELETE FROM {TABELA} WHERE billing_cycle_id = %s",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.lote, sql, (self.ciclo,))
        app = self.cursor_papel("app", self.tenant)
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, app, f"SELECT resultado, entregue_por FROM {TABELA} WHERE billing_cycle_id = %s", (self.ciclo,)
        )
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, app, INSERIR, (self.tenant, self.ciclo, "aviso", "saltado", None))


class TestDowngradeDaRegua(unittest.TestCase):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta.

    **Nao exige `em_head()` no meio**, pela licao do KAM-089: com outra revisao
    por cima, o Alembic desce-a primeiro.
    """

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _existe(self) -> bool:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute("SELECT to_regclass('platform.billing_dunning_steps') IS NOT NULL")
            return bool(c.fetchone()[0])
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        alembic_ok("downgrade", _anterior())
        try:
            self.assertFalse(self._existe())
        finally:
            alembic_ok("upgrade", "head")
        self.assertTrue(self._existe())


if __name__ == "__main__":
    unittest.main()
