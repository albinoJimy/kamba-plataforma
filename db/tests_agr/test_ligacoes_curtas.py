"""As ligacoes curtas do AGR contra o PostgreSQL (KAM-617): a mesma ligacao serve duas lojas, e nada passa.

O duplo do `services/agr/tests/test_ligacoes_curtas.py` prova o emprestimo. So a base diz que o `app.tenant_id` de uma
loja morre com a transaccao dela, tambem depois de um erro a meio, e que a sessao e mesmo a mesma.
"""

from __future__ import annotations

from tests_agr.base import ComAgr

# O `tests_agr.base` poe o `services/agr/src` no caminho, e por isso vem antes.
from kamba_agr import conversa, ligacao as ligacoes  # noqa: E402
from kamba_agr.tls import orcamento  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402

SESSAO = "SELECT pg_backend_pid(), application_name FROM pg_stat_activity WHERE pid = pg_backend_pid()"


class TestDuasLojasNaMesmaLigacao(ComAgr):
    def setUp(self) -> None:
        super().setUp()
        self.uma, self.outra = self.criar_conversa().tenant_id, self.criar_conversa().tenant_id
        for loja, nome in ((self.uma, "Kero"), (self.outra, "Casa Bela")):
            self.semente.execute("UPDATE platform.tenants SET nome = %s WHERE id = %s", (nome, loja))
        self.largar()
        self.addCleanup(self.largar)

    def largar(self) -> None:
        while (guardada := ligacoes._tirar_guardada()) is not None:
            guardada.close()

    def ver(self, loja: str) -> tuple:
        """A sessao, o contexto antes de se dizer a loja, e o que a loja ve da `tenants`."""
        ligacao = ligacoes.ligar_para_leitura()
        try:
            cursor = ligacao.cursor()
            cursor.execute("SELECT coalesce(current_setting('app.tenant_id', true), '')")
            antes = cursor.fetchone()[0]
            cursor.execute("SELECT count(*) FROM platform.conversations")
            sem_contexto = cursor.fetchone()[0]
            ligacao.commit()
            with tenant_guard.tx(ligacao, loja) as cursor:
                cursor.execute(SESSAO)
                pid, nome = cursor.fetchone()
                cursor.execute("SELECT DISTINCT tenant_id::text FROM platform.conversations")
                lojas = [linha[0] for linha in cursor.fetchall()]
            return pid, nome, antes, sem_contexto, lojas, conversa.nome_da_loja_sincrono(ligacao, loja)
        finally:
            ligacao.close()

    def test_a_segunda_loja_nao_ve_a_primeira(self) -> None:
        primeira, segunda = self.ver(self.uma), self.ver(self.outra)
        self.assertEqual(primeira[0], segunda[0], "a sessao tinha de ser a mesma")
        self.assertEqual(primeira[1:], ("kamba-agr:curta", "", 0, [self.uma], "Kero"))
        self.assertEqual(segunda[1:], ("kamba-agr:curta", "", 0, [self.outra], "Casa Bela"))

    def test_depois_de_um_erro_a_meio_a_sessao_nao_se_reaproveita(self) -> None:
        pid = self.ver(self.uma)[0]
        ligacao = ligacoes.ligar_para_leitura()
        with self.assertRaises(Exception):
            with tenant_guard.tx(ligacao, self.uma) as cursor:
                cursor.execute("SELECT 1 / 0")
        # Mesmo sem a deitar fora: o erro desfez a transaccao, e o contexto foi com ela.
        self.assertEqual(self.contexto_de(ligacao), "")
        ligacao.close()
        depois = self.ver(self.outra)
        self.assertNotEqual(depois[0], pid)
        self.assertEqual(depois[2:], ("", 0, [self.outra], "Casa Bela"))

    def contexto_de(self, ligacao) -> str:
        cursor = ligacao.cursor()
        cursor.execute("SELECT coalesce(current_setting('app.tenant_id', true), '')")
        return cursor.fetchone()[0]

    def trancas(self) -> int:
        self.semente.execute("SELECT count(*) FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                             "WHERE l.locktype = 'advisory' AND a.application_name = %s", (ligacoes.NOME_DAS_CURTAS,))
        return self.semente.fetchone()[0]

    def test_a_tranca_do_envio_de_um_orcamento_nao_fica_na_guardada(self) -> None:
        """A unica curta com estado de sessao (`tls/orcamento.py`): uma guardada com a tranca calava os envios seguintes."""
        for falha in (False, True):
            with self.subTest(falha=falha):
                ligacao = ligacoes.ligar_para_accoes()
                pedido = "SELECT 1 / 0" if falha else "SELECT 1"
                try:
                    with orcamento._envio_exclusivo(ligacao, "00000000-0000-4000-8000-000000000617"):
                        self.assertEqual(self.trancas(), 1)
                        with tenant_guard.tx(ligacao, self.uma) as cursor:
                            cursor.execute(pedido)
                except Exception:
                    self.assertTrue(falha)
                finally:
                    ligacao.close()
                self.semente.execute("SELECT pg_sleep(0.1)")
                self.assertEqual((self.trancas(), len(ligacoes._GUARDADAS)), (0, 0 if falha else 1))

    def test_o_servidor_fecha_a_guardada_e_o_uso_seguinte_abre_outra(self) -> None:
        pid = self.ver(self.uma)[0]
        self.semente.execute("SELECT pg_terminate_backend(%s)", (pid,))
        self.semente.execute("SELECT pg_sleep(0.2)")
        depois = self.ver(self.outra)
        self.assertNotEqual(depois[0], pid)
        self.assertEqual(depois[4], [self.outra])
