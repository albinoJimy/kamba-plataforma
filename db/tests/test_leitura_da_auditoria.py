"""KAM-601: ler o registo de auditoria de uma loja deixa registo, e nao ha forma de o tirar (criterio 9 do KAM-012)."""

from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

import auditoria
import ligacao
from tests import factories
from tests.test_auditoria import _desligar, _religar
from tests.base import ComBase

ABRIR = "SELECT platform.audit_leitura_abrir(%s, %s, %s)"
LINHAS = "SELECT * FROM platform.audit_leitura_linhas(%s, %s)"
QUEM, MOTIVO = "SHA256:ensaio+chave/1", "CASO-601"


class ComDuasLojas(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = ligacao.ligar("admin")
        self.addCleanup(self.admin.close)
        cursor = self.admin.cursor()
        self.a, self.b = factories.tenant(cursor), factories.tenant(cursor)
        for loja, sku in ((self.a, "sku-de-a"), (self.b, "sku-de-b")):
            cursor.execute(
                "SELECT platform.audit_append(%s,'owner','dono','stock.adjust','sku',%s,NULL,sha256('x'))", (loja, sku)
            )
        self.admin.commit()
        self.addCleanup(self._limpar)
        self.audit = self.ligar("audit")
        self.cursor_audit = self.audit.cursor()

    def _limpar(self) -> None:
        cursor = self.admin.cursor()
        _desligar(cursor)
        cursor.execute("DELETE FROM platform.audit_log WHERE tenant_id IN (%s, %s) OR (tenant_id IS NULL AND entity_id = %s)",
                       (self.a, self.b, MOTIVO))
        _religar(cursor)
        cursor.execute("DELETE FROM platform.audit_heads WHERE tenant_id IN (%s, %s) OR tenant_id IS NULL", (self.a, self.b))
        cursor.execute("DELETE FROM platform.tenants WHERE id IN (%s, %s)", (self.a, self.b))
        self.admin.commit()

    def _abrir(self, loja: str, *, confirmar: bool = True) -> str:
        self.cursor_audit.execute(ABRIR, (loja, QUEM, MOTIVO))
        chave = str(self.cursor_audit.fetchone()[0])
        if confirmar:
            self.audit.commit()
        return chave

    def _registos(self, loja: str) -> list[tuple]:
        cursor = self.admin.cursor()
        cursor.execute("SELECT actor_type, actor_id, entity, entity_id FROM platform.audit_log "
                       "WHERE tenant_id = %s AND action = 'audit.read'", (loja,))
        linhas = [tuple(linha) for linha in cursor.fetchall()]
        self.admin.rollback()
        return linhas

    def _recusada(self, sql: str, parametros: tuple, estado: str = "42501") -> None:
        self.assertErroSql(estado, self.cursor_audit, sql, parametros)
        self.audit.rollback()


class TestLeituraRegistada(ComDuasLojas):
    def test_a_leitura_fica_na_cadeia_da_loja_com_quem_e_porque(self) -> None:
        self.cursor_audit.execute(LINHAS, (self.a, self._abrir(self.a)))
        lidas = self.cursor_audit.fetchall()
        self.assertEqual([linha[5] for linha in lidas], ["stock.adjust", "audit.read"])
        self.assertEqual(self._registos(self.a), [("staff", QUEM, "audit_log", MOTIVO)])
        self.assertEqual(auditoria.verificar(self.admin.cursor(), self.a), [])

    def test_quem_desfaz_a_transaccao_nao_chega_a_ler(self) -> None:
        chave = self._abrir(self.a, confirmar=False)
        self._recusada(LINHAS, (self.a, chave))
        self.assertEqual(self._registos(self.a), [])
        chave = self._abrir(self.a, confirmar=False)
        self.audit.rollback()
        self._recusada(LINHAS, (self.a, chave))

    def test_num_ponto_de_salvaguarda_tambem_nao(self) -> None:
        self.cursor_audit.execute("SAVEPOINT s")
        chave = self._abrir(self.a, confirmar=False)
        self.cursor_audit.execute("RELEASE SAVEPOINT s")
        self._recusada(LINHAS, (self.a, chave))

    def test_a_abertura_de_uma_loja_nao_abre_outra(self) -> None:
        chave = self._abrir(self.a)
        self._recusada(LINHAS, (self.b, chave))
        self.cursor_audit.execute(LINHAS, (self.a, chave))
        self.assertNotIn("sku-de-b", str(self.cursor_audit.fetchall()))

    def test_so_a_chave_de_quem_abriu_serve_e_a_linha_nao_a_diz(self) -> None:
        """O papel e um so: com o numero da linha, outra pessoa lia pela abertura da primeira."""
        chave = self._abrir(self.a)
        self.cursor_audit.execute(LINHAS, (self.a, chave))
        linhas = self.cursor_audit.fetchall()
        self.assertNotIn(chave, str(linhas))
        for outra in ("00000000-0000-0000-0000-000000000000", linhas[-1][9][:16].hex(), None):
            with self.subTest(outra=outra):
                self._recusada(LINHAS, (self.a, outra))

    def test_uma_loja_que_nao_existe_nao_se_abre(self) -> None:
        self._recusada(ABRIR, ("11111111-1111-4111-8111-111111111111", QUEM, MOTIVO), "P0002")

    def test_a_abertura_esquecida_nao_segura_o_registo_da_loja(self) -> None:
        self._abrir(self.a, confirmar=False)
        self.cursor_audit.execute("SHOW idle_in_transaction_session_timeout")
        self.assertEqual(self.cursor_audit.fetchone()[0], "10s")
        self.audit.commit()
        self.cursor_audit.execute("SHOW idle_in_transaction_session_timeout")
        self.assertNotEqual(self.cursor_audit.fetchone()[0], "10s")
        self.audit.rollback()

    def test_a_abertura_acaba_ao_fim_de_quinze_minutos(self) -> None:
        chave = self._abrir(self.a)
        cursor = self.admin.cursor()
        for minutos, serve in ((14, True), (16, False)):
            _desligar(cursor)
            cursor.execute("UPDATE platform.audit_log SET criado_at = now() - make_interval(mins => %s) "
                           "WHERE tenant_id = %s AND action = 'audit.read'", (minutos, self.a))
            _religar(cursor)
            self.admin.commit()
            with self.subTest(minutos=minutos):
                if serve:
                    self.cursor_audit.execute(LINHAS, (self.a, chave))
                    self.assertEqual(len(self.cursor_audit.fetchall()), 2)
                    self.audit.rollback()
                else:
                    self._recusada(LINHAS, (self.a, chave))

    def test_sem_nome_ou_sem_motivo_nao_ha_abertura(self) -> None:
        for quem, motivo in ((None, MOTIVO), ("", MOTIVO), ("  ", MOTIVO), (QUEM, None), (QUEM, ""),
                             (QUEM, "o cliente disse que nao pagou"), (QUEM, "CASO-1\nx")):
            with self.subTest(quem=quem, motivo=motivo):
                self._recusada(ABRIR, (self.a, quem, motivo), "23514")
        self.assertEqual(self._registos(self.a), [])

    def test_as_portas_repoem_o_contexto_que_havia(self) -> None:
        factories.contexto(self.cursor_audit, self.b)
        chave = self._abrir(self.a, confirmar=False)
        self.cursor_audit.execute("SELECT current_setting('app.tenant_id', true)")
        self.assertEqual(self.cursor_audit.fetchone()[0], self.b)
        self.audit.commit()
        self.cursor_audit.execute("SELECT set_config('app.tenant_id', %s, true)", (self.b,))
        self.cursor_audit.execute(LINHAS, (self.a, chave))
        self.cursor_audit.execute("SELECT current_setting('app.tenant_id', true)")
        self.assertEqual(self.cursor_audit.fetchone()[0], self.b)

    def test_so_o_papel_de_auditoria_passa_pelas_portas(self) -> None:
        for papel in ("app", "batch", "identity", "resolver", "agr"):
            for sql, parametros in ((ABRIR, (self.a, QUEM, MOTIVO)), (LINHAS, (self.a, self.a))):
                with self.subTest(papel=papel, sql=sql):
                    self.assertErroSql("42501", self.ligar(papel).cursor(), sql, parametros)


class TestLinhaDeComandos(ComDuasLojas):
    """O `db/auditoria.py` usado por uma pessoa."""

    def _correr(self, *argumentos: str) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            try:
                codigo = auditoria.main(list(argumentos))
            except SystemExit as fim:
                codigo = int(fim.code or 0)
        return codigo, saida.getvalue()

    def test_verificar_e_ler_uma_loja_com_o_papel_estreito(self) -> None:
        comum = ("--papel", "audit", "--tenant", self.a, "--por", QUEM, "--motivo", MOTIVO)
        self.assertEqual(self._correr("verificar", *comum), (0, "auditoria: cadeia intacta\n"))
        codigo, texto = self._correr("ler", *comum)
        self.assertEqual(codigo, 0)
        self.assertIn("sku-de-a", texto)
        self.assertNotIn("sku-de-b", texto)
        self.assertEqual(len(self._registos(self.a)), 2)

    def test_o_papel_estreito_ve_uma_linha_alterada(self) -> None:
        cursor = self.admin.cursor()
        _desligar(cursor)
        cursor.execute("UPDATE platform.audit_log SET entity_id = 'outro' WHERE tenant_id = %s", (self.a,))
        _religar(cursor)
        self.admin.commit()
        codigo, texto = self._correr("verificar", "--papel", "audit", "--tenant", self.a, "--por", QUEM, "--motivo", MOTIVO)
        self.assertEqual(codigo, 2)
        self.assertIn("hash errado", texto)

    def test_sem_nome_ou_motivo_nem_abre_ligacao(self) -> None:
        for argumentos in (
            ("breakglass", "--actor", "SHA256:x"),
            ("breakglass", "--actor", "SHA256:x", "--por", QUEM),
            ("breakglass", "--actor", "SHA256:x", "--por", QUEM, "--motivo", "com espacos"),
            ("ler", "--papel", "audit", "--tenant", self.a),
            ("verificar", "--papel", "audit", "--tenant", self.a),
            ("verificar", "--papel", "audit", "--por", QUEM, "--motivo", MOTIVO),
            ("ler", "--tenant", self.a, "--por", QUEM, "--motivo", MOTIVO),
        ):
            with self.subTest(argumentos=argumentos), mock.patch.object(auditoria, "_ligar") as ligar:
                self.assertEqual(self._correr(*argumentos)[0], 2)
                ligar.assert_not_called()

    def test_o_pod_de_quem_le_espera_sem_ligar_e_sai_logo(self) -> None:
        """O Pod da `leitura-da-auditoria` nao le nada: le quem la entra, e assim as linhas nao ficam no registo do no."""
        with mock.patch.object(auditoria, "_ligar") as ligar, mock.patch.object(auditoria.time, "sleep") as dormir, \
                mock.patch.object(auditoria.signal, "signal") as sinal:
            self.assertEqual(self._correr("esperar")[0], 0)
        ligar.assert_not_called()
        dormir.assert_called_once()
        self.assertEqual(sinal.call_args.args[0], auditoria.signal.SIGTERM)
        with self.assertRaises(SystemExit) as saida:
            sinal.call_args.args[1]()
        self.assertEqual(saida.exception.code, 0)

    def test_ver_as_sessoes_de_uma_chave_fica_na_cadeia_de_plataforma(self) -> None:
        self.assertEqual(self._correr("breakglass", "--actor", "SHA256:x", "--por", QUEM, "--motivo", MOTIVO)[0], 0)
        cursor = self.admin.cursor()
        cursor.execute("SELECT actor_id FROM platform.audit_log WHERE tenant_id IS NULL AND action = 'audit.read' "
                       "AND entity_id = %s", (MOTIVO,))
        self.assertEqual([linha[0] for linha in cursor.fetchall()], [QUEM])
        self.admin.rollback()

    def test_a_verificacao_nocturna_nao_escreve(self) -> None:
        self.assertEqual(self._correr("verificar", "--tenant", self.a)[0], 0)
        self.assertEqual(self._registos(self.a), [])


if __name__ == "__main__":
    unittest.main()
