"""O comando da linha de validacao contra a base (KAM-274, criterio 4).

O que so a base prova: que o `kamba_batch` escreve a linha `pendente` sem nenhum
dos cinco campos que uma `autorizado` exige, que a auditoria vai na mesma
transaccao, e que o `--retirar` so apaga o que o comando escreveu. As travas e os
argumentos provam-se sem base, em `libs/py-core/tests/test_destinos_validacao.py`.

Nada confirma: a transaccao e do ensaio e desfaz-se, porque o `audit_log` e
*append-only* e uma linha confirmada ficava para as descidas das outras classes.
"""

from __future__ import annotations

import sys
import unittest
import uuid
from pathlib import Path

_NUCLEO = str(Path(__file__).resolve().parents[2] / "libs" / "py-core" / "src")
if _NUCLEO not in sys.path:
    sys.path.insert(0, _NUCLEO)

from kamba_core.destinos import linha_de_validacao as comando

from tests import factories
from tests.base import ComBase

FORNECEDOR = "fornecedor_de_teste"


class LigacaoDeEnsaio:
    """A ligacao do comando, com o papel dele, dentro da transaccao do ensaio."""

    autocommit = False

    def __init__(self, conexao, papel: str = comando.PAPEL) -> None:
        self.conexao, self.papel = conexao, papel

    def _executar(self, *instrucoes: str) -> None:
        cursor = self.conexao.cursor()
        for instrucao in instrucoes:
            cursor.execute(instrucao)

    def cursor(self):
        self._executar("SAVEPOINT comando", f"SET ROLE {self.papel}")
        return self.conexao.cursor()

    def commit(self) -> None:
        self._executar("RESET ROLE", "RELEASE SAVEPOINT comando")

    def rollback(self) -> None:
        self._executar("ROLLBACK TO SAVEPOINT comando", "RELEASE SAVEPOINT comando", "RESET ROLE")

    def close(self) -> None:
        pass


