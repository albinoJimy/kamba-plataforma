"""O numero ligado a uma loja comparado com o do dono, em `staging` (KAM-541).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. No Pod do `onboarding-lote`, com as
credenciais, a base e o codigo instalados:

1. a Meta verdadeira diz o numero da loja de ensaio, com o token dela. Sai so a forma, com cada algarismo trocado por 9;
2. tres registos ficticios, com telefones inventados: a volta confirma o certo, prende o errado e deixa por ler o que
   a Meta nao diz. Aqui a resposta da Meta e simulada, porque nenhum dos tres numeros existe;
3. a volta instalada, sozinha, poe o `meta_es` como deve e abre o caso do errado.

**Limites.** O dono de uma loja verdadeira a ligar o numero dele fica por provar ate a aplicacao da Meta estar aprovada
(KAM-102).

**O que muda em `staging`.** Os tres registos, os canais e as lojas ficticias apagam-se no fim. Um numero verdadeiro
que esteja por confirmar nesse momento le-se dez minutos mais tarde, e nada mais lhe acontece. Uma corrida morta a meio
deixa lojas `Medicao KAM-541`, um caso na lista de quem decide e, uma hora depois, o alerta
`numero_da_loja_por_confirmar`: correr a medicao outra vez apaga-os.

`python -m k3s_staging --root .. numero-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `onboarding-lote`. Nunca sai um numero, um token nem uma chave.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const pedido = JSON.parse(texto);
const raiz = process.cwd();
const fonte = (c) => import(raiz + '/packages/core-ts/src/' + c);
const { conferirNumeros, lerNumeroNaMeta } = await fonte('guia/index.ts');
const { DOMINIOS, hmacDe, normalizarTelefone, anelDoPepper } = await fonte('inscricao/index.ts');
const { tokenDoWabaPeloCofre } = await fonte('offboarding/index.ts');
const { EnvSecretProvider, cofreDosTokensDoWaba } = await fonte('secrets/index.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const cofre = new EnvSecretProvider({ ambiente: 'staging' });
const anel = await anelDoPepper(cofre);
const lote = new pg.Pool({ ...opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL ?? '', 'lote'), application_name: 'medicao-kam-541', max: 3 });
let saida;
try {
  if (pedido.passo === 'preparar') {
    saida = { hmac: hmacDe(anel[0], DOMINIOS.telefone, normalizarTelefone(pedido.telefone)).toString('hex') };
  } else if (pedido.passo === 'meta') {
    const { cofre: dosTokens } = await cofreDosTokensDoWaba({ base: cofre, env: process.env });
    const token = await tokenDoWabaPeloCofre({ bd: lote, cofre: dosTokens })(pedido.waba);
    saida = { forma: (await lerNumeroNaMeta({ token, phoneNumberId: pedido.numero })).replace(/\d/g, '9') };
  } else {
    const r = await conferirNumeros({
      lote, anelDoPepper: anel, tokenDoWaba: async () => 'medicao', limite: 50,
      buscar: async (url) => {
        const numero = new URL(String(url)).pathname.split('/').at(-1);
        const display = pedido.respostas[numero];
        return display === undefined ? new Response('{}', { status: 503 }) : Response.json({ id: numero, display_phone_number: display });
      },
    });
    saida = { confirmados: r.confirmados, divergentes: r.divergentes, falhas: r.falhas };
  }
} catch (e) {
  saida = { erro: e?.motivo ?? e?.code ?? e?.name ?? 'Error' };
} finally {
  await lote.end();
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

MEDICAO = r'''
#: Da gama `900 000`: inventados. O errado e outro inventado.
DO_DONO, DE_OUTRO = "+244 900 000 541", "+244 900 000 542"
LOJA_DA_MEDICAO = "Medicao KAM-541"


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def no_lote(**pedido):
    feito = no_pod("onboarding-lote", NODE_DO_NUMERO, json.dumps(pedido))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o onboarding-lote nao fez o passo '%s' (codigo %d)" % (pedido["passo"], feito.returncode))


def registo_ficticio(rotulo, hmac):
    """A loja, o registo, o canal e o guia que uma ligacao deixa. Em `em_revisao`, porque em `aguarda_es` saia um SMS ao dono."""
    marca = "medicao-541-%s-%s" % (rotulo, TRACO)
    return um("""/*q:registo_ficticio*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('em_revisao', 'convite', '%(loja)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                decode('%(h)s', 'hex')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(loja)s', 'onboarding' FROM c RETURNING id),
      k AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref)
            SELECT id, '%(m)s', '%(m)s', 'cloud_only', 'vendedor', 'pme', 'restrito', '%(m)s' FROM t RETURNING tenant_id)
      INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, sincronizado, iniciado_at, numero_ligado_at)
      SELECT c.id, k.tenant_id, 'subscrito', '%(m)s', '%(m)s', true, now(), now() FROM c, k RETURNING onboarding_id;"""
              % {"loja": LOJA_DA_MEDICAO, "m": marca, "h": hmac}), marca


def visto_no_guia(caso):
    return sql("/*q:visto_no_guia*/ SELECT g.estado, coalesce(g.motivo, ''), g.numero_confirmado, coalesce(x.ok::text, ''), "
               "(SELECT count(*) FROM platform.review_case r WHERE r.onboarding_id = g.onboarding_id AND r.tipo = 'es_falhado') "
               "FROM platform.onboarding_guia g LEFT JOIN platform.onboarding_gate x ON x.onboarding_id = g.onboarding_id AND x.gate = 'meta_es' "
               "WHERE g.onboarding_id = '%s';" % caso)[0]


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


