"""A medicao `templates-da-loja` (KAM-550) contra a base: o mesmo texto que corre em `staging`, com o Pod trocado pelo Node daqui.

A Meta e a volta instalada sao as partes simuladas. A leitura abre um token cifrado como o do cofre, e so a resposta e
de papel; a volta chama aqui o `darAvisos` do lote, com
um `onboarding-web` que nao consegue mandar o SMS.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

sys.path.insert(0, str(node.RAIZ / "tools"))
from k3s_staging import templates_da_loja  # noqa: E402

VOLTA = """
const { darAvisos } = await import(raiz + '/services/onboarding-web/src/lote/documentos/avisos.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool(opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL, 'lote'));
for (let i = 0; i < 2; i++) await darAvisos(lote, async () => false);
await lote.end();
"""


#: O token de ensaio no ambiente, como no Pod da entrada, e uma Meta que so responde a quem o traz.
META = """
const { cifrarToken, kekParaCifrar } = await import(raiz + '/packages/core-ts/src/onboarding/cifra.ts');
const { REF_DA_KEK } = await import(raiz + '/packages/core-ts/src/onboarding/segredos.ts');
const { EnvSecretProvider: Env } = await import(raiz + '/packages/core-ts/src/secrets/index.ts');
const { randomBytes } = await import('node:crypto');
process.env.KAMBA_SECRET_KEK_TOKEN_CLIENTE = 'ensaio:' + randomBytes(32).toString('base64');
const doAmbiente = new Env({ ambiente: 'staging', env: process.env });
const kek = kekParaCifrar((await doAmbiente.versions(REF_DA_KEK))[0], await doAmbiente.get(REF_DA_KEK));
if (pedido.com_token) process.env.KAMBA_SECRET_META_CLIENT_TOKEN__STAGING = cifrarToken(kek.chave, kek.kid, pedido.canais[0].tenant_id, 'de-ensaio');
globalThis.fetch = async (url, init) => init.headers.authorization === 'Bearer de-ensaio' && new URL(url).pathname.endsWith('/w/message_templates')
  ? Response.json({ data: [] }) : Response.json({ error: { code: 190 } }, { status: 401 });
"""


class Falhou(Exception):
    pass


class TestTemplatesDaLoja(ComBase):
    def setUp(self) -> None:
        super().setUp()
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if shutil.which("node") else ("127.0.0.1", "5432")
        url = "postgresql://{}:{}@{}:{}/" + BASE_DESCARTAVEL
        remendo = mock.patch.dict(os.environ, {"KAMBA_LOTE_DB_URL": url.format("kamba_batch", os.environ["KAMBA_SECRET_DB_BATCH_PASSWORD"], *onde)})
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

    def medir(self, com_token: bool = True, mudar=lambda pedido: pedido) -> None:
        def daqui(codigo: str, antes: str = "") -> str:
            leitura, _, resto = codigo.partition("const pedido = ")
            self.assertIn("process.stdin", leitura)
            return ("const texto = process.argv[1];\nconst pedido = " + resto).replace(
                "const raiz = process.cwd();", "const raiz = process.cwd() + '/../..';" + antes)

        def no_pod(servico: str, codigo: str, entrada: str):
            pedido = json.loads(entrada)
            if servico == "worker-canal-entrada":
                canais = [{"tenant_id": str(uuid.uuid4()), "token_ref": "meta_client_token/STAGING"}]
                r = self.no_node(daqui(codigo, META), json.dumps({**pedido, "canais": canais, "com_token": com_token}))
                self.assertEqual(r.returncode, 0, r.stderr[-800:])
                return r
            self.assertEqual(servico, "onboarding-lote")
            return self.no_node(daqui(codigo), json.dumps(mudar(pedido)))

        def esperar(condicao, _segundos):
            r = self.no_node("const raiz = process.cwd() + '/../..';\n" + VOLTA, "")
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            return condicao()

        def emitir(passo: str, ok: bool, **visto) -> None:
            self.passos.append((passo, ok))
            self.visto = visto

        espaco = {
            "json": json, "Falhou": Falhou, "TRACO": secrets.token_hex(4), "WABA": "w", "NODE_DOS_TEMPLATES": templates_da_loja.NODE,
            "NODE_DA_META_DOS_TEMPLATES": templates_da_loja.NODE_DA_META,
            "sql": self.sql, "um": lambda t: (self.sql(t) or [[""]])[0][0], "no_pod": no_pod, "esperar": esperar,
            "a_repor": contextlib.nullcontext, "emitir": emitir,
        }
        exec(templates_da_loja.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        espaco["medir_os_templates_da_loja"]()

    def ficaram(self) -> str:
        return self.sql("SELECT (SELECT count(*) FROM platform.tenants WHERE nome = 'Medicao KAM-550') + "
                        "(SELECT count(*) FROM platform.onboarding_case WHERE nome_negocio = 'Medicao KAM-550')")[0][0]

    def test_a_medicao_passa_e_nada_fica(self) -> None:
        self.medir()
        self.assertEqual(len(self.passos), 7)
        self.assertTrue(all(ok for _, ok in self.passos), self.passos)
        self.assertEqual(self.ficaram(), "0")

    def test_as_consultas_do_runbook_correm(self) -> None:
        texto = (node.RAIZ / "docs/runbooks/templates-da-loja.md").read_text(encoding="utf-8")
        consultas = [p.split("```")[0] for p in texto.split("```sql\n")[1:]]
        self.assertEqual(len(consultas), 1)
        self.sql(consultas[0])

    def test_reprova_sem_a_meta_e_com_a_mensagem_pedida_outra_vez(self) -> None:
        with self.assertRaisesRegex(Falhou, "leitura verdadeira"):
            self.medir(com_token=False)
        self.assertEqual(self.visto, {"erro": "sem_segredo"})

        def esquecida(pedido):
            """Uma Meta que perde o que lhe pediram: a mensagem ja pedida da-se por apagada, e a segunda loja pede-a."""
            for conta in pedido["contas"].values():
                conta["tem"] = [t for t in conta["tem"] if t["id"] == "1"]
            return pedido

        with self.assertRaisesRegex(Falhou, "pediu mais"):
            self.medir(mudar=esquecida)
        self.assertEqual(self.ficaram(), "0", "uma medicao que reprova tambem limpa")
