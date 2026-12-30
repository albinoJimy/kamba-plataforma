"""O pagamento de uma loja a Meta, em `staging` (KAM-544).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Corre no Pod do `onboarding-lote`, com o
codigo e a base instalados e as ligacoes dele. Numa transaccao que no fim se desfaz:

1. a Meta verdadeira diz o estado da conta da loja de ensaio, com o token dela. So se le, e so sai o que o codigo percebeu;
2. duas lojas ficticias, uma por abrir e uma aberta. Sem o dono dizer nada, o passo da primeira nao se escreve;
3. o dono diz que juntou o cartao, e a Meta (simulada) nao mostra erro: o passo fecha. Com erro, volta a vermelho;
4. a loja aberta com erro fica limitada e o dono avisado; sem ele solta-se;
5. desligada a variavel, o passo que o dono fechou volta a vermelho e a loja aberta solta-se.

Nao depende da `KAMBA_CARTAO_DA_META`: quem chama a volta e o comando, e a variavel fica como esta.

**Limites.** O que a Meta mostra da conta de uma loja com e sem cartao fica por provar ate a aplicacao estar aprovada (KAM-102).

**O que muda em `staging`.** O que a volta escreve desfaz-se no fim, e as duas lojas ficticias apagam-se. Durante a medicao, uns
segundos, a volta instalada do guia pode esperar por esta. Uma corrida morta a meio deixa lojas `Medicao KAM-544`: correr outra vez apaga-as.

`python -m k3s_staging --root .. cartao-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `onboarding-lote`. Sai so com contagens, estados e codigos: nem um token nem uma conta.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const { fechada, aberta, waba } = JSON.parse(texto);
const raiz = process.cwd();
const fonte = (c) => import(raiz + '/packages/core-ts/src/' + c);
const { guiaNaBase, lerPagamentoNaMeta, vigiarPagamentos, SQL_PAGAMENTO_POR_FECHAR } = await fonte('guia/index.ts');
const { tokenDoWabaPeloCofre } = await fonte('offboarding/index.ts');
const { EnvSecretProvider, cofreDosTokensDoWaba } = await fonte('secrets/index.ts');
const { versaoDaGraph } = await fonte('onboarding/index.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const conjunto = (url, quem) => new pg.Pool({ ...opcoesDoConjunto(url ?? '', quem), application_name: 'medicao-kam-544', max: 2 });
const lote = conjunto(process.env.KAMBA_LOTE_DB_URL, 'lote');
const app = conjunto(process.env.KAMBA_LOTE_APP_DB_URL, 'app');
const saida = {};
try {
  const { cofre } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente: 'staging' }), env: process.env });
  const token = await tokenDoWabaPeloCofre({ bd: lote, cofre })(waba);
  // O porque, por entidade: o tipo, se envia e o erro. Nunca o id dela; os algarismos do texto da Meta saem tapados.
  const espreitar = async (...pedido) => {
    const resposta = await fetch(...pedido);
    const corpo = await resposta.clone().json().catch(() => null);
    const entidades = corpo?.health_status?.entities;
    saida.porque_da_meta = (Array.isArray(entidades) ? entidades : []).map((e) => ({
      tipo: e?.entity_type, envia: e?.can_send_message,
      erros: (Array.isArray(e?.errors) ? e.errors : []).map((x) => [Number(x?.error_code), String(x?.error_description ?? '').replace(/\d/g, '#').slice(0, 200)]),
    }));
    return resposta;
  };
  saida.verdadeira = await lerPagamentoNaMeta({ token, wabaId: waba, versao: versaoDaGraph(process.env), buscar: espreitar });
} catch (e) {
  saida.verdadeira = e?.motivo ?? e?.code ?? e?.name ?? 'Error';
}
const lidas = [];
let comErro = [];
const buscar = async (url) => {
  const id = new URL(String(url)).pathname.split('/').at(-1);
  lidas.push(id);
  const entidade = comErro.includes(id) ? { can_send_message: 'BLOCKED', errors: [{ error_code: 141006 }] } : { can_send_message: 'AVAILABLE' };
  return Response.json({ id, health_status: { can_send_message: 'AVAILABLE', entities: [{ entity_type: 'WABA', id, ...entidade }] } });
};
const nossas = [fechada, aberta];
const doWaba = async (w) => {
  if (!nossas.some((l) => l.marca === w)) throw Object.assign(new Error('x'), { motivo: 'fora_da_medicao' });
  return 'medicao';
};
const sql = await lote.connect();
const volta = async (quem = 'dono') => {
  // «Ja», para as nossas: a volta instalada pode te-las tentado sem um token que sirva.
  await sql.query('UPDATE platform.onboarding_guia SET pagamento_tentado_em = NULL WHERE onboarding_id = ANY($1::uuid[])', [nossas.map((l) => l.caso)]);
  await vigiarPagamentos({ lote: sql, quem, tokenDoWaba: doWaba, buscar, limite: 200 });
};
const ver = async () => (await sql.query(
  `SELECT g.estado AS guia, x.ok, x.evidencia_ref AS porque, k.estado AS canal, k.motivo_restricao AS motivo,
          (SELECT count(*)::int FROM platform.events_outbox e WHERE e.tenant_id = g.tenant_id AND e.tipo = 'channel.updated') AS avisos
     FROM platform.onboarding_guia g JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id
     LEFT JOIN platform.onboarding_gate x ON x.onboarding_id = g.onboarding_id AND x.gate = 'meta_pagamento'
    WHERE g.onboarding_id = ANY($1::uuid[]) ORDER BY array_position($1::uuid[], g.onboarding_id)`, [nossas.map((l) => l.caso)])).rows;
try {
  await sql.query('BEGIN');
  await volta();
  saida.por_dizer = (await ver())[0];
  saida.lidas_por_dizer = lidas.filter((w) => w === fechada.marca).length;
  saida.espera = (await sql.query(SQL_PAGAMENTO_POR_FECHAR)).rows[0].valor;
  await sql.query('ROLLBACK');
  // A palavra do dono escreve-a a aplicacao, pela funcao que a pagina chama.
  await guiaNaBase({ pool: app }).declararPagamento(fechada.caso);
  await sql.query('BEGIN');
  await volta();
  saida.dito = await ver();
  comErro = nossas.map((l) => l.marca);
  await volta();
  saida.com_erro = await ver();
  comErro = [aberta.marca];
  await volta();
  saida.fechada_outra_vez = await ver();
  await volta(null);
  saida.desligada = await ver();
} catch (e) {
  saida.erro = e?.motivo ?? e?.code ?? e?.name ?? 'Error';
} finally {
  await sql.query('ROLLBACK').catch(() => {});
  sql.release();
  await Promise.all([lote.end(), app.end()]);
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

MEDICAO = r'''
LOJA_DA_MEDICAO = "Medicao KAM-544"


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def loja_ficticia(rotulo, fase, estado_da_loja):
    """A loja com o numero ligado e verificado. A que esta por abrir fica em `em_revisao`, para nao sair um SMS ao dono."""
    marca = "medicao-544-%s-%s" % (rotulo, TRACO)
    caso = um("""/*q:loja_ficticia*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('%(f)s', 'convite', '%(loja)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(loja)s', '%(e)s' FROM c RETURNING id),
      k AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref)
            SELECT id, '%(m)s', '%(m)s', 'cloud_only', 'vendedor', 'pme', 'ativo', '%(m)s' FROM t RETURNING tenant_id)
      INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, sincronizado, iniciado_at, numero_ligado_at)
      SELECT c.id, k.tenant_id, 'verificado', '%(m)s', '%(m)s', true, true, now(), now() - interval '2 hours' FROM c, k RETURNING onboarding_id;"""
              % {"loja": LOJA_DA_MEDICAO, "m": marca, "f": fase, "e": estado_da_loja})
    return {"caso": caso, "marca": marca}


def apagar_os_ficticios():
    """So o que tem o nome da medicao, e pela ordem das chaves. As lojas de uma corrida morta tambem saem."""
    casos = "SELECT id FROM platform.onboarding_case WHERE nome_negocio = '%s'" % LOJA_DA_MEDICAO
    lojas = "SELECT id FROM platform.tenants WHERE nome = '%s'" % LOJA_DA_MEDICAO
    sql("/*q:apagar_os_ficticios*/ BEGIN; "
        + "".join("DELETE FROM platform.%s WHERE onboarding_id IN (%s); " % (t, casos)
                  for t in ("onboarding_guia", "onboarding_gate", "onboarding_aviso", "review_case"))
        + "DELETE FROM platform.tenant_channels WHERE tenant_id IN (%s); " % lojas
        + "DELETE FROM platform.onboarding_case WHERE nome_negocio = '%s'; " % LOJA_DA_MEDICAO
        + "DELETE FROM platform.tenants WHERE nome = '%s'; COMMIT;" % LOJA_DA_MEDICAO)


