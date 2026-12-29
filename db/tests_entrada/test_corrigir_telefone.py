"""A correccao do telefone que um cliente pede (KAM-576), contra a base: o `corrigir_telefone.ts` com os papeis da entrada.

O que se confere e o que o criterio diz: depois dela, quem escreve do numero novo e a pessoa e quem escreve do antigo ja nao
e; parada entre os dois passos, acaba-se; e o numero de outro contacto recusa-se.
"""

from __future__ import annotations

import json
import os
import subprocess

from tests import factories
from tests.base import ComBase
from tests_entrada import node

GUIAO = """
const o = JSON.parse(process.env.OPCOES);
const raiz = process.cwd() + '/../..';
const { corrigir } = await import(raiz + '/services/worker-canal/src/corrigir_telefone.ts');
const { identidadeDaEntrada } = await import(raiz + '/services/worker-canal/src/entrada.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/worker-canal/src/entrada.ts')('pg');
const ligar = async (url) => { const c = new pg.Client(url.startsWith('{') ? JSON.parse(url) : { connectionString: url }); await c.connect(); return c; };
const app = await ligar(process.env.APP), cofre = await ligar(process.env.COFRE);
const identidade = await identidadeDaEntrada(process.env);
await identidade.registarPrimeiraChave(cofre);
const quem = {}, saiu = [];
const valor = (x) => (typeof x === 'string' && x.startsWith('@') ? quem[x.slice(1)] : x);
for (const p of o.passos) {
  try {
    if (p.escreve) {
      const r = await identidade.resolveContact(cofre, {
        tenantId: p.loja ?? o.loja, bsuid: p.escreve[0], telefone: p.escreve[1],
        ...(p.guarda ? { guardarTelefone: { finalidade: p.guarda, expiraAt: new Date(Date.now() + 86400000) } } : {}),
      });
      quem[p.como] = r.contactId; saiu.push(r.contactId);
    } else if (p.sql) {
      const l = await ligar(process.env.ADMIN); const r = await l.query(p.sql, (p.valores ?? []).map(valor)); await l.end();
      saiu.push(r.rows);
    } else if (p.fala) {
      const l = await ligar(process.env.ADMIN);
      const canal = await l.query("INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, token_ref) VALUES ($1::uuid, gen_random_uuid(), gen_random_uuid(), 'coexistencia', 'vendedor', 'ref') RETURNING id", [o.loja]);
      const v = await l.query("INSERT INTO platform.conversations (tenant_id, channel_id, contact_id) VALUES ($1::uuid, $2, $3::uuid) RETURNING id", [o.loja, canal.rows[0].id, quem[p.fala]]);
      await l.query("INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, motivo, external_id) VALUES (gen_random_uuid(), $1::uuid, $2, 'pedido', $3)", [o.loja, v.rows[0].id, p.em]);
      await l.end();
    } else if (p.apaga) {
      await identidade.eraseContact(cofre, o.loja, quem[p.apaga]);
    } else if (p.le) {
      saiu.push(await identidade.lerEndpoints(cofre, o.loja, quem[p.le]));
    } else {
      // Parar a meio: o primeiro passo fica feito e o segundo nao chega a correr.
      const appDaqui = p.para ? new Proxy(app, { get: (a, n) => n === 'query' ? async (sql, v) => { if (String(sql).includes("'concluido', concluido_at")) throw new Error('parou'); return await a.query(sql, v); } : typeof a[n] === 'function' ? a[n].bind(a) : a[n] }) : app;
      saiu.push(await corrigir({ app: appDaqui, cofre, identidade, tenantId: p.loja ?? o.loja, por: 'ensaio', conversa: p.conversa, certo: p.para_o }));
    }
  } catch (erro) { saiu.push({ erro: erro.code ?? erro.name ?? erro.message, mensagem: erro.message }); }
}
await Promise.all([app.end(), cofre.end()]);
process.stdout.write('\\n' + JSON.stringify(saiu) + '\\n');
"""

ANTIGO, NOVO, OUTRO = "+244999000701", "+244999000702", "+244999000703"
PEDIDOS = "SELECT estado, (SELECT count(*)::int FROM platform.audit_log WHERE action = 'privacy.dsar_rectificado' AND entity_id = $1::text) AS linhas FROM platform.dsar_requests WHERE contact_id = $1::uuid AND tipo = 'rectificacao'"


