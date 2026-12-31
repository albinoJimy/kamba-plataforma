"""KAM-617: o `close()` de uma ligacao curta guarda-a para o uso seguinte, e nada passa de um para o outro."""

from __future__ import annotations

import gc
import os
import threading
import unittest
from unittest import mock

from kamba_agr import ligacao as modulo
from kamba_agr.ligacao import VAR_BASE, VAR_SENHA, LigacaoDevolvida
from kamba_core import tenant_guard

LOJA, OUTRA = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
CURTAS = (
    modulo.ligar_para_leitura, modulo.ligar_para_llm, modulo.ligar_para_eventos, modulo.ligar_para_accoes,
    modulo.ligar_para_saida, modulo.ligar_para_mensagens, modulo.ligar_para_o_estado_da_venda,
)


class Cursor:
    def __init__(self, dona: "Real") -> None:
        self.dona = dona

    def execute(self, sql: str, valores: tuple = ()) -> None:
        self.dona.pedidos.append((sql, valores))
        self.dona._in_transaction = True
        if sql == "PARTE":
            raise OSError("a tomada caiu a meio")

    def fetchone(self) -> tuple:
        return (1,)

    def close(self) -> None:
        pass


class Real:
    """O que se usa de uma ligacao do `pg8000`."""

    def __init__(self) -> None:
        self.autocommit = True
        self._in_transaction = False
        self.pedidos: list = []
        self.fechada = 0
        self.morta = False

    def cursor(self) -> Cursor:
        return Cursor(self)

    def commit(self) -> None:
        self._in_transaction = False

    rollback = commit

    def close(self) -> None:
        self.fechada += 1


class TestCurtas(unittest.TestCase):
    def setUp(self) -> None:
        self.abertas: list[Real] = []

        def ligar(**_opcoes):
            self.abertas.append(Real())
            return self.abertas[-1]

        for remendo in (
            mock.patch.dict(os.environ, {VAR_SENHA: "senha-de-ensaio", VAR_BASE: "kamba_ensaio"}),
            mock.patch.object(modulo, "_GUARDADAS", []),
            mock.patch.object(modulo, "_VAGAS", threading.BoundedSemaphore(4)),
            mock.patch.object(modulo, "ESPERA_POR_VAGA_S", 0.01),
            mock.patch.object(modulo, "morreu_parada", lambda l: getattr(l, "morta", False)),
            mock.patch("pg8000.dbapi.connect", side_effect=ligar),
        ):
            remendo.start()
            self.addCleanup(remendo.stop)

    def usar(self, abrir=modulo.ligar_para_leitura, loja: str = LOJA, sql: str = "SELECT 1") -> None:
        ligacao = abrir()
        try:
            with tenant_guard.tx(ligacao, loja) as cursor:
                cursor.execute(sql)
        finally:
            ligacao.close()

    def test_os_sete_usos_de_um_turno_abrem_uma_so(self) -> None:
        for abrir in CURTAS:
            self.usar(abrir)
        self.assertEqual(len(self.abertas), 1)
        self.assertFalse(self.abertas[0].autocommit)

    def test_cada_uso_diz_a_sua_loja_antes_de_ler(self) -> None:
        self.usar(loja=LOJA)
        self.usar(loja=OUTRA)
        contexto = tenant_guard.SQL_DEFINIR_CONTEXTO
        self.assertEqual(
            self.abertas[0].pedidos, [(contexto, (LOJA,)), ("SELECT 1", ()), (contexto, (OUTRA,)), ("SELECT 1", ())]
        )

    def test_a_que_falhou_a_meio_fecha_se_e_nao_se_guarda(self) -> None:
        with self.assertRaises(OSError):
            self.usar(sql="PARTE")
        self.assertEqual(self.abertas[0].fechada, 1)
        self.usar()
        self.assertEqual(len(self.abertas), 2)

    def test_com_uma_transaccao_aberta_fecha_se(self) -> None:
        ligacao = modulo.ligar_para_leitura()
        ligacao.cursor().execute("SELECT 1")
        ligacao.close()
        self.assertEqual((self.abertas[0].fechada, modulo._GUARDADAS), (1, []))

    def test_a_que_morreu_nao_se_guarda_nem_se_empresta(self) -> None:
        ligacao = modulo.ligar_para_leitura()
        self.abertas[0].morta = True
        ligacao.close()
        self.assertEqual((self.abertas[0].fechada, modulo._GUARDADAS), (1, []))
        self.usar()
        self.abertas[1].morta = True
        self.usar()
        self.assertEqual((self.abertas[1].fechada, len(self.abertas)), (1, 3))

    def test_dois_ao_mesmo_tempo_nunca_tem_a_mesma(self) -> None:
        self.usar()
        uma, outra = modulo.ligar_para_leitura(), modulo.ligar_para_saida()
        self.assertIsNot(uma._ligacao, outra._ligacao)

    def test_depois_de_devolvida_nao_serve_e_fechar_outra_vez_nao_mexe_na_de_outro(self) -> None:
        primeira = modulo.ligar_para_leitura()
        primeira.close()
        segunda = modulo.ligar_para_saida()
        primeira.close()
        self.assertEqual(modulo._GUARDADAS, [])
        self.assertIs(segunda._ligacao, self.abertas[0])
        for usar in (lambda: primeira.cursor(), lambda: primeira.commit(), primeira.rollback):
            with self.assertRaises(LigacaoDevolvida):
                usar()

    def test_so_se_guardam_tantas_e_as_outras_fecham_se(self) -> None:
        juntas = [modulo.ligar_para_leitura() for _ in range(modulo.CURTAS_GUARDADAS + 1)]
        for ligacao in juntas:
            ligacao.close()
        self.assertEqual(len(modulo._GUARDADAS), modulo.CURTAS_GUARDADAS)
        self.assertEqual(sum(r.fechada for r in self.abertas), 1)

    def test_as_guardadas_nao_tiram_o_lugar_a_quem_precisa(self) -> None:
        juntas = [modulo.ligar_para_leitura() for _ in range(3)]
        for ligacao in juntas:
            ligacao.close()
        outras = [modulo.ligar_para_handoff() for _ in range(4)]
        self.assertEqual((len(outras), modulo._GUARDADAS), (4, []))
        with self.assertRaises(modulo.SemVagaDeLigacao):
            modulo.ligar_para_handoff()

    def test_a_que_se_perde_sem_close_devolve_a_vaga(self) -> None:
        for _ in range(6):
            modulo.ligar_para_leitura()
            self.abertas.clear()
            gc.collect()

    def test_so_as_curtas_se_partilham(self) -> None:
        self.usar()
        for abrir in (modulo.ligar_para_tranca, modulo.ligar_para_tools, modulo.ligar_para_concierge):
            self.assertIsInstance(abrir(), Real)
        self.assertEqual(len(self.abertas), 4)

    def test_com_outro_ambiente_nao_se_usa_a_do_processo(self) -> None:
        self.usar()
        self.assertIsInstance(modulo.ligar_para_leitura(dict(os.environ)), Real)


if __name__ == "__main__":
    unittest.main()