class TestALinhaDeValidacao(ComBase):
    SEMEAR = (
        "INSERT INTO platform.tenant_destinations "
        "(tenant_id, provider, country, purpose, status, retencao_zero, sem_treino) "
        f"VALUES (%s::uuid, '{FORNECEDOR}', 'US', %s, 'pendente', false, false)"
    )

    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("admin")
        self.cursor = self.conexao.cursor()
        # So nesta transaccao: as lojas que outra classe tenha deixado confirmadas
        # faziam a segunda trava recusar por razao alheia ao ensaio.
        self.cursor.execute("SET LOCAL session_replication_role = replica")
        self.cursor.execute("DELETE FROM platform.tenants")
        self.cursor.execute("SET LOCAL session_replication_role = origin")
        self.loja = factories.tenant(self.cursor)
        self.pedido = comando.Pedido(self.loja, FORNECEDOR, "US", False, False)

    def executar(self, pedido=None, retirar: bool = False, papel: str = comando.PAPEL) -> str:
        return comando.executar(
            lambda: LigacaoDeEnsaio(self.conexao, papel), pedido or self.pedido, retirar
        )

    def linhas(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT tenant_id::text, provider, country, purpose, status, apd_ref, contrato_ref, "
            "retencao_zero, sem_treino, autorizado_em "
            "FROM platform.tenant_destinations WHERE provider = %s",
            (FORNECEDOR,),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def auditadas(self) -> int:
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s::uuid "
            "AND actor_type = 'system' AND actor_id = %s AND action = 'batch.run' "
            "AND entity = 'tenant_destinations'",
            (self.loja, comando.ACTOR),
        )
        return self.cursor.fetchone()[0]

    def test_o_lote_escreve_a_linha_pendente_e_a_auditoria(self) -> None:
        self.assertEqual(self.executar(), comando.ESCRITA)
        self.assertEqual(
            self.linhas(),
            [(self.loja, FORNECEDOR, "US", "classificacao_de_catalogo", "pendente",
              None, None, False, False, None)],
        )
        self.assertEqual(self.auditadas(), 1)
        self.assertEqual(self.executar(), comando.JA_ESTAVA)
        self.assertEqual((len(self.linhas()), self.auditadas()), (1, 1))

    def test_a_aplicacao_nao_corre_o_comando(self) -> None:
        with self.assertRaises(Exception):
            self.executar(papel="kamba_app")
        self.assertEqual((self.linhas(), self.auditadas()), ([], 0))

    def test_sem_auditoria_nao_ha_linha(self) -> None:
        self.cursor.execute(
            "REVOKE EXECUTE ON FUNCTION platform.audit_append"
            "(uuid, text, text, text, text, text, text, bytea) FROM kamba_batch"
        )
        with self.assertRaises(Exception):
            self.executar()
        self.assertEqual(self.linhas(), [])

    def outra_loja(self, estado: str) -> None:
        """Outra loja, em `estado`. O `ativo` pede os *gates* todos: aqui so interessa o que o comando le."""
        outra = factories.tenant(self.cursor)
        self.cursor.execute("SET LOCAL session_replication_role = 'replica'")
        self.cursor.execute("UPDATE platform.tenants SET estado = %s WHERE id = %s", (estado, outra))
        self.cursor.execute("SET LOCAL session_replication_role = 'origin'")

    def test_com_outra_loja_aberta_na_base_recusa(self) -> None:
        for estado in ("ativo", "restrito", "suspenso"):
            with self.subTest(estado):
                self.cursor.execute("SAVEPOINT s")
                self.outra_loja(estado)
                with self.assertRaises(comando.Recusa) as apanhada:
                    self.executar()
                self.assertEqual(apanhada.exception.codigo, "outra_loja")
                self.assertEqual((self.linhas(), self.auditadas()), ([], 0))
                self.cursor.execute("ROLLBACK TO SAVEPOINT s")

    def test_as_que_as_medicoes_deixam_por_abrir_ou_encerradas_nao_contam(self) -> None:
        # KAM-614: em `staging` ha dez por abrir.
        for estado in ("onboarding", "encerrado"):
            self.outra_loja(estado)
        self.assertEqual(self.executar(), comando.ESCRITA)
        self.assertEqual([linha[0] for linha in self.linhas()], [self.loja])

    def test_retirar_apaga_a_linha_e_audita_a_segunda_vez_nada_faz(self) -> None:
        self.executar()
        self.assertEqual(self.executar(retirar=True), comando.RETIRADA)
        self.assertEqual((self.linhas(), self.auditadas()), ([], 2))
        self.assertEqual(self.executar(retirar=True), comando.NADA_A_RETIRAR)
        self.assertEqual(self.auditadas(), 2)

    def test_retirar_nao_apaga_a_linha_de_um_procedimento(self) -> None:
        self.cursor.execute(
            "INSERT INTO platform.tenant_destinations "
            "(tenant_id, provider, country, purpose, apd_ref, status, retencao_zero, sem_treino) "
            "VALUES (%s::uuid, %s, 'US', 'classificacao_de_catalogo', %s, 'pendente', false, false)",
            (self.loja, FORNECEDOR, f"ensaio/{uuid.uuid4().hex[:8]}"),
        )
        with self.assertRaises(comando.Recusa):
            self.executar(retirar=True)
        self.assertEqual((len(self.linhas()), self.auditadas()), (1, 0))

    def test_a_pendente_que_o_comando_nao_escreveu_nao_se_toca(self) -> None:
        """A de um procedimento por submeter tem a mesma forma: distingue-a a auditoria."""
        # A loja ja teve uma linha do comando, retirada, e a auditoria dela ficou.
        self.executar()
        self.executar(retirar=True)
        self.cursor.execute(self.SEMEAR, (self.loja, "classificacao_de_catalogo"))
        # E esta tem auditoria, de outro actor.
        self.cursor.execute(
            "SELECT platform.audit_append(d.tenant_id, 'system', 'outro:actor', 'batch.run', "
            "'tenant_destinations', d.id::text, NULL, sha256('x'::bytea)) "
            "FROM platform.tenant_destinations d WHERE d.provider = %s",
            (FORNECEDOR,),
        )
        self.cursor.fetchall()
        for retirar in (False, True):
            with self.subTest(retirar=retirar), self.assertRaises(comando.Recusa):
                self.executar(retirar=retirar)
        self.assertEqual((len(self.linhas()), self.auditadas()), (1, 2))

    def test_so_ve_a_loja_e_a_finalidade_dele(self) -> None:
        outra = factories.tenant(self.cursor)
        for loja, finalidade in (
            (self.loja, "conversa"),
            (None, "classificacao_de_catalogo"),
            (outra, "classificacao_de_catalogo"),
        ):
            self.cursor.execute(self.SEMEAR, (loja, finalidade))
        # Com a auditoria que a linha certa teria, para so o `WHERE` as separar.
        self.cursor.execute(
            "SELECT platform.audit_append(d.tenant_id, 'system', %s, 'batch.run', "
            "'tenant_destinations', d.id::text, NULL, sha256('x'::bytea)) "
            "FROM platform.tenant_destinations d WHERE d.provider = %s",
            (comando.ACTOR, FORNECEDOR),
        )
        self.cursor.fetchall()
        self.assertEqual(self.executar(retirar=True), comando.NADA_A_RETIRAR)
        self.assertEqual(len(self.linhas()), 3)
        self.cursor.execute("SET LOCAL session_replication_role = replica")
        self.cursor.execute("DELETE FROM platform.tenants WHERE id = %s::uuid", (outra,))
        self.cursor.execute("SET LOCAL session_replication_role = origin")
        self.assertEqual(self.executar(), comando.ESCRITA)
        self.assertEqual(self.executar(retirar=True), comando.RETIRADA)
        self.assertEqual(len(self.linhas()), 3)

    def test_a_linha_so_autoriza_com_a_excepcao(self) -> None:
        """A forma A por inteiro: a linha que o comando escreve, lida como a porta a le."""
        from kamba_core.destinos import ExcepcaoDeValidacao, avaliar_destino
        from kamba_core.destinos.consultas import SQL_DESTINOS
        from kamba_core.destinos.dbapi import _linhas

        self.executar()
        factories.contexto(self.cursor, self.loja)
        self.cursor.execute("SET LOCAL ROLE kamba_app")
        self.cursor.execute(
            SQL_DESTINOS, (self.loja, FORNECEDOR, "classificacao_de_catalogo")
        )
        lidas = _linhas(self.cursor)
        self.cursor.execute("RESET ROLE")
        pedido = (lidas, FORNECEDOR, "classificacao_de_catalogo")
        self.assertFalse(avaliar_destino(*pedido).autorizado)
        self.assertTrue(
            avaliar_destino(*pedido, ExcepcaoDeValidacao(FORNECEDOR)).autorizado
        )


if __name__ == "__main__":
    unittest.main()
