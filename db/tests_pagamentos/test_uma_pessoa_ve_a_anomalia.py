"""Uma pessoa da KAMBA ve as anomalias dos pagamentos e diz que as viu, pela chave com que entrou (KAM-533, revisao `0173`).

Quem as poe la mede-se em `db/tests_entrada/test_verificacao_dos_pagamentos.py`. Aqui, quem as ve: a consola, a funcao da
base, os papeis, o rasto e a descida.

**O nome conta**, pela razao do `test_um_so_portao.py`: deixa linhas na `audit_log`, e corre depois dele.
"""

from __future__ import annotations

import io
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ligacao
from tests import factories
from tests.base import alembic_ok
from tests.portao import base_do_ensaio, bg, na_base, na_consola
from tests_pagamentos.manual_base import ComConfirmacaoManual

[REVISAO] = (Path(__file__).resolve().parents[1] / "migrations" / "versions").glob("*_verificacao_dos_pagamentos.py")
[ANTES] = re.findall(r'^down_revision = "(\d+)"$', REVISAO.read_text(encoding="utf-8"), re.M)
MOTOR = Path(__file__).resolve().parents[2] / "packages" / "core-ts" / "src" / "pagamentos" / "anomalias.ts"

VER = "SELECT platform.anomalia_marcar_vista(%s, %s, %s)"
MOTIVO = "compra de ensaio do dono"