def medir_o_numero_da_loja():
    lido = no_lote(passo="meta", waba=WABA, numero=TELEFONE_ID)
    exigir("a Meta diz o numero, com o token da loja", bool(lido.get("forma")), "a leitura verdadeira falhou", **lido)
    apagar_os_ficticios()
    try:
        hmac = no_lote(passo="preparar", telefone=DO_DONO)["hmac"]
        certo, errado, calado = (registo_ficticio(r, hmac) for r in ("certo", "errado", "calado"))
        respostas = {certo[1]: DO_DONO, errado[1]: DE_OUTRO}
        # A volta instalada tambem os ve, sem token que sirva: se os leu primeiro, poe-se a hora para tras e repete-se.
        for _ in range(3):
            sql("/*q:para_tras*/ UPDATE platform.onboarding_guia SET numero_tentado_at = now() - interval '11 minutes' "
                "WHERE onboarding_id IN ('%s', '%s', '%s') AND estado = 'subscrito';" % (certo[0], errado[0], calado[0]))
            no_lote(passo="conferir", respostas=respostas)
            if visto_no_guia(certo[0])[2] == "t" and visto_no_guia(errado[0])[0] == "falhado":
                break
        esperar(lambda: visto_no_guia(certo[0])[3] == "true" and visto_no_guia(errado[0])[3:] == ["false", "1"], 180)
        visto = visto_no_guia(certo[0])
        exigir("o numero do dono confirma-se, e o passo fecha", visto == ["verificado", "", "t", "true", "0"], "nao fechou", visto=visto)
        visto = visto_no_guia(errado[0])
        exigir("o numero de outro prende, e abre um caso", visto == ["falhado", "numero_divergente", "f", "false", "1"], "nao prendeu", visto=visto)
        visto = visto_no_guia(calado[0])
        exigir("sem resposta nada muda", visto == ["subscrito", "", "f", "", "0"], "mudou", visto=visto)
    finally:
        with a_repor():
            apagar_os_ficticios()
    ficaram = um("/*q:ficaram*/ SELECT count(*) FROM platform.tenants WHERE nome = '%s';" % LOJA_DA_MEDICAO)
    exigir("nada fica", ficaram == "0", "ficaram lojas ficticias", ficaram=ficaram)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("numero-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_numero_da_loja()\n")
    return texto.replace(conversa.ANCORA, f"NODE_DO_NUMERO = {ascii(NODE)}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
