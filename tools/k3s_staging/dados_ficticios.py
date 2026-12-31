"""O NIF e o telefone que as medicoes inventaram passam a abrir com as chaves do painel, em `staging` (KAM-618).

A loja de teste e varias medicoes escrevem o registo de uma loja a mao, com um NIF e um telefone que nunca foram cifrados. A
contagem do `trocar` da-os por ilegiveis, e bem: nao sabe que sao ficticios. Com um que seja, as chaves do registo nao se retiram.

Este comando poe no lugar deles um NIF e um telefone ficticios, cifrados pelo codigo do painel, e no fim conta. Corre-se com a
loja livre, antes do `preparar` de uma dessas chaves (RB-K07 3.10). Repetir nao muda nada.

**So mexe no que nunca pode ter sido uma cifra:** menos de 28 octetos, o nonce e a etiqueta do AES-GCM sozinhos. Um dado
verdadeiro que deixe de abrir e mais comprido, fica como esta, e a contagem continua a dize-lo. O telefone da loja de teste
fica de fora: e o `semear` que lho da (KAM-498). Os valores comecam por zeros, e nao sao de ninguem.

`python -m k3s_staging --root .. dados-ficticios --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from . import fonte, valores

SERVICO = "onboarding-web"
#: As que so se retiram com tudo a abrir.
CHAVES = ("kek_telefone_do_caso", "kek_dados_do_caso", "pepper_onboarding_ident")

#: No `onboarding-web`, com a lista das lojas pela entrada e a loja de teste como argumento. So diz quantos trocou.
NODE = r"""
// O nonce e a etiqueta do AES-GCM: menos do que isto nunca foi uma cifra.
const CIFRA_MINIMA = 28;
const [daLojaDeTeste] = process.argv.slice(1);
const dizer = (r) => process.stdout.write('\n' + JSON.stringify(r) + '\n');
let bd;
try {
  if (process.env.KAMBA_ENV !== 'staging') throw new Error('so em staging');
  let entrada = '';
  for await (const pedaco of process.stdin.setEncoding('utf8')) entrada += pedaco;
  const { lerLojas } = await import(process.cwd() + '/src/passar_chaves.ts');
  const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
  const { comTenant } = await import('@kamba/core-ts/tenant_guard');
  const i = await import('@kamba/core-ts/inscricao');
  const pg = (await import('pg')).default;
  const cofre = new EnvSecretProvider({ ambiente: 'staging' });
  const [pepper, doTelefone] = [await i.anelDoPepper(cofre), await i.lerAnelDoTelefone(cofre)];
  const dosDados = i.anelDosDados('kek_dados_do_caso', await cofre.getRing('kek_dados_do_caso'));
  bd = new pg.Client({ connectionString: process.env.ONBOARDING_IDENTITY_DB_URL, connectionTimeoutMillis: 10000, lock_timeout: 10000,
    application_name: 'dados-ficticios' });
  await bd.connect();
  const trocar = async (nome, l, cifra, hmac) => (await bd.query(
    `UPDATE platform.onboarding_case SET ${nome}_enc = $3, ${nome}_hmac = $4
      WHERE tenant_id = $1::uuid AND id = $2::uuid AND octet_length(${nome}_enc) < ${CIFRA_MINIMA} RETURNING id`, [l.tenant_id, l.id, cifra, hmac])).rows.length;
  const feito = { nifs: 0, telefones: 0 };
  for (const loja of lerLojas(entrada)) {
    await comTenant(bd, loja, async () => {
      const { rows } = await bd.query(
        `SELECT id::text AS id, tenant_id::text AS tenant_id, octet_length(nif_enc) < ${CIFRA_MINIMA} AS nif, octet_length(phone_enc) < ${CIFRA_MINIMA} AS telefone
           FROM platform.onboarding_case WHERE tenant_id = $1::uuid`, [loja]);
      for (const l of rows) {
        const caso = { tenantId: l.tenant_id, onboardingId: l.id };
        const seis = String(parseInt(l.id.slice(-8), 16) % 1000000).padStart(6, '0');
        if (l.nif) {
          const nif = new i.Nif('0000' + seis, pepper);
          feito.nifs += await trocar('nif', l, i.cifrarDadoDoCaso(dosDados, caso, 'nif_enc', nif), Buffer.from(nif.hmac, 'hex'));
        }
        if (l.telefone && loja !== daLojaDeTeste) {
          const c = i.colunasDoTelefone(doTelefone, caso, new i.Telefone('+244000' + seis, pepper));
          feito.telefones += await trocar('phone', l, c.phoneEnc, c.phoneHmac);
        }
      }
    });
  }
  dizer(feito);
} catch (e) {
  dizer({ erro: e?.code ?? e?.constructor?.name ?? 'desconhecido' });
  process.exitCode = 1;
} finally {
  await bd?.end().catch(() => {});
}
"""

GUIAO = r'''
import base64, json, subprocess, sys
ESPEC = json.loads(base64.b64decode("@ESPEC@"))


def no_servico(servico, comando, entrada=None):
    return subprocess.run(ESPEC["kubectl"] + ["-n", ESPEC["espaco"], "exec", "-i", "deployment/" + servico, "-c", servico, "--"]
                          + ESPEC["lancador"] + comando, input=entrada or "", capture_output=True, text=True, timeout=600)


def linhas(feito):
    lidas = []
    for texto in feito.stdout.splitlines():
        try:
            lidas.append(json.loads(texto))
        except ValueError:
            pass
    return [x for x in lidas if isinstance(x, dict)]


PASSAR = ["node", "services/onboarding-web/src/passar_chaves.ts"]
lojas = no_servico("onboarding-lote", PASSAR + ["--lojas"])
if lojas.returncode != 0:
    sys.exit("a lista das lojas nao se leu")
feito = no_servico(ESPEC["servico"], ["/bin/sh", "-c", 'cd services/onboarding-web && exec node --input-type=module -e "$0" "$@"',
                                      ESPEC["node"], ESPEC["loja"]], lojas.stdout)
dito = (linhas(feito) or [{}])[-1]
if feito.returncode != 0 or "nifs" not in dito:
    sys.exit("nao se arrumou nada, ou so uma parte (%s); repetir e seguro" % dito.get("erro", "codigo %d" % feito.returncode))
print("ficticios postos: %d NIF e %d telefones" % (dito["nifs"], dito["telefones"]), flush=True)
falta = 0
for chave in ESPEC["chaves"]:
    contado = no_servico(ESPEC["servico"], PASSAR + ["--chave", chave, "--contar"], lojas.stdout)
    ditas = {}
    for x in linhas(contado):
        nome, _, quantas = str(x.get("outcome")).rpartition("_")
        if quantas.isdigit():
            ditas[nome] = int(quantas)
    if not {"vistas", "ilegiveis", "por_passar"} <= set(ditas):
        sys.exit("a contagem da %s nao saiu (codigo %d)" % (chave, contado.returncode))
    print("%s: vistas %d, ilegiveis %d, por passar %d" % (chave, ditas["vistas"], ditas["ilegiveis"], ditas["por_passar"]), flush=True)
    falta = falta or contado.returncode
sys.exit(falta)
'''


def _da_loja_de_teste(raiz: Path) -> str:
    if str(raiz / "db") not in sys.path:
        sys.path.insert(0, str(raiz / "db"))
    import loja_staging

    return loja_staging.TENANT


def guiao_da_arrumacao(raiz: Path, kubectl: list[str]) -> str:
    from . import gerar

    especificacao = {"kubectl": kubectl, "espaco": gerar.ESPACO, "lancador": list(fonte.LANCADOR), "servico": SERVICO, "chaves": CHAVES,
                     "node": NODE, "loja": _da_loja_de_teste(raiz)}
    return GUIAO.replace("@ESPEC@", base64.b64encode(json.dumps(especificacao).encode()).decode())


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    from . import aplicar

    aplicar.exigir_staging(opcoes.ambiente, {})
    texto = guiao_da_arrumacao(raiz, ["k3s", "kubectl"])
    return valores.correr_no_no(transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave, False), texto, tempo=2600, em_directo=True)


def argumentos(analisador) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)


__all__ = ["guiao_da_arrumacao", "comando", "argumentos"]
