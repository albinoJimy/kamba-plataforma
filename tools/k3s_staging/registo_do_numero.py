"""O registo na Meta de um numero novo, em `staging` (KAM-548).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Corre no Pod do `gwy-canais`, com o
codigo e a base instalados e a ligacao dele, que e a do `kamba_batch`. O cofre e a Meta sao simulados dentro do comando:

1. dois numeros ficticios ligam-se em `cloud_only` pelo mesmo `Onboarding` da rota, e a espera deles ve-se;
2. o registo leva o PIN do cofre; um regista-se, e o outro, que a Meta diz ter outro PIN, fica com `pin_recusado`;
3. desligado o PIN antigo, a volta seguinte regista-o sem o dono ligar outra vez, e mais nenhum pedido sai;
4. encerrada uma das lojas, o PIN dela sai do cofre e a referencia sai da base; o da outra fica;
5. nenhum PIN aparece na linha do numero nem no registo do processo.

**Limites.** O que a Meta responde a um numero verdadeiro fica por provar ate a aplicacao estar aprovada (KAM-102). A volta
instalada do `gwy-canais` nao corre sem a configuracao da Meta, e por isso quem a chama aqui e o comando.

**O que muda em `staging`.** Os registos, os canais e as lojas ficticias apagam-se no fim. Com um numero verdadeiro a espera, ou
um PIN de uma loja encerrada por apagar, recusa-se antes de comecar: a Meta e o cofre simulados responderiam por eles.

`python -m k3s_staging --root .. registo-do-numero --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `gwy-canais`. Sai so com contagens, estados e motivos: nem um PIN nem um numero.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const { lojas } = JSON.parse(texto);
const raiz = process.cwd();
const canal = await import(raiz + '/packages/core-ts/src/onboarding/index.ts');
const { OpenBaoFakeProvider } = await import(raiz + '/packages/core-ts/src/secrets/index.ts');
const { Logger } = await import(raiz + '/packages/core-ts/src/logger/index.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/gwy/src/canais_internos.ts')('pg');
const pool = new pg.Pool({ connectionString: process.env.KAMBA_GWY_CANAIS_DB_URL ?? '', application_name: 'medicao-kam-548', max: 2 });
const cofre = new OpenBaoFakeProvider({ ambiente: 'dev', dados: { [canal.REF_DA_KEK]: [Buffer.alloc(32, 7).toString('base64')] } });
let registo = '';
const log = new Logger('gwy', { destino: { write: (t) => { registo += t; return true; } } });
const [aceite, recusado] = lojas;
const pedidos = [];
let campos = [], pinAntigo = true;
const buscar = async (url, o) => {
  const caminho = new URL(url).pathname.split('/');
  const fim = caminho.at(-1);
  if (fim === 'access_token') return Response.json({ access_token: 'medicao', token_type: 'bearer' });
  if (fim === 'subscribed_apps' && o.method === 'POST') {
    campos = JSON.parse(o.body).subscribed_fields.split(',');
    return Response.json({ success: true });
  }
  if (fim === 'subscribed_apps') return Response.json({ data: [{ whatsapp_business_api_data: { id: '1' }, subscribed_fields: campos }] });
  if (fim !== 'register') return new Response('{}', { status: 404 });
  const quem = lojas.findIndex((l) => l.marca === decodeURIComponent(caminho.at(-2)));
  pedidos.push([quem, JSON.parse(o.body).pin]);
  if (quem === 1 && pinAntigo) return Response.json({ error: { code: 133005, message: 'x' } }, { status: 400 });
  return Response.json({ success: true });
};
const graph = new canal.GraphHttp({ base: 'https://graph.facebook.com', versao: 'v21.0', appId: '1', appSecret: 'x', buscar });
const inicio = Date.now();
const volta = (min) => canal.registarNumeros({ sql: pool, graph, cofre, log, agora: () => new Date(inicio + min * 60000) });
const espera = async () => (await pool.query(canal.SQL_NUMERO_POR_REGISTAR)).rows[0].valor;
const linha = async (l) => (await pool.query('SELECT * FROM platform.channel_onboarding WHERE tenant_id = $1', [l.tenant])).rows[0];
let saida;
try {
  if (await espera() > 0) throw new Error('numero_a_espera');
  if ((await pool.query(canal.SQL_PINS_DE_ENCERRADAS, [1])).rows.length > 0) throw new Error('pin_por_apagar');
  for (const l of lojas) {
    const sql = await pool.connect();
    try {
      await sql.query('BEGIN');
      await new canal.Onboarding({ sql, graph, cofre, vertical: 'vendedor', log }).ligar({
        tenant_id: l.tenant, code: 'code-' + l.marca, waba_id: l.marca, phone_number_id: l.marca,
        session_info: { sessionInfoVersion: '3', extras: { featureType: 'whatsapp_business_onboarding' } },
      });
      await sql.query('COMMIT');
    } catch (e) {
      await sql.query('ROLLBACK');
      throw e;
    } finally {
      sql.release();
    }
  }
  saida = { antes: await espera() };
  const pins = await Promise.all(lojas.map(async (l) => cofre.get((await linha(l)).pin_ref))); // kamba:secrets-inventory dinamico o pin_ref que o onboarding guardou; alcanca meta_pin_2fa, num cofre simulado
  saida.primeira = await volta(0);
  saida.motivo = (await linha(recusado)).registo_motivo;
  saida.cedo = await volta(1);
  pinAntigo = false;
  saida.segunda = await volta(6);
  saida.depois = await espera();
  saida.fim = await volta(10000);
  saida.pedidos = pedidos.map(([quem]) => quem).sort();
  saida.pin_do_cofre = pedidos.every(([quem, pin]) => /^[0-9]{6}$/.test(pin) && pin === pins[quem]);
  const visivel = registo + JSON.stringify(await Promise.all(lojas.map(linha)));
  saida.pin_a_vista = pins.some((pin) => new RegExp('(?<![0-9a-f])' + pin + '(?![0-9a-f])').test(visivel));
  const refs = await Promise.all(lojas.map(async (l) => (await linha(l)).pin_ref));
  await pool.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [aceite.tenant]);
  saida.apagados = await canal.apagarPinsDeEncerradas({ sql: pool, cofre, log });
  saida.refs = await Promise.all(lojas.map(async (l) => (await linha(l)).pin_ref !== null));
  saida.no_cofre = await Promise.all(refs.map((r) => cofre.get(r).then(() => true, () => false))); // kamba:secrets-inventory dinamico as mesmas referencias; alcanca meta_pin_2fa, num cofre simulado
} catch (e) {
  saida = { ...saida, erro: ['numero_a_espera', 'pin_por_apagar'].includes(e?.message) ? e.message : e?.code ?? e?.name ?? 'Error' };
} finally {
  await pool.end();
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

MEDICAO = r'''
LOJA_DA_MEDICAO = "Medicao KAM-548"


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def loja_por_ligar(rotulo):
    """A loja e o registo de antes da ligacao. Em `em_revisao`, para nao sair um SMS ao dono."""
    marca = "medicao-548-%s-%s" % (rotulo, TRACO)
    tenant = um("""/*q:loja_por_ligar*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('em_revisao', 'convite', '%(loja)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(loja)s', 'onboarding' FROM c RETURNING id)
      INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, iniciado_at, numero_ligado_at)
      SELECT c.id, t.id, 'subscrito', '%(m)s', '%(m)s', true, now(), now() - interval '2 hours' FROM c, t RETURNING tenant_id;"""
                % {"loja": LOJA_DA_MEDICAO, "m": marca})
    return {"tenant": tenant, "marca": marca}


def apagar_os_ficticios():
    """So o que tem o nome da medicao, e pela ordem das chaves. As lojas de uma corrida morta tambem saem."""
    casos = "SELECT id FROM platform.onboarding_case WHERE nome_negocio = '%s'" % LOJA_DA_MEDICAO
    lojas = "SELECT id FROM platform.tenants WHERE nome = '%s'" % LOJA_DA_MEDICAO
    sql("/*q:apagar_os_ficticios*/ BEGIN; "
        + "".join("DELETE FROM platform.%s WHERE onboarding_id IN (%s); " % (t, casos)
                  for t in ("onboarding_guia", "onboarding_gate", "onboarding_aviso", "review_case"))
        + "".join("DELETE FROM platform.%s WHERE tenant_id IN (%s); " % (t, lojas)
                  for t in ("channel_onboarding", "tenant_channels"))
        + "DELETE FROM platform.onboarding_case WHERE nome_negocio = '%s'; " % LOJA_DA_MEDICAO
        + "DELETE FROM platform.tenants WHERE nome = '%s'; COMMIT;" % LOJA_DA_MEDICAO)


