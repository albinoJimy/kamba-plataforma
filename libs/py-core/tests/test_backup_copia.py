"""O processo que tira a base do servidor (KAM-575), sem PostgreSQL nem pgBackRest.

    TestDevida      que copia esta em divida a cada hora
    TestGuardado    o que se le do `pgbackrest info`, com o destino em baixo incluido
    TestDestino     o que o processo aceita como destino, credencial e dados
    TestCopia       a fila, a perda, as repeticoes e o ensaio do restauro
    TestRepor       o que se exige de uma base reposta, e o que o `repor.py` passa ao pgBackRest
    TestProcesso    sem destino, a base deixa de entregar e os alertas tocam
    TestEntrega     o `archive_command`, corrido como o PostgreSQL o corre
    TestTunel       CONNECT e TLS, com mais octetos do que cabem numa ligacao

O que so se ve com os programas verdadeiros esta no `infra/backup/ensaio_da_copia.py`.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(RAIZ / "tools"), str(RAIZ / "infra/backup")]

import repor as comando  # noqa: E402
from kamba_core.backup import __main__ as processo  # noqa: E402
from kamba_core.backup import copia, reposicao, tunel  # noqa: E402
from kamba_core.backup import metricas as m  # noqa: E402
from kamba_core.backup.copia import Copia, Estado  # noqa: E402
from kamba_core.backup.reposicao import Reposta, argumentos, repor  # noqa: E402
from kamba_core.backup.repositorio import (  # noqa: E402
    CopiaFalhou,
    Guardado,
    ambiente_do_pgbackrest,
    copia_devida,
    executar,
    ler_guardado,
)

UTC = timezone.utc
#: Um domingo, uma hora depois da hora da copia.
DOMINGO = datetime(2026, 12, 27, 3, 0, tzinfo=UTC)
FONTE = {
    "KAMBA_ENV": "prod", "KAMBA_COPIA_ENDPOINT": "https://copia.exemplo", "KAMBA_COPIA_BUCKET": "b",
    "KAMBA_COPIA_REGIAO": "r", "KAMBA_DB_NAME": "kamba_platform", "KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE": "c",
    "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita": "id:chave",
}


def info(*copias: tuple[str, datetime], codigo: int = 0, linha: int = 1, **mais: object) -> str:
    return json.dumps([{
        "name": "kamba", "status": {"code": codigo},
        "backup": [
            {"label": f"{t}-{q:%d}-{linha}", "type": t, "timestamp": {"stop": int(q.timestamp())}, "info": {"size": 1000, "repository": {"size": 10}},
             "archive": {"start": f"{linha:08X}0000000000000002"}, **mais}
            for t, q in copias
        ],
        "archive": [{"id": "18-1", "max": f"{linha:08X}0000000000000005"}],
    }])


class TestDevida(unittest.TestCase):
    def test_o_ciclo(self) -> None:
        completa = DOMINGO
        for nome, guardado, agora, esperada in (
            ("nunca houve", Guardado(), DOMINGO, "full"),
            ("acabada de fazer", Guardado(completa, completa), DOMINGO + timedelta(hours=1), None),
            ("segunda, antes da hora", Guardado(completa, completa), DOMINGO + timedelta(hours=22), None),
            ("segunda, a hora", Guardado(completa, completa), DOMINGO + timedelta(hours=23), "diff"),
            ("domingo seguinte", Guardado(DOMINGO + timedelta(days=6), completa), DOMINGO + timedelta(days=7), "full"),
            ("a de domingo falhou, e e quarta", Guardado(DOMINGO + timedelta(days=2), completa - timedelta(days=7)),
             DOMINGO + timedelta(days=3), "full"),
        ):
            with self.subTest(nome):
                self.assertEqual(copia_devida(guardado, agora), esperada)

    def test_uma_perda_pede_uma_copia_ja(self) -> None:
        """Incremental: uma diferencial por cada perda expulsava as diarias e encurtava os 7 dias."""
        self.assertEqual(copia_devida(Guardado(DOMINGO, DOMINGO), DOMINGO + timedelta(hours=1), houve_perda=True), "incr")

    def test_uma_base_noutra_linha_temporal_pede_uma_completa(self) -> None:
        g, agora = Guardado(DOMINGO, DOMINGO, linha=1), DOMINGO + timedelta(hours=1)
        self.assertEqual([copia_devida(g, agora, linha=x) for x in (1, 2, None)], [None, "full", None])


class TestGuardado(unittest.TestCase):
    def test_a_ultima_e_a_ultima_completa(self) -> None:
        g = ler_guardado(info(("full", DOMINGO), ("diff", DOMINGO + timedelta(days=1))))
        self.assertEqual((g.completa, g.ultima, g.octetos), (DOMINGO, DOMINGO + timedelta(days=1), 1000))
        self.assertEqual((g.linha, g.segmento), (1, "000000010000000000000005"))

    def test_uma_copia_com_paginas_estragadas_nao_conta(self) -> None:
        self.assertEqual(ler_guardado(info(("full", DOMINGO), error=True)), Guardado())

    def test_ainda_sem_copias(self) -> None:
        self.assertEqual(ler_guardado(info(codigo=2)), Guardado())

    def test_o_destino_em_baixo_nao_e_nao_haver_copias(self) -> None:
        # O ultimo e o que ele escreve com a chave da cifra errada: os octetos que nao percebeu, a meio do JSON.
        for saida in (info(codigo=99), info(codigo=1), "[]", info(codigo=99).replace("full", "\x01\ufffd")):
            with self.subTest(saida), self.assertRaises(CopiaFalhou) as c:
                ler_guardado(saida)
            self.assertEqual(c.exception.texto, saida)


class TestDestino(unittest.TestCase):
    def test_o_pedido_leva_o_nome_do_fornecedor_e_vai_pelo_tunel(self) -> None:
        a = ambiente_do_pgbackrest(FONTE, anfitriao="copia.exemplo", porta=99)
        self.assertEqual(a["PGBACKREST_REPO1_S3_ENDPOINT"], "copia.exemplo")
        self.assertEqual(a["PGBACKREST_REPO1_STORAGE_HOST"], "http://127.0.0.1:99")
        self.assertEqual((a["PGBACKREST_REPO1_S3_KEY"], a["PGBACKREST_REPO1_S3_KEY_SECRET"]), ("id", "chave"))

    def test_a_credencial_de_leitura_ganha(self) -> None:
        fonte = {**FONTE, "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__leitura": "le:outra"}
        self.assertEqual(ambiente_do_pgbackrest(fonte, anfitriao="x", porta=1)["PGBACKREST_REPO1_S3_KEY"], "le")

    def test_com_destino_e_sem_uma_chave_recusa_pelo_nome(self) -> None:
        for nome in ("KAMBA_COPIA_BUCKET", "KAMBA_COPIA_REGIAO", "KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE",
                     "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita"):
            with self.subTest(nome), self.assertRaisesRegex(ValueError, nome):
                ambiente_do_pgbackrest({**FONTE, nome: ""}, anfitriao="x", porta=1)

    def test_uma_credencial_sem_a_forma_recusa_sem_a_mostrar(self) -> None:
        for valor in ("sem-separador", ":so-chave", "so-id:"):
            with self.subTest(valor), self.assertRaises(ValueError) as c:
                ambiente_do_pgbackrest(
                    {**FONTE, "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita": valor}, anfitriao="x", porta=1
                )
            self.assertNotIn(valor, str(c.exception))

    def test_o_endereco(self) -> None:
        self.assertEqual(tunel.ler_destino("https://a.b:9000", ambiente="prod"), tunel.Destino("a.b", 9000, True))
        self.assertEqual(tunel.ler_destino("http://a:1", ambiente="dev"), tunel.Destino("a", 1, False))
        for mau in ("http://a.b", "a.b", "https://a.b/caminho", "https://u:s@a.b", "ftp://a.b"):
            with self.subTest(mau), self.assertRaises(ValueError):
                tunel.ler_destino(mau, ambiente="prod")

    def test_sem_destino_nao_ha_ambiente(self) -> None:
        self.assertIsNone(processo.ligar_ao_destino({"KAMBA_ENV": "prod", "KAMBA_COPIA_ENDPOINT": " "}))

    def test_em_producao_sem_referencia_da_apd_nada_sai(self) -> None:
        for mais in ({}, {"KAMBA_DATA_CLASS": "synthetic"}, {"KAMBA_COPIA_APD_REF": ""}, {"KAMBA_COPIA_APD_REF": "pendente"}):
            with self.subTest(mais), self.assertRaises(PermissionError):
                processo.ligar_ao_destino({**FONTE, **mais})
        self.assertIsNotNone(processo.ligar_ao_destino({**FONTE, "KAMBA_COPIA_APD_REF": "APD/2026/0001"}))
        self.assertIsNotNone(processo.ligar_ao_destino({**FONTE, "KAMBA_ENV": "dev", "KAMBA_DATA_CLASS": "synthetic"}))

    def test_repor_sem_poder_diz_porque(self) -> None:
        for ambiente, razao in (({"KAMBA_ENV": "prod"}, "nao ha destino"), (FONTE, "nao podem sair")):
            erro = io.StringIO()
            with self.subTest(razao), mock.patch.dict(os.environ, ambiente, clear=True), redirect_stderr(erro):
                self.assertEqual(comando.main(["--para", "/nao/existe"]), 2)
                self.assertIn(razao, erro.getvalue())

    def test_a_batida_diz_a_linha_temporal_feche_ou_nao_um_segmento(self) -> None:
        for saida in ("0000000A|", "0000000A|0/5000000"):
            with self.subTest(saida), mock.patch.object(copia, "executar", return_value=f"{saida}\n"):
                self.assertEqual(copia.batida({}, "b")(), 10)

    def test_segmentos_por_entregar_travam_o_restauro(self) -> None:
        """Visto num cluster: a base e a copia paradas ao mesmo tempo deixavam o ultimo segmento na fila, calado."""
        with tempfile.TemporaryDirectory() as t, mock.patch.object(comando, "FILA", Path(t)):
            (Path(t) / "000000010000000000000001").touch()
            for mais, razao in (((), "1 segmentos na fila"), (("--sem-a-fila",), "nao ha destino")):
                erro = io.StringIO()
                with self.subTest(mais), mock.patch.dict(os.environ, {"KAMBA_ENV": "prod"}, clear=True), redirect_stderr(erro):
                    self.assertEqual(comando.main(["--para", "/nao/existe", *mais]), 2)
                    self.assertIn(razao, erro.getvalue())

    def test_o_que_a_base_nao_entregou_ou_se_perdeu_tambem_trava(self) -> None:
        with tempfile.TemporaryDirectory() as t, mock.patch.object(comando, "FILA", Path(t) / "fila"):
            base, estado = Path(t) / "base", Path(t) / "estado.json"
            self.assertIsNone(comando.so_neste_servidor(base))
            estado.write_text('{"perda": "2026-12-27T03:00:00+00:00"}')
            self.assertIn("perderam-se", comando.so_neste_servidor(base))
            estado.write_text('{"abandonada": "2026-12-27T03:00:00+00:00"}')
            self.assertIsNone(comando.so_neste_servidor(base), "e o restauro que o resolve")
            (Path(t) / "perdido").touch()
            self.assertIn("perderam-se", comando.so_neste_servidor(base))
            prontos = base / "pg_wal/archive_status"
            prontos.mkdir(parents=True)
            (prontos / "000000010000000000000007.ready").touch()
            self.assertIn("1 segmentos que nao chegou", comando.so_neste_servidor(base))

    def test_sem_a_fila_guarda_a_ao_lado(self) -> None:
        """Os segmentos de outra base ficavam a frente dos da reposta, e o destino recusava-os sempre."""
        with tempfile.TemporaryDirectory() as t, mock.patch.object(comando, "FILA", Path(t) / "fila"), mock.patch.object(
            comando, "ligar_ao_destino", return_value={}
        ), mock.patch.object(comando, "conferente"), mock.patch.object(comando, "repor", return_value=Reposta(1.0, 1.0, None)):
            comando.FILA.mkdir()
            (comando.FILA / "000000010000000000000001").touch()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(comando.main(["--para", f"{t}/base", "--sem-a-fila"]), 0)
            self.assertEqual(list(comando.FILA.iterdir()), [])
            [ao_lado] = Path(t).glob("fila.antes-*")
            self.assertEqual(len(list(ao_lado.iterdir())), 1)

    def test_uma_hora_sem_fuso_recusa(self) -> None:
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            comando.main(["--para", "/x", "--ate", "2026-12-29T10:00:00"])


class TestExecutar(unittest.TestCase):
    def test_o_texto_da_falha_vai_na_excepcao_e_nao_na_mensagem(self) -> None:
        with self.assertRaises(CopiaFalhou) as c:
            executar("passo", ["sh", "-c", "printf 'onde \\377'; exit 3"], os.environ, 10)
        self.assertEqual(str(c.exception), "passo: saiu com 3")
        self.assertEqual(c.exception.texto, "onde \ufffd")

    def test_o_prazo_mata_o_programa(self) -> None:
        with self.assertRaisesRegex(CopiaFalhou, "passou de"):
            executar("passo", ["sleep", "60"], os.environ, 0.2)


class TestCopia(unittest.TestCase):
    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pasta = Path(t.name)
        self.agora = DOMINGO + timedelta(hours=1)
        self.pedidos: list[str] = []
        self.falha: str | None = None
        self.info = info(("full", DOMINGO))
        self.aconteceu: list[str] = []
        self.reposta = lambda: Reposta(10.0, 5.0, (self.agora - timedelta(minutes=1)).isoformat(), {"a.b": 1})
        self.metricas = m.MetricasDeBackup()
        self.linha = 1
        disco = mock.patch("shutil.disk_usage", return_value=mock.Mock(used=6600, free=3400))
        self.disco = disco.start()
        self.addCleanup(disco.stop)
        (self.pasta / "pg_wal").mkdir()
        self.copia = self._nova()
        self.copia.bater()

    def _nova(self) -> Copia:
        return Copia(
            entrega=self.pasta / "arquivo", descartavel=self.pasta / "descartavel", correr=self._correr,
            bater=lambda: self.linha, pg_wal=self.pasta / "pg_wal", restaurar=lambda _p: self.reposta(), metricas=self.metricas,
            registar=lambda o_que, _e: self.aconteceu.append(o_que), agora=lambda: self.agora,
        )

    def _correr(self, args: list[str], _prazo: float) -> str:
        self.pedidos.append(" ".join(a for a in args if a != "--output=json"))
        if self.falha and self.falha in args:
            raise CopiaFalhou("falhou")
        if "backup" in args:
            self.info = info(("full", self.agora), linha=self.linha)
        return self.info if "info" in args else ""

    def _segmento(self, nome: str) -> Path:
        s = self.pasta / "arquivo/fila" / nome
        s.write_bytes(b"x" * 100)
        os.utime(s, (self.agora.timestamp(),) * 2)
        return s

    def _feito(self) -> None:
        self.copia._estado.escrever("restauro", self.agora)

    def test_a_fila_vai_por_ordem_e_para_no_primeiro_que_falha(self) -> None:
        for n in ("02", "01", ".03"):
            self._segmento(n)
        self.assertEqual(self.copia.despachar(), 2)
        self.assertEqual([p.rsplit("/", 1)[1] for p in self.pedidos], ["01", "02"])
        self._segmento("04"), self._segmento("05")
        self.falha = "archive-push"
        with self.assertRaises(CopiaFalhou):
            self.copia.despachar()
        self.assertTrue((self.pasta / "arquivo/fila/04").exists())
        self.assertEqual(len(self.pedidos), 3)

    def test_a_idade_conta_se_desde_o_segmento_e_sobrevive_a_um_reinicio(self) -> None:
        self._segmento("01")
        self.copia.despachar()
        self.agora += timedelta(minutes=7)
        self._nova().medir()
        texto = self.metricas.exposicao()
        self.assertIn("backup_wal_idade_segundos 420", texto)
        self.assertIn("backup_copia_idade_segundos +Inf", texto)

    def test_so_aceita_segmentos_depois_de_o_destino_responder(self) -> None:
        self.falha = "stanza-create"
        with self.assertRaises(CopiaFalhou):
            self.copia.preparar()
        self.assertFalse((self.pasta / "arquivo/ligado").exists())
        self.falha = None
        self.copia.preparar()
        self.assertTrue((self.pasta / "arquivo/ligado").exists())

    def test_o_que_se_fechou_sem_ligado_conta_como_perda(self) -> None:
        self._feito()
        self.copia.preparar()
        self.assertEqual(self.copia.trabalhar(), "incr")
        self.copia.preparar()
        self.assertIsNone(self.copia.trabalhar(), "um reinicio com o `ligado` posto nao perdeu nada")

    def test_enquanto_a_perda_nao_se_salda_a_idade_do_arquivo_conta_dela(self) -> None:
        self._feito()
        self.copia.preparar()
        self.agora += timedelta(minutes=10)
        self._segmento("01")
        self.copia.despachar()
        self.copia.medir()
        self.assertIn("backup_wal_idade_segundos 600", self.metricas.exposicao())
        self.copia.trabalhar()
        self.copia.medir()
        self.assertIn("backup_wal_idade_segundos 0", self.metricas.exposicao())

    def test_uma_base_reposta_manda_a_historia_e_faz_logo_uma_completa(self) -> None:
        self._feito()
        (self.pasta / "pg_wal/00000002.history").write_text("1\t0/5000000\tx\n")
        self._segmento("000000020000000000000005")
        self.copia.despachar()
        self.copia.despachar()
        self.assertEqual([p.rsplit("/", 1)[1] for p in self.pedidos], ["00000002.history", "000000020000000000000005"])
        self.linha = 2
        self.copia.bater()
        self.assertEqual([self.copia.trabalhar() for _ in range(3)], ["full", "restauro", None])

    def test_uma_linha_temporal_abandonada_nao_copia_e_avisa(self) -> None:
        """Voltar a base antiga depois de a reposta copiar: um restauro segue a outra, e nao trazia o que se escrevesse."""
        self._feito()
        self.linha = 2
        self.copia.bater()
        self.assertEqual(self.copia.trabalhar(), "full")
        self.linha = 1
        self.info = info(("full", self.agora), linha=1)  # O destino ainda so mostra a 1: conta o estado.
        self.copia = self._nova()
        self.copia.bater()
        with self.assertRaisesRegex(CopiaFalhou, "linha temporal 1 e ja houve a 2"):
            self.copia.trabalhar()
        self.agora += timedelta(minutes=9)
        self.copia._estado.escrever("arquivado", self.agora)  # Os segmentos continuam a sair.
        self.copia.medir()
        self.assertIn("backup_wal_idade_segundos 540", self.metricas.exposicao())
        self.linha = 3
        self.copia.bater()
        self.assertEqual(self.copia.trabalhar(), "full")

    def test_uma_perda_faz_uma_copia_e_so_a_copia_a_salda(self) -> None:
        self._feito()
        marca = self.pasta / "arquivo/perdido"
        marca.touch()
        self.falha = "backup"
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.assertFalse(marca.exists())
        self.falha = None
        self.copia = self._nova()
        self.assertEqual(self.copia.trabalhar(), "incr")
        self.assertIsNone(self.copia.trabalhar())
        marca.touch()
        self.assertEqual(self.copia.trabalhar(), "incr", "uma perda logo a seguir nao espera")

    def test_uma_copia_falhada_repete_se_ao_fim_de_quinze_minutos(self) -> None:
        self._feito()
        self.agora += timedelta(days=1)
        self.falha = "backup"
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.falha = None
        self.assertIsNone(self.copia.trabalhar())
        self.agora += timedelta(minutes=15)
        self.assertEqual(self.copia.trabalhar(), "diff")

    def test_um_destino_que_nao_deixa_expirar_nao_desfaz_a_copia(self) -> None:
        self.info, self.falha = info(codigo=2), "expire"
        self.assertEqual(self.copia.trabalhar(), "full")
        self.assertEqual(self.aconteceu, ["copia_feita", "expirar_recusado"])

    def test_o_destino_em_baixo_guarda_as_idades_que_havia(self) -> None:
        self._feito()
        self.copia.trabalhar()
        self.info = info(codigo=99)
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.agora += timedelta(hours=2)
        self.copia.medir()
        self.assertIn("backup_completa_idade_segundos 10800", self.metricas.exposicao())
        self.assertNotIn("backup", self.pedidos)

    def _resultados(self) -> list[str]:
        return [json.loads(p.read_text())["desfecho"] for p in sorted((self.pasta / "arquivo/restauros").iterdir())]

    def test_o_restauro_corre_de_trinta_em_trinta_dias_e_guarda_o_resultado(self) -> None:
        self.assertEqual(self.copia.trabalhar(), "restauro")
        self.assertIsNone(self.copia.trabalhar())
        self.agora += timedelta(days=30)
        self.info = info(("full", self.agora))
        self.assertEqual(self.copia.trabalhar(), "restauro")
        self.assertEqual(self._resultados(), ["ok", "ok"])
        self.assertIn('desfecho_total{desfecho="ok"} 2', self.metricas.exposicao())

    def test_um_restauro_velho_de_mais_falha_e_repete_se_no_dia_seguinte(self) -> None:
        self.reposta = lambda: Reposta(1.0, 1.0, (self.agora - timedelta(minutes=6)).isoformat())
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.assertIsNone(self.copia.trabalhar())
        self.agora += timedelta(days=1)
        self.info = info(("full", self.agora))
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.assertEqual(self._resultados(), ["falhado", "falhado"])
        self.copia.medir()
        self.assertIn("backup_restauro_idade_segundos +Inf", self.metricas.exposicao())

    def test_so_trabalha_depois_de_saber_a_linha_temporal(self) -> None:
        self.copia = self._nova()
        self.copia.preparar()
        self.pedidos.clear()
        parar = mock.Mock(is_set=mock.Mock(side_effect=[False, False, True]))
        parar.wait.side_effect = lambda _s: self.copia.bater()
        self.copia.trabalhar_ate(parar)
        self.assertEqual([c.args[0] for c in parar.wait.call_args_list], [5.0, 60.0])
        self.assertEqual(self.pedidos[0], "info")

    def test_sem_transaccoes_conta_a_hora_da_copia(self) -> None:
        """Uma base parada, ensaiada logo a seguir a uma copia: o registo nao diz hora nenhuma."""
        self.reposta = lambda: Reposta(1.0, 1.0, None)
        self.info = info(("full", self.agora - timedelta(minutes=2)))
        self.assertEqual(self.copia.trabalhar(), "restauro")
        self.agora += timedelta(days=30)
        self.info = info(("full", self.agora - timedelta(minutes=6)))
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.assertEqual(self._resultados(), ["ok", "falhado"])

    def test_sem_espaco_o_restauro_e_inconclusivo(self) -> None:
        """A copia tem 1000 octetos. Num disco de 10 000 deixam-se 2000 livres, que e onde a entrega deita fora."""
        self.disco.return_value = mock.Mock(used=6800, free=3200)
        with self.assertRaises(CopiaFalhou):
            self.copia.trabalhar()
        self.assertEqual(self._resultados(), ["inconclusivo"])

    def test_o_ensaio_nao_deixa_a_base_reposta_no_disco(self) -> None:
        def reposta() -> Reposta:
            (self.pasta / "descartavel/base").mkdir()
            return Reposta(1.0, 1.0, self.agora.isoformat())

        self.reposta = reposta
        self.assertEqual(self.copia.trabalhar(), "restauro")
        self.assertEqual(list((self.pasta / "descartavel").iterdir()), [])

    def test_um_estado_estragado_poe_tudo_em_divida(self) -> None:
        f = self.pasta / "estado.json"
        f.write_text("{mal")
        self.assertIsNone(Estado(f).ler("restauro"))

    def test_nao_repoe_por_cima_de_nada(self) -> None:
        (self.pasta / "x").touch()
        with self.assertRaisesRegex(CopiaFalhou, "nao esta vazia"):
            repor(self.pasta, correr=self._correr, ambiente={})
        self.assertEqual(self.pedidos, [])

    def test_voltar_a_um_instante_pede_o_fuso(self) -> None:
        with self.assertRaises(ValueError):
            argumentos(self.pasta, datetime(2026, 12, 29, 10))  # noqa: DTZ001 - e o que se recusa
        self.assertIn("--target=2026-12-27 03:00:00+00:00", argumentos(self.pasta, DOMINGO))


class TestRepor(unittest.TestCase):
    """O que o `repor` exige do que o PostgreSQL deixou. O servidor e um que so escreve a historia e o registo."""

    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pasta = Path(t.name) / "base"
        self.historia, self.registo = "1\t0/6000000\tno recovery target\n", "last completed transaction was at log time 2026-12-27 03:00:00+00 x"
        self.pedidos: list[list[str]] = []

    def _correr(self, args: list[str], _prazo: float) -> str:
        self.pedidos.append(args)
        if "restore" in args:
            (self.pasta / "postgresql.auto.conf").write_text("restore_command = 'x'\narchive_mode = off\nwork_mem = '4MB'\n")
        return info(("full", DOMINGO))

    @contextmanager
    def _servidor(self, pasta: Path, _ambiente: object) -> Iterator[Path]:
        (pasta / "pg_wal").mkdir()
        (pasta / "pg_wal/00000002.history").write_text(self.historia)
        registo = pasta.parent / "registo"
        registo.write_text(self.registo)
        yield registo

    def _repor(self, **mais: object) -> Reposta:
        with mock.patch.object(reposicao, "servidor", self._servidor):
            return repor(self.pasta, correr=self._correr, ambiente={}, **mais)

    def test_chega_ao_fim_e_tira_o_que_era_da_recuperacao(self) -> None:
        r = self._repor(conferir=lambda: {"a.b": 1})
        self.assertEqual((r.ate, r.linhas), ("2026-12-27 03:00:00+00", {"a.b": 1}))
        self.assertEqual((self.pasta / "postgresql.auto.conf").read_text(), "work_mem = '4MB'\n")

    def _com_uma_base(self) -> None:
        self.pasta.mkdir()
        (self.pasta / "PG_VERSION").write_text("18")

    def _ao_lado(self) -> list[Path]:
        return [p for p in self.pasta.parent.glob("base.antes-*") if (p / "PG_VERSION").exists()]

    def test_a_base_que_la_estava_fica_ao_lado(self) -> None:
        """Num servidor novo, a instalacao cria uma base vazia antes de se repor a verdadeira."""
        self._com_uma_base()
        self._repor(por_de_lado=True)
        self.assertEqual(len(self._ao_lado()), 1)
        self.assertFalse((self.pasta / "PG_VERSION").exists())

    def test_uma_base_que_corre_ou_sem_copia_no_destino_fica_onde_esta(self) -> None:
        self._com_uma_base()
        (self.pasta / "postmaster.pid").touch()
        with self.assertRaisesRegex(CopiaFalhou, "ainda corre"):
            self._repor(por_de_lado=True)
        (self.pasta / "postmaster.pid").unlink()
        with self.assertRaisesRegex(CopiaFalhou, "nenhuma copia"), mock.patch.object(
            reposicao, "ler_guardado", return_value=Guardado()
        ):
            self._repor(por_de_lado=True)
        self.assertTrue((self.pasta / "PG_VERSION").exists())
        self.assertEqual(self._ao_lado(), [])

    def test_sem_espaco_para_as_duas_a_base_fica_onde_esta(self) -> None:
        self._com_uma_base()
        with mock.patch.object(reposicao.shutil, "disk_usage", return_value=mock.Mock(free=1299)), self.assertRaisesRegex(
            CopiaFalhou, "nao ha espaco"
        ):
            self._repor(por_de_lado=True)
        self.assertEqual(self._ao_lado(), [])

    def test_a_linha_pedida_leva_uma_copia_dela(self) -> None:
        saida = json.loads(info(("full", DOMINGO)))
        saida[0]["backup"] += json.loads(info(("full", DOMINGO + timedelta(days=1)), linha=2))[0]["backup"]
        with mock.patch(f"{__name__}.info", return_value=json.dumps(saida)):
            r = self._repor(linha=1)
            self.assertIn("--target-timeline=1", self.pedidos[-1])
            self.assertIn(f"--set=full-{DOMINGO:%d}-1", self.pedidos[-1])
            self.assertEqual(r.linha, 1)
            with self.assertRaisesRegex(CopiaFalhou, "copia que sirva"):
                self._repor(linha=1, ate=DOMINGO - timedelta(hours=1), por_de_lado=True)
        self.assertTrue(any(self.pasta.iterdir()))

    def test_um_instante_que_o_arquivo_nao_tem_diz_isso(self) -> None:
        falso = self.pasta.parent / "bin"
        falso.mkdir()
        for nome, corpo in (("postgres", "echo 'FATAL:  recovery ended before configured recovery target was reached'; exit 1"),
                            ("pg_isready", "sleep 0.2; exit 2")):
            (falso / nome).write_text(f"#!/bin/sh\n{corpo}\n")
            (falso / nome).chmod(0o755)
        caminho = {"PATH": f"{falso}:{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, caminho), self.assertRaisesRegex(CopiaFalhou, "nao chega ao instante"):
            with reposicao.servidor(self.pasta, caminho):
                self.fail("abriu")

    def test_parar_antes_do_ultimo_segmento_falha(self) -> None:
        # O ultimo e o 5: parar no comeco dele, ou numa linha temporal anterior, e nao o ter lido.
        for historia in ("1\t0/5000000\tx\n", "1\t0/3000100\tx\n"):
            with self.subTest(historia):
                self.historia = historia
                with self.assertRaisesRegex(CopiaFalhou, "antes do ultimo segmento"):
                    self._repor()
                shutil.rmtree(self.pasta)
        with self.assertRaisesRegex(CopiaFalhou, "antes do ultimo"), mock.patch.object(
            reposicao, "ler_guardado", return_value=Guardado(segmento="000000020000000000000001")
        ):
            self._repor()

    def test_um_segmento_que_nao_se_le_falha(self) -> None:
        """As duas formas, vistas com os programas: o pgBackRest recusa-o, ou entrega-o estragado sem se queixar."""
        bom = self.registo
        for linha in (
            "P00  ERROR: [042]: raised from local-1",
            "UTC [123] LOG:  incorrect resource manager data checksum in record at 0/325BCD0",
            "UTC [123] LOG:  record with incorrect prev-link 0/365F958 at 0/33D1CD8",
        ):
            with self.subTest(linha):
                self.registo = f"{bom}\n2026-12-27 {linha}"
                with self.assertRaisesRegex(CopiaFalhou, "nao se conseguiu ler"):
                    self._repor()
                shutil.rmtree(self.pasta)

    def test_voltar_a_um_instante_nao_exige_o_fim(self) -> None:
        self.historia = "1\t0/3000100\tx\n"
        self._repor(ate=DOMINGO)
        self.assertEqual([a[-1] for a in self.pedidos], ["info", "restore"])
        self.assertIn(f"--target={DOMINGO.isoformat(sep=' ')}", self.pedidos[-1])

    def test_o_que_o_conferente_recusa_falha(self) -> None:
        def recusar() -> dict[str, int]:
            raise CopiaFalhou("cadeia")

        with self.assertRaisesRegex(CopiaFalhou, "cadeia"):
            self._repor(conferir=recusar)

    def test_o_comando_leva_as_horas_ao_pgbackrest(self) -> None:
        with (
            mock.patch.object(comando, "repor", return_value=Reposta(1.0, 1.0, None)) as chamada,
            mock.patch.object(comando, "ligar_ao_destino", return_value={}),
            mock.patch.object(comando, "conferente"), redirect_stdout(io.StringIO()),
        ):
            quando = "2026-12-27T04:00:00+01:00"
            self.assertEqual(comando.main(["--para", "/x", "--ate", quando, "--destino-em", quando]), 0)
        mais = chamada.call_args.kwargs
        self.assertEqual(mais["ate"], DOMINGO)
        # Provado com o pgBackRest 2.60: com o numero do repositorio no nome, ou sem o repositorio, ele recusa.
        self.assertEqual(
            mais["ambiente"], {"PGBACKREST_REPO": "1", "PGBACKREST_REPO_TARGET_TIME": "2026-12-27 04:00:00+01:00"}
        )


class TestProcesso(unittest.TestCase):
    def test_sem_destino_tira_o_ligado_e_as_idades_sao_infinitas(self) -> None:
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "ligado").touch()
            medido: list[str] = []

            def servir(_porta: int, _anfitriao: str, medir: Callable[[], None]) -> mock.Mock:
                medir()
                medido.append(m.METRICAS.exposicao())
                os.kill(os.getpid(), signal.SIGTERM)
                return mock.Mock()

            antes = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
            self.addCleanup(lambda: [signal.signal(s, f) for s, f in antes.items()])
            self.addCleanup(m.METRICAS.repor)
            with (
                mock.patch.object(processo, "ENTREGA", Path(t)), mock.patch.object(processo, "_servir", servir),
                mock.patch.object(processo, "instalar"), mock.patch.dict(os.environ, {"KAMBA_ENV": "prod"}, clear=True),
            ):
                self.assertEqual(processo.main(), 0)
            self.assertFalse((Path(t) / "ligado").exists())
        self.assertIn("backup_wal_idade_segundos +Inf", medido[0])


class TestEntrega(unittest.TestCase):
    GUIAO = RAIZ / "infra/backup/entregar-ao-pgbackrest.sh"

    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.pasta = Path(t.name)
        (self.pasta / "fila").mkdir()
        (self.pasta / "0001").write_bytes(b"s" * 4096)

    def _correr(self, **mais: str) -> int:
        return subprocess.run(
            ["sh", str(self.GUIAO), "--stanza=kamba", "archive-push", str(self.pasta / "0001")], check=False,
            env={"PATH": os.environ["PATH"], "KAMBA_COPIA_ENTREGA": str(self.pasta), "KAMBA_COPIA_LIVRE_MIN_PCT": "0", **mais},
        ).returncode

    def _estado(self) -> tuple[list[str], bool]:
        return sorted(p.name for p in (self.pasta / "fila").iterdir()), (self.pasta / "perdido").exists()

    def test_sem_destino_nao_guarda_nada_e_a_base_segue(self) -> None:
        self.assertEqual((self._correr(), self._estado()), (0, ([], False)))

    def test_pousa_o_segmento_inteiro(self) -> None:
        (self.pasta / "ligado").touch()
        self.assertEqual((self._correr(), self._estado()), (0, (["0001"], False)))
        self.assertEqual((self.pasta / "fila/0001").read_bytes(), b"s" * 4096)

    def test_a_hora_do_segmento_e_a_da_ultima_escrita_e_nao_a_da_entrega(self) -> None:
        (self.pasta / "ligado").touch()
        os.utime(self.pasta / "0001", (1_000_000, 1_000_000))
        self._correr()
        self.assertEqual((self.pasta / "fila/0001").stat().st_mtime, 1_000_000)

    def test_com_a_fila_cheia_ou_o_disco_a_acabar_deita_fora_e_marca(self) -> None:
        (self.pasta / "ligado").touch()
        for mais in ({"KAMBA_COPIA_FILA_MAX_KIB": "0"}, {"KAMBA_COPIA_LIVRE_MIN_PCT": "101"}):
            with self.subTest(mais):
                (self.pasta / "perdido").unlink(missing_ok=True)
                self.assertEqual((self._correr(**mais), self._estado()), (0, ([], True)))

    def test_sem_conseguir_pousar_a_base_guarda_o_segmento(self) -> None:
        (self.pasta / "ligado").touch()
        (self.pasta / "0001").unlink()
        self.assertNotEqual(self._correr(), 0)
        self.assertEqual(self._estado(), ([], False))


class TestTunel(unittest.TestCase):
    """Um fornecedor em TLS atras de um proxy: o que chega e o que volta sao os mesmos octetos."""

    def setUp(self) -> None:
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.cert, chave = f"{t.name}/c.pem", f"{t.name}/k.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=copia.exemplo",
             "-addext", "subjectAltName=DNS:copia.exemplo", "-keyout", chave, "-out", self.cert],
            check=True, capture_output=True,
        )
        self.contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.contexto.load_cert_chain(self.cert, chave)
        self.escuta = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.escuta.close)
        self.linha = b""
        self.estado = b"200"
        threading.Thread(target=self._proxy_e_fornecedor, daemon=True).start()

    def _proxy_e_fornecedor(self) -> None:
        """Le o CONNECT; depois recebe 8 octetos com o tamanho, o corpo, e devolve o corpo e o resumo dele."""
        s, _ = self.escuta.accept()
        while not self.linha.endswith(b"\r\n\r\n"):
            self.linha += s.recv(1)
        s.sendall(b"HTTP/1.1 " + self.estado + b" x\r\n\r\n")
        if self.estado != b"200":
            s.close()
            return
        try:
            with self.contexto.wrap_socket(s, server_side=True) as t:
                dados = self._ler(t, int.from_bytes(self._ler(t, 8), "big"))
                t.sendall(hashlib.sha256(dados).digest() + dados)
        except OSError:
            pass  # O cliente recusou o certificado.

    @staticmethod
    def _ler(s: socket.socket, quantos: int) -> bytes:
        partes, falta = [], quantos
        while falta:
            p = s.recv(min(falta, 1 << 16))
            if not p:
                raise ConnectionError("acabou antes")
            partes.append(p)
            falta -= len(p)
        return b"".join(partes)

    def _ligar(self, contexto: ssl.SSLContext) -> socket.socket:
        t = tunel.Tunel(
            tunel.Destino("copia.exemplo", 443, True), f"http://127.0.0.1:{self.escuta.getsockname()[1]}", contexto
        )
        self.addCleanup(t.fechar)
        s = socket.create_connection(("127.0.0.1", t.porta), 20)
        self.addCleanup(s.close)
        return s

    def test_vai_e_volta_inteiro(self) -> None:
        dados = os.urandom(8 << 20)
        s = self._ligar(ssl.create_default_context(cafile=self.cert))
        s.sendall(len(dados).to_bytes(8, "big") + dados)
        volta = self._ler(s, len(dados) + 32)
        self.assertEqual(volta, hashlib.sha256(dados).digest() + dados)
        self.assertTrue(self.linha.startswith(b"CONNECT copia.exemplo:443 HTTP/1.1\r\n"))

    def test_um_certificado_que_nao_se_conhece_fecha(self) -> None:
        self.assertEqual(self._ligar(ssl.create_default_context()).recv(1), b"")

    def test_um_proxy_que_recusa_fecha(self) -> None:
        self.estado = b"403"
        self.assertEqual(self._ligar(ssl.create_default_context(cafile=self.cert)).recv(1), b"")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