class TestCorrigirTelefone(ComBase):
    def setUp(self) -> None:
        super().setUp()
        self.loja = self.nova_loja()

    def nova_loja(self) -> str:
        db = self.ligar("admin")
        loja = str(factories.tenant(db.cursor()))
        db.commit()
        return loja

    def correr(self, *passos: dict) -> list:
        node._ligar_modulos(("node_modules", "packages/core-ts/node_modules", "services/worker-canal/node_modules"))
        admin = {
            "host": os.environ.get("KAMBA_DB_HOST", "127.0.0.1"), "port": int(os.environ["KAMBA_DB_PORT"]),
            "user": os.environ["POSTGRES_USER"], "password": os.environ["POSTGRES_PASSWORD"], "database": os.environ["KAMBA_DB_NAME"],
        }
        feito = subprocess.run(
            ["node", "--input-type=module", "-e", GUIAO],
            cwd=node.RAIZ / "packages" / "core-ts",
            env={
                "PATH": os.environ["PATH"], "KAMBA_ENV": "dev", **node.chaves_de_identidade(),
                "APP": node.url_da_base("app"), "COFRE": node.url_da_base("identity"), "ADMIN": json.dumps(admin),
                "OPCOES": json.dumps({"loja": self.loja, "passos": passos}),
            },
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(feito.returncode, 0, feito.stderr[-3000:])
        return json.loads(feito.stdout.strip().splitlines()[-1])

    def test_o_numero_novo_abre_a_ficha_e_o_antigo_ja_nao(self) -> None:
        ela, feito, guardado, pedido, com_o_novo, com_o_velho = self.correr(
            {"escreve": ["conta-velha", ANTIGO], "guarda": "contacto_pedido", "como": "ela"},
            {"fala": "ela", "em": "7"},
            {"conversa": "7", "para_o": NOVO},
            {"le": "ela"},
            {"sql": PEDIDOS, "valores": ["@ela"]},
            {"escreve": ["conta-nova", NOVO], "como": "nova"},
            {"escreve": ["conta-velha", ANTIGO], "como": "velha"},
        )
        self.assertEqual(feito.get("linhas"), 1, feito)
        self.assertEqual([t["telefone"] for t in guardado["telefones"]], [NOVO.lstrip("+")])
        self.assertEqual(guardado["bsuids"], [])
        self.assertEqual(pedido, [{"estado": "concluido", "linhas": 1}])
        self.assertEqual(com_o_novo, ela)
        self.assertNotEqual(com_o_velho, ela)

    def test_parado_a_meio_acaba_se_e_nao_tira_a_conta_que_ja_entrou(self) -> None:
        ela, parou, nova, acabou, guardado, pedido = self.correr(
            {"escreve": ["conta-velha", ANTIGO], "como": "ela"},
            {"fala": "ela", "em": "7"},
            {"conversa": "7", "para_o": NOVO, "para": True},
            {"escreve": ["conta-nova", NOVO], "como": "nova"},
            {"conversa": "7", "para_o": NOVO},
            {"le": "ela"},
            {"sql": PEDIDOS, "valores": ["@ela"]},
        )
        self.assertEqual(parou["mensagem"], "parou")
        self.assertEqual(nova, ela)
        self.assertEqual(acabou.get("linhas"), 0, acabou)
        self.assertEqual(guardado["bsuids"], ["conta-nova"])
        self.assertEqual(pedido, [{"estado": "concluido", "linhas": 1}])

    def test_um_numero_de_outro_contacto_recusa_se_e_nada_muda(self) -> None:
        contar = "SELECT count(*)::int AS n FROM platform.dsar_requests WHERE tenant_id = $1::uuid"
        ela, outra, recusa, pedidos, de_novo, de_outro = self.correr(
            {"escreve": ["conta-a", ANTIGO], "como": "ela"},
            {"escreve": ["conta-b", OUTRO], "como": "outra"},
            {"fala": "ela", "em": "7"},
            {"conversa": "7", "para_o": OUTRO},
            {"sql": contar, "valores": [self.loja]},
            {"escreve": [None, ANTIGO], "como": "x"},
            {"escreve": [None, OUTRO], "como": "y"},
        )
        self.assertEqual(recusa["mensagem"], "o telefone já é de outro contacto deste tenant")
        self.assertEqual(pedidos, [{"n": 0}])
        self.assertEqual([de_novo, de_outro], [ela, outra])

    def test_o_dono_nao_se_corrige_por_aqui_nem_com_a_ficha_juntada(self) -> None:
        absorvida = "UPDATE platform.tenants SET owner_contact_id = (SELECT contact_id FROM platform.contacts WHERE tenant_id = $1::uuid AND merged_into IS NOT NULL) WHERE id = $1::uuid RETURNING owner_contact_id IS NOT NULL AS tem"
        _, _, viva, posto, recusa, ainda = self.correr(
            {"escreve": ["conta-dono", None], "como": "so_conta"},
            {"escreve": [None, ANTIGO], "como": "so_numero"},
            {"escreve": ["conta-dono", ANTIGO], "como": "viva"},
            {"sql": absorvida, "valores": [self.loja]},
            {"fala": "viva", "em": "7"},
            {"conversa": "7", "para_o": NOVO},
            {"escreve": [None, ANTIGO], "como": "x"},
        )
        self.assertEqual(posto, [{"tem": True}])
        self.assertEqual(recusa["erro"], "pessoa_da_loja")
        self.assertEqual(ainda, viva)

    def test_a_conversa_e_so_a_desta_loja_e_a_outra_loja_nao_se_toca(self) -> None:
        outra = self.nova_loja()
        la, _, de_outra_loja, sem_conversa, feito, ainda_la = self.correr(
            {"escreve": ["conta-la", ANTIGO], "loja": outra, "como": "la"},
            {"escreve": ["conta-ca", ANTIGO], "como": "ca"},
            {"fala": "ca", "em": "7"},
            {"conversa": "7", "para_o": NOVO, "loja": outra},
            {"conversa": "8", "para_o": NOVO},
            {"conversa": "7", "para_o": NOVO},
            {"escreve": ["conta-la", ANTIGO], "loja": outra, "como": "la2"},
        )
        self.assertEqual([de_outra_loja["erro"], sem_conversa["erro"]], ["conversa_desconhecida"] * 2)
        self.assertIn("dsarId", feito)
        self.assertEqual(ainda_la, la)

    def test_quem_foi_apagado_nao_se_corrige(self) -> None:
        saiu = self.correr(
            {"escreve": ["conta-a", ANTIGO], "como": "ela"},
            {"fala": "ela", "em": "7"},
            {"apaga": "ela"},
            {"conversa": "7", "para_o": NOVO},
        )
        self.assertEqual(saiu[-1]["erro"], "cliente_apagado")

    def test_a_pergunta_da_retencao_do_runbook_corre_e_ve_a_da_loja(self) -> None:
        runbook = (node.RAIZ / "docs/runbooks/apagamento-de-um-cliente.md").read_text(encoding="utf-8")
        sql = runbook.split("## 5. ")[1].split("```sql")[1].split("```")[0]
        sql = sql.replace("<loja>", self.loja).replace("<número da conversa>", "7")
        [ela] = self.correr({"escreve": ["conta-a", ANTIGO], "como": "ela"}, {"fala": "ela", "em": "7"})
        ha = []
        for entidade in (None, "retention_hold_contact", "retention_hold_tenant"):
            if entidade:
                self.correr(
                    {"sql": "SELECT platform.audit_append($1::uuid, 'staff', 'ensaio', $2, $3, $4, NULL, sha256('x'))",
                     "valores": [self.loja, "retention.hold_aplicado", entidade, ela if "contact" in entidade else self.loja]},
                )
            lote = self.ligar("batch").cursor()
            lote.execute("SELECT set_config('app.tenant_id', %s, true)", (self.loja,))
            lote.execute(sql)
            ha.append(lote.fetchone()[0])
        self.assertEqual(ha, [False, True, True])

    def test_o_comando_le_o_numero_do_teclado_e_nao_o_escreve(self) -> None:
        self.correr({"escreve": ["conta-x", OUTRO], "como": "x"})
        for escrito, codigo in (
            (f"{NOVO}\n{NOVO}\n", "conversa_desconhecida"),
            (f"{NOVO}\n{OUTRO}\n", "numeros_diferentes"),
            ("999000702\n999000702\n", "numero_mal_escrito"),
            ("+24499900070\n+24499900070\n", "numero_mal_escrito"),
        ):
            with self.subTest(codigo=codigo, escrito=escrito):
                feito = subprocess.run(
                    ["node", str(node.RAIZ / "services/worker-canal/src/corrigir_telefone.ts"),
                     "--loja", self.loja, "--conversa", "7", "--por", "ensaio"],
                    input=escrito, capture_output=True, text=True, timeout=60,
                    env={
                        "PATH": os.environ["PATH"], "KAMBA_ENV": "dev", **node.chaves_de_identidade(),
                        "KAMBA_ENTRADA_DB_URL": node.url_da_base("app"), "KAMBA_CHR_IDENTITY_DB_URL": node.url_da_base("identity"),
                    },
                )
                self.assertEqual(feito.returncode, 1, feito.stdout + feito.stderr)
                self.assertIn(f'"{codigo}"', feito.stdout)
                self.assertNotIn(escrito.split()[0].lstrip("+"), feito.stdout + feito.stderr)
