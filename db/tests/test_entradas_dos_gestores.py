"""Gate 8: quem entra, falha e sai da pagina dos gestores fica na auditoria, e a pagina so o escreve por uma porta (KAM-652)."""

from __future__ import annotations

import unittest
import uuid

import ligacao
import pg8000.dbapi
from tests.base import VIOLACAO_DE_CHECK, alembic_ok, sqlstate
from tests.test_leituras_dos_gestores import _ComCadeiaDePlataforma, _ligar_da_pagina

REGISTAR = "SELECT platform.gestao_entrada_registar(%s, %s, %s)"


class TestEntradasDosGestores(_ComCadeiaDePlataforma):
    def setUp(self) -> None:
        super().setUp()
        self.pessoa = f"ensaio-{uuid.uuid4().hex[:12]}"
        self._actores += [self.pessoa, "(desconhecida)"]
        self.sessao = uuid.uuid4().hex
        self.conexao = _ligar_da_pagina(self)
        self._limpar()
        self.addCleanup(self._limpar)

    def _limpar(self) -> None:
        admin = ligacao.ligar("admin")
        admin.cursor().execute("DELETE FROM platform.gestao_entradas")
        admin.cursor().execute("DELETE FROM platform.gestao_leituras WHERE pessoa = %s", (self.pessoa,))
        admin.commit()
        admin.close()

    def _registar(self, facto: str | None, pessoa: str | None, sessao: str | None) -> bool:
        c = self.conexao.cursor()
        c.execute(REGISTAR, (facto, pessoa, sessao))
        escreveu = c.fetchone()[0]
        self.conexao.commit()
        return escreveu

    def _encadear(self) -> int:
        lote = self.ligar("batch")
        c = lote.cursor()
        c.execute("SELECT platform.gestao_leituras_encadear()")
        lote.commit()
        return c.fetchone()[0]

    def test_entrar_falhar_e_sair_chegam_a_auditoria_uma_vez_e_por_ordem(self) -> None:
        self._registar("entrou", self.pessoa, self.sessao)
        c = self.conexao.cursor()
        c.execute("SELECT platform.gestao_leitura_abrir(%s, 'nomes', %s)", (self.pessoa, self.sessao))
        self.conexao.commit()
        self._registar("falhou", self.pessoa, None)
        for _ in range(3):
            self._registar("falhou", None, None)
        self._registar("saiu", self.pessoa, self.sessao)
        self.assertEqual((self._encadear(), self._encadear()), (5, 0))
        linhas = self.consultar(
            "SELECT actor_type, action, actor_id, entity_id FROM platform.audit_log WHERE tenant_id IS NULL "
            "AND (actor_id = %s OR (actor_id = '(desconhecida)' AND entity_id = 'gestao/falhou/3')) ORDER BY id DESC LIMIT 5", (self.pessoa,))
        self.assertEqual([tuple(l) for l in reversed(linhas)], [
            ("staff", "breakglass.action", self.pessoa, f"gestao/entrou/{self.sessao}"),
            ("staff", "breakglass.action", self.pessoa, f"gestao/nomes/{self.sessao}"),
            ("staff", "breakglass.action", self.pessoa, "gestao/falhou"),
            ("staff", "breakglass.action", "(desconhecida)", "gestao/falhou/3"),
            ("staff", "breakglass.action", self.pessoa, f"gestao/saiu/{self.sessao}")])

    def test_sem_saber_quem_so_se_escreve_uma_falha(self) -> None:
        for facto, pessoa, sessao in (("entrou", None, self.sessao), ("entrou", self.pessoa, None), ("saiu", None, None),
                                      ("outro", self.pessoa, self.sessao), ("falhou", "Com Maiusculas", None), ("entrou", self.pessoa, "x")):
            with self.subTest(facto=facto, pessoa=pessoa):
                with self.assertRaises(pg8000.dbapi.Error) as erro:
                    self._registar(facto, pessoa, sessao)
                self.conexao.rollback()
                self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)

    def test_so_as_falhas_sem_pessoa_tem_tecto(self) -> None:
        self.assertEqual([self._registar("falhou", None, None) for _ in range(22)], [True] * 20 + [False] * 2)
        self.assertTrue(self._registar("entrou", self.pessoa, self.sessao))
        # Quem nao tem chave nao apaga a falha de quem a tem.
        self.assertTrue(self._registar("falhou", self.pessoa, None))
        admin = ligacao.ligar("admin")
        self.addCleanup(admin.close)
        admin.cursor().execute("UPDATE platform.gestao_entradas SET feita_at = now() - interval '61 seconds'")
        admin.commit()
        self.assertTrue(self._registar("falhou", None, None))


class TestDescidaDasEntradas(_ComCadeiaDePlataforma):
    def test_desce_e_o_lote_continua_a_passar_as_leituras(self) -> None:
        pessoa = f"ensaio-{uuid.uuid4().hex[:12]}"
        self._actores.append(pessoa)
        conexao = _ligar_da_pagina(self)
        conexao.cursor().execute("SELECT platform.gestao_leitura_abrir(%s, 'nomes', %s)", (pessoa, uuid.uuid4().hex))
        conexao.commit()
        alembic_ok("downgrade", "0224")
        try:
            lote = self.ligar("batch")
            c = lote.cursor()
            c.execute("SELECT platform.gestao_leituras_encadear(), to_regclass('platform.gestao_entradas')")
            self.assertEqual(tuple(c.fetchone()), (1, None))
            lote.commit()
        finally:
            alembic_ok("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
