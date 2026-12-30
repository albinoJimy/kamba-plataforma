"""Os ficheiros das fotografias que os donos tiraram (KAM-606): o SQL do `lote/fotografias.ts`, como `kamba_batch`."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from tests import factories
from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

VOLTA = """
const raiz = process.cwd() + '/../..';
const { apagarFotografias, FOTOGRAFIAS_POR_APAGAR } = await import(raiz + '/services/onboarding-web/src/lote/fotografias.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool(opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL, 'lote'));
const apagados = [], ditos = [];
const log = { info: (c) => ditos.push(c.outcome), error: (c) => ditos.push(c.outcome) };
const { avariada, regravada, todas } = JSON.parse(process.env.ENSAIO_606);
const sto = { delete: async (ctx, ref) => {
  if (ref.key === avariada) throw new Error('em baixo');
  if (ref.key === regravada) await lote.query("UPDATE platform.offer_terms SET foto_por_apagar_at = clock_timestamp() WHERE $1 = ANY (fotos_retiradas)", [ref.key]);
  apagados.push([ctx.tenantId, ref.key]);
} };
await apagarFotografias(lote, () => sto, log, todas);
await FOTOGRAFIAS_POR_APAGAR.ler(lote, log);
await lote.end();
process.stdout.write('\\n' + JSON.stringify({ apagados, ditos, serie: FOTOGRAFIAS_POR_APAGAR.exposicao().trim().split('\\n').at(-1) }));
"""


class TestFotografiasTiradas(ComBase):
    def setUp(self) -> None:
        super().setUp()
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if shutil.which("node") else ("127.0.0.1", "5432")
        url = "postgresql://kamba_batch:{}@{}:{}/{}".format(os.environ["KAMBA_SECRET_DB_BATCH_PASSWORD"], *onde, BASE_DESCARTAVEL)
        admin = self.ligar("admin")
        admin.autocommit = True
        self.cursor = admin.cursor()
        self.lojas = [factories.tenant(self.cursor) for _ in range(3)]
        self.fotos = [f"t/{loja}/produto/2026/12/{uuid.uuid4()}" for loja in self.lojas]
        for horas, (loja, foto) in enumerate(zip(self.lojas, self.fotos), start=1):
            self.cursor.execute(
                "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, fotos_retiradas, "
                "foto_por_apagar_at, deleted_at) VALUES (%s, 'camisa', 'Camisa', 'fixo', 500000, 'rascunho', ARRAY[%s], "
                "now() - make_interval(hours => %s), CASE WHEN %s THEN now() END)", (loja, foto, horas, horas == 1))
        self.url = url

    def tearDown(self) -> None:
        self.cursor.execute("DELETE FROM platform.offer_terms WHERE tenant_id = ANY(%s::uuid[])", (self.lojas,))
        super().tearDown()

    def volta(self, avariada: str | None = None, regravada: str | None = None, todas: bool = False) -> dict:
        ambiente = {"KAMBA_LOTE_DB_URL": self.url, "ENSAIO_606": json.dumps({"avariada": avariada, "regravada": regravada, "todas": todas})}
        with mock.patch.dict(os.environ, ambiente), tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", VOLTA], Path(pasta) / "saida")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout.splitlines()[-1])

    def por_apagar(self) -> list[str]:
        self.cursor.execute("SELECT tenant_id::text FROM platform.offer_terms WHERE foto_por_apagar_at IS NOT NULL "
                            "AND tenant_id = ANY(%s::uuid[])", (self.lojas,))
        return sorted(loja for (loja,) in self.cursor.fetchall())

    def test_apaga_as_de_todas_as_lojas_e_a_que_falha_fica_para_a_volta_seguinte(self) -> None:
        a, b, c = zip(map(str, self.lojas), self.fotos)
        dita = self.volta(avariada=c[1])
        # A mais antiga primeiro; a do produto apagado tambem sai; a avariada nao para as outras.
        self.assertEqual(dita["apagados"], [list(b), list(a)])
        self.assertEqual(sorted(dita["ditos"]), ["fotografia_apagada", "fotografia_apagada", "fotografia_por_apagar"])
        self.assertEqual(self.por_apagar(), [c[0]])
        self.assertAlmostEqual(float(dita["serie"].split()[-1]), 3 * 3600, delta=120)
        dita = self.volta()
        self.assertEqual((dita["apagados"], self.por_apagar()), ([list(c)], []))
        self.assertEqual(dita["serie"], "foto_retirada_por_apagar_age_seconds 0")
        self.assertEqual(self.volta()["apagados"], [])

    def test_a_volta_do_dia_apaga_tambem_as_que_ninguem_marcou(self) -> None:
        """O botao antigo gravou o ficheiro outra vez, e o COM nao chegou a saber."""
        self.cursor.execute("UPDATE platform.offer_terms SET foto_por_apagar_at = NULL WHERE tenant_id = %s", (self.lojas[0],))
        self.assertNotIn(self.fotos[0], [chave for _, chave in self.volta()["apagados"]])
        dita = self.volta(todas=True)
        self.assertEqual(sorted(chave for _, chave in dita["apagados"]), sorted(self.fotos))
        self.assertEqual((dita["ditos"], self.por_apagar()), ([], []))

    def test_uma_que_o_botao_antigo_regravou_a_meio_continua_por_apagar(self) -> None:
        self.volta(regravada=self.fotos[1])
        self.assertEqual(self.por_apagar(), [str(self.lojas[1])])
