"""A leitura dos meses seguintes contra a base (KAM-582): o SQL do `lote/particoes.ts`, como `kamba_batch`."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import ligacao
import particoes
from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

LEITURA = """
const raiz = process.cwd() + '/../..';
const { ParticoesDaBase } = await import(raiz + '/services/onboarding-web/src/lote/particoes.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool(opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL, 'lote'));
const metrica = new ParticoesDaBase();
await metrica.ler(lote, { error: (c) => process.stderr.write(JSON.stringify(c)) });
await lote.end();
process.stdout.write('\\n' + metrica.exposicao());
"""
ENSAIOS = ("ensaio_582_data", "ensaio_582_sem_fim", "ensaio_582_semanas", "ensaio_582_lista")


class TestParticoesDaBase(ComBase):
    def setUp(self) -> None:
        super().setUp()
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if shutil.which("node") else ("127.0.0.1", "5432")
        url = "postgresql://kamba_batch:{}@{}:{}/{}".format(os.environ["KAMBA_SECRET_DB_BATCH_PASSWORD"], *onde, BASE_DESCARTAVEL)
        remendo = mock.patch.dict(os.environ, {"KAMBA_LOTE_DB_URL": url})
        remendo.start()
        self.addCleanup(remendo.stop)
        self.admin = self.ligar("admin")
        self.admin.autocommit = True
        self.cursor = self.admin.cursor()
        self.cursor.execute("SELECT (now() AT TIME ZONE 'UTC')::date")
        self.hoje = self.cursor.fetchone()[0]
        self.meses = particoes.meses_seguintes(self.hoje)
        self.largar_tudo()
        self.gestor = particoes.GestorDeParticoes(lambda: ligacao.ligar("migrator"))

    def tearDown(self) -> None:
        self.largar_tudo()
        super().tearDown()

    def largar_tudo(self) -> None:
        for nome in ENSAIOS:
            self.cursor.execute(f"DROP TABLE IF EXISTS platform.{nome}")
        for tabela, (esquema, *_) in particoes.ALVOS.items():
            for mes in self.meses:
                self.cursor.execute(f"DROP TABLE IF EXISTS {esquema}.{particoes.nome_da_particao(tabela, mes)}")

    def series(self) -> dict[str, str]:
        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", LEITURA], Path(pasta) / "saida")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return dict(linha.rsplit(" ", 1) for linha in r.stdout.splitlines() if linha.startswith("base_"))

    def meses_de(self, series: dict[str, str], tabela: str) -> str:
        return "".join(series[f'base_particao_existe{{tabela="{tabela}",mes="{m}"}}'] for m in ("corrente", "seguinte", "segundo"))

    def test_conta_os_meses_que_ha_e_ve_o_que_falta(self) -> None:
        antes = self.series()
        for tabela in particoes.ALVOS:
            self.assertEqual(self.meses_de(antes, tabela)[1:], "00", tabela)
        self.assertEqual(particoes.criar_as_seguintes(self.gestor, self.hoje), [])
        self.cursor.execute("DROP TABLE dat." + particoes.nome_da_particao("dat.llm_call_log", self.meses[0]))
        depois = self.series()
        self.assertEqual(self.meses_de(depois, "platform.events_log")[1:], "11")
        self.assertEqual(self.meses_de(depois, "dat.llm_call_log")[1:], "01")

    def test_uma_tabela_partida_nova_entra_sozinha(self) -> None:
        """Criterio 4. Uma por datas, com um limite sem fim; uma as semanas, com um buraco; e uma que nao tem meses."""
        seguinte, segundo = self.meses
        depois = particoes.meses_seguintes(segundo, 1)[0]
        for sql in (
            "CREATE TABLE platform.ensaio_582_data (dia date NOT NULL) PARTITION BY RANGE (dia)",
            f"CREATE TABLE platform.ensaio_582_data_a PARTITION OF platform.ensaio_582_data FOR VALUES FROM (MINVALUE) TO ('{segundo}')",
            "CREATE TABLE platform.ensaio_582_semanas (quando timestamptz NOT NULL) PARTITION BY RANGE (quando)",
            "CREATE TABLE platform.ensaio_582_semanas_a PARTITION OF platform.ensaio_582_semanas "
            f"FOR VALUES FROM ('{seguinte} 00:00Z') TO ('{seguinte.replace(day=8)} 00:00Z')",
            "CREATE TABLE platform.ensaio_582_semanas_b PARTITION OF platform.ensaio_582_semanas "
            f"FOR VALUES FROM ('{seguinte.replace(day=8)} 00:00Z') TO ('{segundo} 00:00Z')",
            "CREATE TABLE platform.ensaio_582_semanas_c PARTITION OF platform.ensaio_582_semanas "
            f"FOR VALUES FROM ('{segundo.replace(day=2)} 00:00Z') TO ('{depois} 00:00Z')",
            "CREATE TABLE platform.ensaio_582_sem_fim (dia date NOT NULL) PARTITION BY RANGE (dia)",
            f"CREATE TABLE platform.ensaio_582_sem_fim_a PARTITION OF platform.ensaio_582_sem_fim FOR VALUES FROM ('{segundo}') TO ('infinity')",
            "CREATE TABLE platform.ensaio_582_lista (tipo text) PARTITION BY LIST (tipo)",
        ):
            self.cursor.execute(sql)
        series = self.series()
        self.assertEqual(self.meses_de(series, "platform.ensaio_582_data"), "110")
        self.assertEqual(self.meses_de(series, "platform.ensaio_582_semanas"), "010")
        self.assertEqual(self.meses_de(series, "platform.ensaio_582_sem_fim"), "001")
        self.assertEqual([s for s in series if "ensaio_582_lista" in s], [])
        self.assertEqual(series['base_particao_omissao_bytes{tabela="platform.ensaio_582_data"}'], "0", "sem particao por omissao")

    def test_diz_que_a_particao_por_omissao_recebeu_linhas(self) -> None:
        """Criterio 3."""
        self.cursor.execute("CREATE TABLE platform.ensaio_582_data (dia date NOT NULL) PARTITION BY RANGE (dia)")
        self.cursor.execute("CREATE TABLE platform.ensaio_582_data_o PARTITION OF platform.ensaio_582_data DEFAULT")
        nome = 'base_particao_omissao_bytes{tabela="platform.ensaio_582_data"}'
        self.assertEqual(self.series()[nome], "0")
        self.cursor.execute("INSERT INTO platform.ensaio_582_data VALUES ('2020-01-01')")
        self.assertGreater(int(self.series()[nome]), 0)