class TestVerUmaAnomalia(ComConfirmacaoManual):
    def setUp(self) -> None:
        super().setUp()
        # Depois de o contacto e a cobranca existirem, e antes de a limpeza deles correr.
        self.addCleanup(self._largar)

    def _largar(self) -> None:
        self.semente.execute("SELECT to_regclass('platform.payment_anomalies') IS NOT NULL")
        if self.semente.fetchone()[0]:
            self.semente.execute("DELETE FROM platform.payment_anomalies WHERE tenant_id = ANY(%s::uuid[])", (self._tenants,))

    def anomalia(self, loja: str | None = None, tipo: str = "cadeia_partida", gravidade: int = 5,
                 cobranca: str | None = None, sinal: int | None = None) -> str:
        self.semente.execute(
            "INSERT INTO platform.payment_anomalies (tenant_id, tipo, gravidade, chave, charge_id, signal_id) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id::text",
            (loja or self.tenant, tipo, gravidade, f"{tipo}:{uuid.uuid4()}", cobranca, sinal))
        return self.semente.fetchone()[0]

    def estado(self, anomalia: str) -> tuple:
        self.semente.execute(
            "SELECT vista_at IS NOT NULL, vista_por, vista_motivo FROM platform.payment_anomalies WHERE id = %s", (anomalia,))
        return tuple(self.semente.fetchone())

    def test_ve_se_e_marca_se_na_consola(self) -> None:
        self.semente.execute(
            "INSERT INTO platform.fraud_signals (tenant_id, contact_id, regra, severidade, accao) "
            "VALUES (%s, %s, 'auto_compra', 4, 'registar') RETURNING id", (self.tenant, self.dono))
        sinal = self.semente.fetchone()[0]
        outra = self.criar_tenant()
        grave = self.anomalia(cobranca=self.cobranca, tipo="auto_compra", gravidade=4, sinal=sinal)
        leve = self.anomalia(outra, "cod_sem_pagamento_repetido", 2)
        # A cobranca que ja nao existe tambem se mostra.
        sem_cobranca = self.anomalia(outra, "elo_desaparecido", 5, cobranca=str(uuid.uuid4()))
        self.semente.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (self.encomenda,))
        numero = self.semente.fetchone()[0]

        codigo, texto = na_consola("ana", "anomalias")
        self.assertEqual(codigo, 0, texto)
        for pedaco in (grave, leve, sem_cobranca, self.tenant, outra, self.cobranca, f"pedido {numero}", "gravidade 4",
                       "quem comprou e quem confirma", f"pessoa {self.dono}", "ja nao existe"):
            self.assertIn(pedaco, texto)
        self.assertLess(texto.index(sem_cobranca), texto.index(grave), "as mais graves primeiro")
        self.assertLess(texto.index(grave), texto.index(leve))

        codigo, texto = na_consola("ana", f"anomalia-vista {grave}", MOTIVO)
        self.assertEqual((codigo, "vista:" in texto), (0, True), texto)
        self.assertEqual(self.estado(grave), (True, "ana", MOTIVO))
        self.assertNotIn(grave, na_consola("rui", "anomalias")[1])
        # A segunda pessoa ja nao a encontra, e o que a primeira escreveu fica.
        self.assertEqual(na_consola("rui", f"anomalia-vista {grave}", MOTIVO)[0], 1)
        self.assertEqual(na_base(self.tenant, VER, grave, MOTIVO, "rui"), "anomalia_ja_vista")
        self.assertEqual(self.estado(grave), (True, "ana", MOTIVO))
        # Nem o pagamento, nem o sinal: ver nao decide nada.
        self.assertEqual(self.estado_da_cobranca(self.cobranca), "emitida")
        self.semente.execute(
            "SELECT actor_type, actor_id, action, entity_id FROM platform.audit_log "
            "WHERE tenant_id = %s AND entity = 'payment_anomalies'", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.semente.fetchall()], [("staff", "ana", "review.acesso", f"{grave}:vista")])

    def test_uma_chave_de_nomes_nao_ve_anomalias(self) -> None:
        anomalia = self.anomalia()
        escritas = []
        linhas = iter(("anomalias", f"anomalia-vista {anomalia}", MOTIVO, "sair"))
        dito = io.StringIO()
        bg.consola_de_pagamentos(
            bg.Sessao(uuid.uuid4().hex, "SHA256:ensaio", "nomes", "staging", "h",
                      datetime.now(timezone.utc) + timedelta(hours=1), "eva"),
            lambda *a: escritas.append(a), base_do_ensaio().correr, lambda _: next(linhas), dito, dito)
        self.assertNotIn(anomalia, dito.getvalue())
        self.assertEqual(self.estado(anomalia), (False, None, None))

    def test_o_que_a_base_recusa(self) -> None:
        anomalia = self.anomalia()
        self.assertEqual(na_base(self.tenant, VER, str(uuid.uuid4()), MOTIVO, "ana"), "anomalia_desconhecida")
        self.assertEqual(na_base(self.criar_tenant(), VER, anomalia, MOTIVO, "ana"), "anomalia_desconhecida")
        for motivo, quem in (("ok", "ana"), (None, "ana"), ("x" * 301, "ana"), ("liguei ao 923 456 789", "ana"),
                             (MOTIVO, None), (MOTIVO, "Ana Maria")):
            with self.subTest(motivo=motivo, quem=quem), self.assertRaisesRegex(Exception, "23514"):
                na_base(self.tenant, VER, anomalia, motivo, quem)
        self.assertEqual(na_consola("ana", f"anomalia-vista {anomalia}", "x" * 301)[0], bg.SAIDA_PEDIDO_INVALIDO)
        self.assertEqual(self.estado(anomalia), (False, None, None))

    def test_cada_papel_so_faz_o_seu(self) -> None:
        anomalia = self.anomalia()
        ver, ler = (VER, (anomalia, MOTIVO, "ana")), ("SELECT 1 FROM platform.payment_anomalies", ())
        casa = ("SELECT * FROM platform.confirmadores_das_anomalias(now())", ())
        calar = ("UPDATE platform.payment_anomalies SET vista_at = now(), vista_por = 'ana', vista_motivo = 'motivo'", ())
        for papel, (sql, valores) in (
            ("app", ver), ("batch", ver), ("audit", ver), ("app", ler), ("breakglass", ler), ("batch", calar), ("app", casa),
            ("breakglass", casa), ("app", ("SELECT 1 FROM platform.payment_ledger_proofs", ())),
            ("batch", ("DELETE FROM platform.payment_anomalies", ())), ("batch", ("DELETE FROM platform.payment_ledger_proofs", ())),
            ("batch", ("DELETE FROM platform.payment_checks", ())),
        ):
            conexao = ligacao.ligar(papel)
            self.addCleanup(conexao.close)
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (self.tenant,))
            with self.subTest(papel=papel, sql=sql), self.assertRaisesRegex(Exception, "42501"):
                cursor.execute(sql, valores)

    def test_quem_confirma_na_loja_sai_sem_telefone_e_so_a_loja_do_contexto(self) -> None:
        """O lote nao le telefones: o resumo so sai quando ja e o de quem pagou uma cobranca da loja."""
        outra = self.criar_tenant()
        self.criar_confirmador(outra, self.criar_contacto(outra))
        resumos: dict[str, str] = {}
        factories.versao_de_chave(self.semente)
        for quem in (self.dono, self.segundo):
            self.semente.execute(
                "UPDATE platform.contacts SET phone_hmac = sha256(convert_to(%s, 'UTF8')), hmac_kid = %s WHERE contact_id = %s "
                "RETURNING encode(phone_hmac, 'hex')", (quem, factories.KID_DE_TESTE, quem))
            resumos[quem] = self.semente.fetchone()[0]
        ler = "SELECT contact_id::text, phone_hmac FROM platform.confirmadores_das_anomalias(now() - interval '1 day')"

        def no_lote() -> dict:
            cursor = self.cursor_papel("batch", self.tenant)
            cursor.execute(ler)
            linhas = {a: b for a, b in cursor.fetchall()}
            self.confirmar(cursor, self.tenant)
            return linhas

        self.assertEqual(no_lote(), {self.dono: None, self.segundo: None})
        # A coluna nao se escreve por porta nenhuma hoje (KAM-533): o administrador finge o que o PAY fara.
        self.semente.execute("ALTER TABLE platform.payment_charges DISABLE TRIGGER USER")
        try:
            self.semente.execute(
                "UPDATE platform.payment_charges SET payer_hmac = decode(%s, 'hex') WHERE id = %s", (resumos[self.dono], self.cobranca))
        finally:
            self.semente.execute("ALTER TABLE platform.payment_charges ENABLE TRIGGER USER")
        self.assertEqual(no_lote(), {self.dono: resumos[self.dono], self.segundo: None})

    def test_todas_as_anomalias_e_todos_os_desfechos_tem_texto(self) -> None:
        self.semente.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'payment_anomalies_tipo_ck'")
        tipos = set(re.findall(r"'([a-z_]+)'", self.semente.fetchone()[0]))
        self.assertEqual(tipos, set(bg.O_QUE_E_A_ANOMALIA))
        # As regras do motor entram todas, menos a do extracto, que nenhuma tarefa corre (KAM-404).
        texto = MOTOR.read_text(encoding="utf-8")
        regras = set(re.findall(r'^\s*regra: "([a-z_]+)",', texto[texto.index("export const REGRAS"):texto.index("REGRA_POR_ID")], re.M))
        self.assertEqual(len(regras), 8)
        self.assertEqual(tipos - regras, {"cadeia_partida", "elo_desaparecido", "projeccao_divergente"})
        self.assertEqual(regras - tipos, {"extracto_divergente"})
        self.semente.execute("SELECT prosrc FROM pg_proc WHERE proname = 'anomalia_marcar_vista'")
        self.assertEqual(set(re.findall(r"RETURN '([a-z_]+)'", self.semente.fetchone()[0])) - set(bg.DESFECHOS), set())

    def test_a_descida_tira_so_o_que_acrescentou(self) -> None:
        na_base(self.tenant, VER, self.anomalia(), MOTIVO, "ana")
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", ANTES)
        self.semente.execute(
            "SELECT to_regclass('platform.payment_anomalies'), to_regclass('platform.payment_ledger_proofs'), "
            "to_regclass('platform.payment_checks'), to_regproc('platform.anomalia_marcar_vista'), "
            "to_regproc('platform.projeccoes_divergentes'), to_regproc('platform.confirmadores_das_anomalias'), "
            "nullif(has_function_privilege('kamba_batch', 'platform.payment_instante(timestamptz)', 'EXECUTE'), false)")
        self.assertEqual(list(self.semente.fetchone()), [None] * 7)
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_ler('limitacoes', '')")
        with self.assertRaisesRegex(Exception, "nao ha nada chamado"):
            cursor.execute("SELECT platform.breakglass_ler('anomalias', '')")