def medir_o_cartao():
    apagar_os_ficticios()
    try:
        lojas = {"fechada": loja_ficticia("fechada", "em_revisao", "onboarding"), "aberta": loja_ficticia("aberta", "activo", "onboarding")}
        feito = no_pod("onboarding-lote", NODE_DO_CARTAO, json.dumps({**lojas, "waba": WABA}))
        try:
            visto = json.loads(feito.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Falhou("o onboarding-lote nao fez a medicao (codigo %d)" % feito.returncode)
        # Nao decide nada: diz o que a Meta verdadeira mostra hoje a esta aplicacao, da conta de ensaio.
        emitir("a conta de ensaio, lida na Meta verdadeira", True, lido=visto.get("verdadeira"), porque=visto.get("porque_da_meta"))
        exigir("a medicao correu ate ao fim", "erro" not in visto, "parou a meio", erro=visto.get("erro"))
        passo = lambda v: [v["guia"], v["ok"], v["porque"]]
        canal = lambda v: [v["canal"], v["motivo"], v["avisos"]]
        exigir("sem o dono dizer nada, nao se le nem se escreve", passo(visto["por_dizer"]) == ["verificado", None, None] and visto["lidas_por_dizer"] == 0,
               "leu ou escreveu", visto=visto["por_dizer"])
        exigir("a espera ve-se", visto["espera"] >= 7200, "a serie nao a conta", segundos=visto["espera"])
        fechada, aberta = visto["dito"]
        exigir("o dono disse e nao ha erro: o passo fecha", passo(fechada) == ["pronto", True, "declarado_sem_erro"], "nao fechou", visto=fechada)
        exigir("a loja aberta sem erro fica como estava", canal(aberta) == ["ativo", None, 0], "mudou", visto=aberta)
        fechada, aberta = visto["com_erro"]
        exigir("com o erro da Meta o passo volta a vermelho", passo(fechada) == ["verificado", False, "erro_de_pagamento"], "ficou verde", visto=fechada)
        exigir("a loja aberta com erro limita-se, e o dono e avisado", canal(aberta) == ["restrito", "payment_method", 1], "outro desfecho", visto=aberta)
        fechada, aberta = visto["fechada_outra_vez"]
        exigir("sem o erro fecha sozinho, e cada loja le-se pela conta dela", passo(fechada) == ["pronto", True, "declarado_sem_erro"]
               and canal(aberta) == ["restrito", "payment_method", 1], "outro desfecho", fechada=fechada, aberta=aberta)
        fechada, aberta = visto["desligada"]
        exigir("desligada a variavel, desfaz-se tudo", passo(fechada) == ["verificado", False, "por_declarar"] and canal(aberta) == ["ativo", None, 2],
               "ficou alguma coisa", fechada=fechada, aberta=aberta)
    finally:
        with a_repor():
            apagar_os_ficticios()
    ficaram = um("/*q:ficaram*/ SELECT count(*) FROM platform.tenants WHERE nome = '%s';" % LOJA_DA_MEDICAO)
    exigir("nada fica", ficaram == "0", "ficaram lojas ficticias", ficaram=ficaram)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("cartao-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_cartao()\n")
    return texto.replace(conversa.ANCORA, f"NODE_DO_CARTAO = {ascii(NODE)}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