def medir_o_registo():
    apagar_os_ficticios()
    try:
        lojas = [loja_por_ligar("aceite"), loja_por_ligar("recusado")]
        feito = no_pod("gwy-canais", NODE_DO_REGISTO, json.dumps({"lojas": lojas}))
        try:
            visto = json.loads(feito.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Falhou("o gwy-canais nao fez a medicao (codigo %d)" % feito.returncode)
        exigir("a medicao correu ate ao fim", "erro" not in visto, "parou a meio", erro=visto.get("erro"))
        exigir("a espera dos dois ve-se", visto["antes"] >= 7200, "a serie nao os conta", segundos=visto["antes"])
        exigir("um regista-se e o outro diz porque nao", visto["primeira"] == {"registados": 1, "motivos": ["pin_recusado"]}
               and visto["motivo"] == "pin_recusado", "outro desfecho", visto=visto["primeira"], causa=visto["motivo"])
        exigir("antes da hora nao se repete", visto["cedo"] == {"registados": 0, "motivos": []}, "repetiu", visto=visto["cedo"])
        exigir("desligado o PIN antigo, regista-se sozinho", visto["segunda"] == {"registados": 1, "motivos": []} and visto["depois"] == 0,
               "nao se registou", visto=visto["segunda"], espera=visto["depois"])
        exigir("cada numero regista-se uma vez", visto["fim"]["registados"] == 0 and visto["pedidos"] == [0, 1, 1], "pedidos a mais ou a menos",
               pedidos=visto["pedidos"])
        exigir("o PIN pedido e o do cofre, e nao se ve", visto["pin_do_cofre"] and not visto["pin_a_vista"], "o PIN e outro, ou aparece")
        exigir("encerrada a loja, so o PIN dela se apaga", (visto["apagados"], visto["refs"], visto["no_cofre"]) == (1, [False, True], [False, True]),
               "apagou outro, ou nenhum", apagados=visto["apagados"], refs=visto["refs"], no_cofre=visto["no_cofre"])
    finally:
        with a_repor():
            apagar_os_ficticios()
    ficaram = um("/*q:ficaram*/ SELECT count(*) FROM platform.tenants WHERE nome = '%s';" % LOJA_DA_MEDICAO)
    exigir("nada fica", ficaram == "0", "ficaram lojas ficticias", ficaram=ficaram)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("registo-do-numero: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_registo()\n")
    return texto.replace(conversa.ANCORA, f"NODE_DO_REGISTO = {ascii(NODE)}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
