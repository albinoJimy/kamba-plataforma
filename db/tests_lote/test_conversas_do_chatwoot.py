"""A volta das conversas paradas do Chatwoot contra a base (KAM-564): o SQL do `lote/conversas.ts`, como `kamba_batch`.

O Chatwoot e a unica parte simulada: diz que cada conta tem duas conversas paradas, e escreve as que lhe mandam apagar.
O que a API verdadeira faz esta medido em `docs/evidencia/KAM-564.md`.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from tests import factories
from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

for _pasta in ("libs/py-core/src", "tools"):
    sys.path.insert(0, str(node.RAIZ / _pasta))
from k3s_staging import purga_das_conversas  # noqa: E402
from kamba_core.retencao import hold, politica  # noqa: E402

VOLTA = """
const raiz = process.cwd() + '/../..';
const { MetricaDasConversas } = await import(raiz + '/services/onboarding-web/src/lote/conversas.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool(opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL, 'lote'));
const erros = [];
const apagadas = [];
const metrica = new MetricaDasConversas();
await metrica.volta({ lote, cofre: { get: async () => 'x' }, chatwoot: {
  paradas: async (_conta, _token, limite) => [1, 2].map((id) => ({ id, parada: new Date(limite.getTime() - 1000) })),
  apagarConversa: async (conta, _token, id) => apagadas.push([conta, id]) > 0,
} }, { info() {}, warn() {}, error: (c) => erros.push(c) });
await lote.end();
process.stdout.write('\\n' + JSON.stringify({ apagadas, erros, metrica: metrica.exposicao() }) + '\\n');
"""

#: O troco da medicao de `staging`, tal e qual, contra um Chatwoot de HTTP: a conversa 1 venceu, a 2 nao. Nao ha *token* de leitura do
#: cofre, como la, e o da loja vem do ambiente.
CHATWOOT_FALSO = """
process.chdir('../..');
const { createServer } = await import('node:http');
const ha = new Map([[1, 91.5], [2, 90.5]]);
const hora = (dias) => Math.floor(Date.now() / 1000 - dias * 86400);
const servidor = createServer((q, r) => {
  const minha = q.url.startsWith('/api/v1/accounts/9640001/') && q.headers.api_access_token === 'token-de-ensaio';
  const id = Number(/conversations\\/(\\d+)$/.exec(q.url)?.[1] ?? 0);
  if (minha && q.method === 'DELETE') ha.delete(id);
  const corpo = id ? { id, last_activity_at: hora(ha.get(id) ?? 0) }
    : { data: { payload: minha ? [...ha].map(([i, dias]) => ({ id: i, last_activity_at: hora(dias) })) : [] } };
  r.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(corpo));
});
await new Promise((ok) => servidor.listen(0, '127.0.0.1', ok));
Object.assign(process.env, { KAMBA_CHATWOOT_URL: `http://127.0.0.1:${servidor.address().port}`, KAMBA_PURGA_DO_CHATWOOT: 'ligada',
  KAMBA_SECRET_CHATWOOT_USER_TOKEN__@LOJA@: 'token-de-ensaio' });
