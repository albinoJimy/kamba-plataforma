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

sys.path.insert(0, str(node.RAIZ / "libs/py-core/src"))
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
  apagarConversa: async (conta, _token, id) => void apagadas.push([conta, id]),
} }, { info() {}, warn() {}, error: (c) => erros.push(c) });
await lote.end();
process.stdout.write('\\n' + JSON.stringify({ apagadas, erros, metrica: metrica.exposicao() }) + '\\n');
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
