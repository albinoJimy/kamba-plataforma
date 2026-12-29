"""A medicao `numero-da-loja` (KAM-541) contra a base: o mesmo texto que corre em `staging`, com o Pod trocado pelo Node daqui.

A leitura verdadeira da Meta e a unica parte simulada. A volta instalada e o `arrancar` do lote.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

sys.path.insert(0, str(node.RAIZ / "tools"))
from k3s_staging import numero_da_loja  # noqa: E402

VOLTA = """
const { arrancar, opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool(opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL, 'lote'));
const app = new pg.Pool(opcoesDoConjunto(process.env.ONBOARDING_APP_DB_URL, 'app'));
const calado = { info() {}, warn() {}, error() {} };
const { processo } = await arrancar({ lote, app, log: calado, inicioDaAmostragem: null,
  guia: { origem: 'https://onboarding.exemplo.test', credencial: 'ensaio-kam-541' } });
const r = await processo.guia.ciclo.correr();
await lote.end();
await app.end();
process.stdout.write('\\n' + JSON.stringify(r) + '\\n');
"""


class Falhou(Exception):
    pass


class ComLote(ComBase):
    """A base, o administrador e o Node daqui com o ambiente do lote."""

    base = BASE_DESCARTAVEL

    def setUp(self) -> None:
        super().setUp()
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if shutil.which("node") else ("127.0.0.1", "5432")
        url = "postgresql://{}:{}@{}:{}/" + self.base
        remendo = mock.patch.dict(os.environ, {
            "ONBOARDING_APP_DB_URL": url.format("kamba_app", os.environ["KAMBA_SECRET_DB_APP_PASSWORD"], *onde),
            "KAMBA_LOTE_DB_URL": url.format("kamba_batch", os.environ["KAMBA_SECRET_DB_BATCH_PASSWORD"], *onde),
            "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": base64.b64encode(secrets.token_bytes(32)).decode(),
        })
        remendo.start()
        self.addCleanup(remendo.stop)
        self.admin = self.ligar("admin")
        self.admin.autocommit = True
        self.passos: list[tuple[str, bool]] = []

    def sql(self, texto: str) -> list[list[str]]:
        """Como o `psql -qAt`: texto, `t` e `f`, e o nulo vazio."""
        cursor = self.admin.cursor()
        cursor.execute(texto)
        if not cursor.description:
            return []
        como = {True: "t", False: "f", None: ""}
        return [[como[v] if v is None or isinstance(v, bool) else str(v) for v in linha] for linha in cursor.fetchall()]

    def no_node(self, programa: str, entrada: str) -> mock.Mock:
        with tempfile.TemporaryDirectory() as pasta:
            return node.correr(["--input-type=module", "-e", programa, entrada], Path(pasta) / "saida")


class TestNumeroDaLoja(ComLote):
    def medir(self, forma: str = "+999 999 999 999", respostas=None) -> None:
        leitura, _, resto = numero_da_loja.NODE.partition("const pedido = ")
        self.assertIn("process.stdin", leitura)
        programa = ("const texto = process.argv[1];\nconst pedido = " + resto).replace(
            "const raiz = process.cwd();", "const raiz = process.cwd() + '/../..';")

        def no_pod(servico: str, _codigo: str, entrada: str):
            self.assertEqual(servico, "onboarding-lote")
            pedido = json.loads(entrada)
            if pedido["passo"] == "meta":
                return mock.Mock(stdout=json.dumps({"forma": forma} if forma else {"erro": "recusada_401"}), returncode=0)
            if respostas is not None and pedido["passo"] == "conferir":
                pedido["respostas"] = respostas(pedido["respostas"])
            r = self.no_node(programa, json.dumps(pedido))
            self.assertNotRegex(r.stdout + r.stderr, r"900\s?000\s?54")
            return r

        def esperar(condicao, _segundos):
            r = self.no_node("const raiz = process.cwd() + '/../..';\n" + VOLTA, "")
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            return condicao()

        espaco = {
            "json": json, "Falhou": Falhou, "TRACO": secrets.token_hex(4), "WABA": "w", "TELEFONE_ID": "1", "NODE_DO_NUMERO": "",
            "sql": self.sql, "um": lambda t: (self.sql(t) or [[""]])[0][0], "no_pod": no_pod, "esperar": esperar,
            "a_repor": contextlib.nullcontext, "emitir": lambda passo, ok, **_: self.passos.append((passo, ok)),
        }
        exec(numero_da_loja.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco["medir_o_numero_da_loja"]()

    def ficaram(self) -> str:
        return self.sql("SELECT (SELECT count(*) FROM platform.tenants WHERE nome = 'Medicao KAM-541') + "
                        "(SELECT count(*) FROM platform.onboarding_case WHERE nome_negocio = 'Medicao KAM-541')")[0][0]

    def test_a_medicao_passa_e_nada_fica(self) -> None:
        self.medir()
        self.assertEqual(len(self.passos), 5)
        self.assertTrue(all(ok for _, ok in self.passos), self.passos)
        self.assertEqual(self.ficaram(), "0")

    def test_a_consulta_do_runbook_corre(self) -> None:
        for guia in ("numero-por-confirmar.md", "activacao-parada.md", "sincronizacao-da-loja.md", "numero-por-registar.md", "cartao-da-loja-na-meta.md"):
            with self.subTest(guia=guia):
                texto = (node.RAIZ / "docs/runbooks" / guia).read_text(encoding="utf-8")
                self.sql(texto.split("```sql\n")[1].split("```")[0])

    def test_reprova_sem_a_meta_e_com_o_errado_por_prender(self) -> None:
        with self.assertRaises(Falhou):
            self.medir(forma="")
        with self.assertRaisesRegex(Falhou, "nao prendeu"):
            self.medir(respostas=lambda r: {k: "+244 900 000 541" for k in r})
        self.assertEqual(self.ficaram(), "0", "uma medicao que reprova tambem limpa")