"""


class TestConversasDoChatwoot(ComBase):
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

    def loja(self, conta: int, estado: str = "onboarding") -> str:
        tenant = str(factories.tenant(self.cursor, estado=estado))
        self.cursor.execute(
            "INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, bot_id, provider_user_id, "
            " token_ref, user_token_ref) VALUES (%s, 'chatwoot', %s, %s, %s, %s, %s, %s)",
            (tenant, conta, conta, conta, conta, f"b{conta}", f"u{conta}"))
        return tenant

    def tearDown(self) -> None:
        # O que ficasse aqui era de todas as voltas seguintes; e corre antes de a base fechar as ligacoes.
        contas = "SELECT tenant_id FROM platform.handoff_accounts WHERE account_id BETWEEN 9640001 AND 9640005"
        self.cursor.execute(f"DELETE FROM platform.purge_log WHERE tenant_id IN ({contas})")
        self.cursor.execute("DELETE FROM platform.handoff_accounts WHERE account_id BETWEEN 9640001 AND 9640005")
        super().tearDown()

    def test_apaga_so_onde_nao_ha_hold_nem_encerramento_e_regista(self) -> None:
        livre, retida, com_cliente, solta, encerrada = (
            self.loja(9_640_001), self.loja(9_640_002), self.loja(9_640_003), self.loja(9_640_004),
            self.loja(9_640_005, "encerrado"))
        cliente = str(uuid.uuid4())
        quem = {"actor_type": "staff", "actor_id": "ensaio", "motivo_ref": "processo-de-ensaio"}
        hold.aplicar(self.cursor, tenant_id=retida, contact_id=None, **quem)
        hold.aplicar(self.cursor, tenant_id=com_cliente, contact_id=cliente, **quem)
        hold.aplicar(self.cursor, tenant_id=solta, contact_id=cliente, **quem)
        hold.levantar(self.cursor, tenant_id=solta, contact_id=cliente, **quem)

        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", VOLTA], Path(pasta) / "saida")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        saida = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(saida["erros"], [])
        self.assertIn("atendimento_purga_lojas_em_falta 0\n", saida["metrica"])
        minhas = [c for c in saida["apagadas"] if 9_640_001 <= c[0] <= 9_640_005]
        self.assertCountEqual(minhas, [[9_640_001, 1], [9_640_001, 2], [9_640_004, 1], [9_640_004, 2]])

        self.cursor.execute(
            "SELECT tenant_id::text, classe, tabela, resultado, motivo, linhas, politica_versao, "
            "       round(extract(epoch FROM iniciado_at - janela_ate) / 86400)::int "
            "  FROM platform.purge_log WHERE tenant_id = ANY(%s::uuid[])",
            ([livre, retida, com_cliente, solta, encerrada],))
        prazo = politica.classe("chatwoot").prazo.dias + 1
        comum = ("chatwoot", "chatwoot.conversas")
        self.assertCountEqual([tuple(linha) for linha in self.cursor.fetchall()], [
            (livre, *comum, "ok", None, 2, politica.VERSAO_DA_POLITICA, prazo),
            (solta, *comum, "ok", None, 2, politica.VERSAO_DA_POLITICA, prazo),
            (retida, *comum, "retida", "hold_tenant", 0, politica.VERSAO_DA_POLITICA, prazo),
            (com_cliente, *comum, "retida", "hold_contacto", 0, politica.VERSAO_DA_POLITICA, prazo),
        ])

    def test_o_troco_da_medicao_de_staging_corre_a_volta_do_servico(self) -> None:
        """2026-12-30: a medicao trazia outra copia do cofre, e a volta parava num segredo que o servico sabe que pode faltar."""
        loja = self.loja(9_640_001)
        # A volta corre por todas as lojas, e outras baterias deixam contas: com token e sem conversas, nao contam como falta.
        self.cursor.execute("SELECT tenant_id::text FROM platform.handoff_accounts WHERE tenant_id <> %s", (loja,))
        outras = {f"KAMBA_SECRET_CHATWOOT_USER_TOKEN__{t.replace('-', '_')}": "outra-loja" for (t,) in self.cursor.fetchall()}
        texto = (CHATWOOT_FALSO.replace("@LOJA@", loja.replace("-", "_"))
                 + f"Object.assign(process.env, {json.dumps(outras)});\n" + purga_das_conversas.NODE
                 + "servidor.close();\nprocess.stdout.write(JSON.stringify([...ha.keys()]) + '\\n');\n")
        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", texto], Path(pasta) / "saida")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        vistos, ficaram = (json.loads(linha) for linha in r.stdout.strip().splitlines()[-2:])
        self.assertEqual((vistos, ficaram), (["atendimento_purga_em_dia"], [2]))
