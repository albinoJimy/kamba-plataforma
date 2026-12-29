"""A copia dos dados que um cliente pede (KAM-576, criterio 11), contra a base: do endereco ao que la se le.

Corre o TypeScript verdadeiro: o envio que cunha a chave (`resposta/copia.ts`) e o lote que escreve a copia
(`lote/copia_dos_dados.ts`), com os papeis `kamba_app`, `kamba_batch` e `kamba_identity` e a cifra verdadeira.

**O que se confere e que so la esta quem pediu**: ha outro cliente na mesma loja e outro noutra, cada um com a sua
palavra, e nenhuma das duas se le na copia.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
import shutil
import tempfile
from pathlib import Path

from tests import factories
from tests.base import BASE_DESCARTAVEL
from tests_lote import node
from tests_lote import test_apagamentos as apagamentos

_P = apagamentos.TestApagamentos

GUIAO = """
const o = OPCOES;
const raiz = process.cwd() + '/../..';
const { copiaDosDados } = await import(raiz + '/services/onboarding-web/src/lote/copia_dos_dados.ts');
const { paginaDaCopia } = await import(raiz + '/services/onboarding-web/src/copia/pagina.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { comACopia, comTenantPorInstrucao, SQL_COPIA_ENTREGUE } = await import(raiz + '/packages/core-ts/dist/resposta/index.js');
const { createRequire } = await import('node:module');
const doServico = createRequire(raiz + '/services/onboarding-web/src/lote.ts');
const pg = doServico('pg');
// O mesmo modulo que o servico usa: a copia das mutacoes tem outro, e um erro dele nao se reconhecia.
const { Identidade, EnvKeyProvider } = await import(doServico.resolve('@kamba/core-ts/identity'));
const url = (papel, senha) => Object.assign(new URL(`postgresql://${o.onde}`), { username: papel, password: process.env[senha] }).href;
const lote = new pg.Pool(opcoesDoConjunto(url('kamba_batch', 'KAMBA_SECRET_DB_BATCH_PASSWORD'), 'lote'));
const app = new pg.Pool(opcoesDoConjunto(url('kamba_app', 'KAMBA_SECRET_DB_APP_PASSWORD'), 'app'));
const identidades = new pg.Pool(opcoesDoConjunto(url('kamba_identity', 'KAMBA_SECRET_DB_IDENTITY_PASSWORD'), 'lote'));
const identidade = await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: 'dev', env: o.chaves }), env: o.chaves, soLeEndpoints: true });
const cofre = await identidades.connect();
for (const c of o.selar) {
  await identidade.comSelo(cofre, c.tenant, c.contacto, async (s) => {
    const por = async (campo, valor) => { const x = await s.selar(campo, valor); return [x.cifra, x.dekId]; };
    await cofre.query("INSERT INTO platform.contact_details (tenant_id, contact_id, campo, estado, valor_enc, dek_id) VALUES ($1, $2, 'nome', 'dado', $3, $4)", [c.tenant, s.contactId, ...await por('detalhe_nome', `Nome ${c.canario}`)]);
    await cofre.query("INSERT INTO platform.contact_details (tenant_id, contact_id, campo, estado, valor_enc, dek_id) VALUES ($1, $2, 'nif', 'dado', $3, $4)", [c.tenant, s.contactId, ...await por('detalhe_nif', '5417032198')]);
    await cofre.query("INSERT INTO platform.contact_endpoints (tenant_id, contact_id, tipo, phone_enc, dek_id, finalidade, expira_at) VALUES ($1, $2, 'telefone', $3, $4, 'entrega', now() + interval '1 day')", [c.tenant, s.contactId, ...await por('phone_enc', c.telefone)]);
    await cofre.query("INSERT INTO platform.delivery_addresses (tenant_id, contact_id, zona_id, bairro_enc, dek_id, expira_at) VALUES ($1, $2, $3, $4, $5, now() + interval '1 day')", [c.tenant, s.contactId, c.zona, ...await por('bairro_enc', `Bairro ${c.canario}`)]);
  });
}
cofre.release();
const ler = copiaDosDados({ lote, app, identidades, identidade });
const saiu = [];
const pedidos = [...o.enderecos];
for (const p of o.passos) {
  if (p.endereco) {
    const l = await app.connect();
    const bd = comTenantPorInstrucao(l, p.endereco.tenant);
    const r = await comACopia({ tipo: 'texto', texto: 'Aqui está: [endereço da cópia]' }, bd, { tenantId: p.endereco.tenant, contactId: p.endereco.contacto, idempotencyKey: `copia:${pedidos.length}` }, 'https://exemplo.invalid');
    if (r.dsarId) await bd.query(SQL_COPIA_ENTREGUE, [p.endereco.tenant, r.dsarId]);
    l.release();
    pedidos.push(r.corpo.texto);
  }
  if (p.sql) { const l = await app.connect(); try { await l.query(p.sql); } finally { l.release(); } }
  if (p.abrir !== undefined) {
    const copia = await ler(pedidos[p.abrir]?.split('#')[1] ?? String(p.abrir));
    saiu.push(copia === null ? null : { copia, pagina: paginaDaCopia('a'.repeat(24), JSON.parse(JSON.stringify(copia)), 'c'.repeat(43)) });
  }
}
await Promise.all([lote.end(), app.end(), identidades.end()]);
process.stdout.write('\\n' + JSON.stringify({ textos: pedidos, saiu }) + '\\n');
"""


class TestCopiaDosDados(_P):
    """Usa as sementes do apagamento: sao os mesmos dados, e o que la se junta aparece aqui."""

    def cliente(self, loja: tuple[str, str], telefone: bytes | None = None, acabada: bool = True) -> dict:
        c = super().cliente(loja, telefone, acabada)
        self.cursor.execute("SELECT zona_id::text FROM platform.delivery_addresses WHERE contact_id = %s", (c["contacto"],))
        c["zona"] = self.cursor.fetchone()[0]
        c["telefone"] = "+2449" + "".join(secrets.choice("0123456789") for _ in range(8))
        # As cifras da semente sao de faz de conta: aqui sela-as o cofre verdadeiro.
        for tabela in ("contact_details", "delivery_addresses", "contact_endpoints", "contact_deks"):
            self.cursor.execute(f"DELETE FROM platform.{tabela} WHERE contact_id = %s", (c["contacto"],))
        return c

    def pedir_copia(self, c: dict, ha: dt.timedelta = dt.timedelta(minutes=1)) -> str:
        quando = apagamentos.AGORA - ha
        return self.inserir("platform.dsar_requests", tenant_id=c["tenant"], contact_id=c["contacto"], tipo="exportacao",
                            estado="recebido", papel_kamba="subcontratada", recebido_at=quando, prazo_dias=30,
                            prazo_interno_at=quando + 30 * apagamentos.DIA)

    def correr(self, *passos: dict, selar: tuple[dict, ...] = (), enderecos: tuple[str, ...] = ()) -> dict:
        com_node = shutil.which("node")
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if com_node else ("127.0.0.1", "5432")
        chaves = getattr(self, "_chaves", None) or apagamentos.chaves()
        self._chaves = chaves
        o = {"onde": "{}:{}/{}".format(*onde, BASE_DESCARTAVEL), "chaves": chaves, "selar": selar, "enderecos": enderecos, "passos": passos}
        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", GUIAO.replace("OPCOES", json.dumps(o, default=str))], Path(pasta) / "s")
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def envelhecer(self, dsar: str, minutos: int) -> None:
        self.cursor.execute(
            "UPDATE platform.dsar_requests SET copia_em = now() - make_interval(mins => %s) WHERE dsar_id = %s", (minutos, dsar))

    def test_a_copia_tem_tudo_o_que_e_dela_e_nada_de_mais_ninguem(self) -> None:
        loja = self.loja()
        ela, vizinho, de_fora = self.cliente(loja), self.cliente(loja), self.cliente(self.loja())
        dsar = self.pedir_copia(ela)
        r = self.correr({"endereco": ela, "abrir": 0}, selar=(ela, vizinho, de_fora))
        self.assertRegex(r["textos"][0], r"^Aqui está: https://exemplo\.invalid/os-meus-dados#[A-Za-z0-9_-]{43}$")
        copia, pagina = r["saiu"][0]["copia"], r["saiu"][0]["pagina"]
        for nome, texto in (("ficheiro", json.dumps(copia, ensure_ascii=False)), ("pagina", pagina)):
            with self.subTest(nome):
                for outro in (vizinho, de_fora):
                    for valor in (outro["canario"], outro["telefone"], outro["contacto"], outro["ordem"]):
                        self.assertNotIn(valor, texto)
                for valor in (f"Nome {ela['canario']}", f"Bairro {ela['canario']}", ela["telefone"], "5417032198"):
                    self.assertIn(valor, texto)
        self.assertEqual({m["de"] for m in copia["mensagens"]}, {"cliente", "loja"})
        self.assertEqual({m["texto"] for m in copia["mensagens"]}, {ela["canario"]})
        self.assertEqual({k: len(copia[k]) for k in ("encomendas", "carrinhos", "orcamentos", "marcacoes", "ficheiros")},
                         {"encomendas": 1, "carrinhos": 1, "orcamentos": 1, "marcacoes": 1, "ficheiros": 4})
        self.assertFalse(copia["mensagens_cortadas"])
        self.assertEqual([p["valor_minor"] for p in copia["encomendas"][0]["pagamentos"]], [100])
        self.cursor.execute("SELECT estado, copia_hash FROM platform.dsar_requests WHERE dsar_id = %s", (dsar,))
        estado, guardado = self.cursor.fetchone()
        self.assertEqual(estado, "concluido")
        self.assertNotIn(r["textos"][0].split("#")[1].encode(), bytes(guardado), "a chave nao fica na base")

    def test_o_endereco_dura_cinco_minutos_e_so_o_ultimo_abre(self) -> None:
        ela = self.cliente(self.loja())
        dsar = self.pedir_copia(ela)
        r = self.correr({"endereco": ela, "abrir": 0}, {"abrir": 0}, {"endereco": ela, "abrir": 0}, {"abrir": 1}, {"abrir": 9}, selar=(ela,))
        self.assertEqual([s is not None for s in r["saiu"]], [True, True, False, True, False])
        ultimo = r["textos"][1]
        for minutos, abre in ((4, True), (5, False), (60, False)):
            with self.subTest(minutos=minutos):
                self.envelhecer(dsar, minutos)
                self.assertEqual(self.abrir(ultimo) is not None, abre)

    def abrir(self, endereco: str) -> dict | None:
        """Pelo mesmo caminho, com um endereco ja dado."""
        return self.correr({"abrir": 0}, enderecos=(endereco,))["saiu"][0]

    def test_sem_pedido_nao_ha_endereco(self) -> None:
        loja = self.loja()
        ela, vizinho = self.cliente(loja), self.cliente(loja)
        self.pedir_copia(vizinho)
        self.pedir(ela)
        velho = self.pedir_copia(self.cliente(loja), dt.timedelta(hours=2))
        self.cursor.execute("UPDATE platform.dsar_requests SET estado = 'concluido', concluido_at = now() WHERE dsar_id = %s RETURNING contact_id::text", (velho,))
        dele = {"tenant": loja[0], "contacto": self.cursor.fetchone()[0]}
        r = self.correr({"endereco": ela}, {"endereco": dele})
        for texto in r["textos"]:
            self.assertNotIn("http", texto)
            self.assertIn("Não consegui preparar a cópia", texto)

    def test_a_ficha_que_se_juntou_vem_na_copia(self) -> None:
        loja = self.loja()
        antiga, ela = self.cliente(loja), self.cliente(loja)
        factories.fundir_contacto(self.cursor, antiga["tenant"], antiga["contacto"], ela["contacto"])
        self.pedir_copia(ela)
        copia = self.correr({"endereco": ela, "abrir": 0}, selar=(ela,))["saiu"][0]["copia"]
        self.assertEqual({m["texto"] for m in copia["mensagens"]}, {ela["canario"], antiga["canario"]})
        self.assertEqual(len(copia["encomendas"]), 2)

    def test_uma_loja_encerrada_ja_nao_da_a_copia(self) -> None:
        ela = self.cliente(self.loja())
        self.pedir_copia(ela)
        endereco = self.correr({"endereco": ela}, selar=(ela,))["textos"][0]
        self.assertIsNotNone(self.abrir(endereco))
        self.cursor.execute("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = %s", (ela["tenant"],))
        self.assertIsNone(self.abrir(endereco))

    def test_depois_de_apagado_so_vem_o_que_ficou(self) -> None:
        ela = self.cliente(self.loja())
        self.pedir_copia(ela)
        self.cursor.execute("UPDATE platform.contacts SET phone_hmac = NULL, hmac_kid = NULL, erased_at = now() WHERE contact_id = %s", (ela["contacto"],))
        copia = self.correr({"endereco": ela, "abrir": 0})["saiu"][0]["copia"]
        self.assertEqual(copia["contactos"], {"telefones": [], "dados": [], "moradas": []})
        self.assertEqual(len(copia["encomendas"]), 1)


# So se querem os ensaios de cima: os do apagamento correm no ficheiro deles.
for _nome in [n for n in dir(_P) if n.startswith("test_")]:
    setattr(TestCopiaDosDados, _nome, None)
del _P, _nome
