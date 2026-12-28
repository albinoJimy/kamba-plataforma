"""As mensagens-modelo de uma loja nova e os avisos do guia ao dono, em `staging` (KAM-550).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Com o codigo instalado, no Pod do
`onboarding-lote` menos o primeiro passo:

1. a Meta verdadeira lista as mensagens-modelo da conta de ensaio, com o token dela. **So le**: nada se pede. Corre no
   `worker-canal-entrada`, que tem esse token no ambiente; o lote le os das lojas no projecto do Doppler, onde o dela nao esta;
2. quatro lojas ficticias, duas delas na mesma conta. O codigo instalado pede a mensagem uma vez por conta, guarda a
   aprovada, a recusada com o motivo, e bloqueia a que la estava com outro texto. A Meta aqui e simulada;
3. um registo ficticio com a ligacao parada ha treze horas: a volta instalada escreve o aviso, o SMS nao sai porque o
   telefone nao existe, a tentativa conta-se e o guia nao muda.

**Limites.** O lote a ler o token de uma loja no projecto do Doppler fica por provar em `staging`. Criar uma
mensagem-modelo na conta verdadeira de uma loja fica por provar ate a aplicacao da Meta estar aprovada (KAM-102), e so se
faz com a ordem do fundador. O SMS que chega mede-se com a via do KAM-538.

Mede-se com a `KAMBA_TEMPLATES_DA_LOJA` desligada: ligada, a volta instalada tambem trata as lojas ficticias, sem token que
sirva, e a medicao pode reprovar.

**O que muda em `staging`.** So as lojas, os canais e os registos ficticios, que se apagam no fim. Uma corrida morta a
meio deixa lojas `Medicao KAM-550` e os alertas delas: correr a medicao outra vez apaga-as.

`python -m k3s_staging --root .. templates-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `worker-canal-entrada`, sem a base: as referencias do token chegam no pedido. Nunca sai um token.
NODE_DA_META = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const pedido = JSON.parse(texto);
const raiz = process.cwd();
const fonte = (c) => import(raiz + '/packages/core-ts/src/' + c);
const { MODELOS_DA_META, resumoDe, resumoDosComponentes } = await fonte('modelos_da_meta/index.ts');
const { tokenDoWabaPeloCofre } = await fonte('offboarding/index.ts');
const { versaoDaGraph } = await fonte('onboarding/index.ts');
const { EnvSecretProvider, cofreDosTokensDoWaba } = await fonte('secrets/index.ts');
const [modelo] = MODELOS_DA_META;
let saida;
try {
  const { cofre } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente: 'staging' }), env: process.env });
  const token = await tokenDoWabaPeloCofre({ bd: { query: async () => ({ rows: pedido.canais }) }, cofre })(pedido.waba);
  const filtro = new URLSearchParams({ name: modelo.nome, fields: 'id,name,language,status,category,rejected_reason,components', limit: '100' });
  const r = await fetch(`https://graph.facebook.com/${versaoDaGraph(process.env)}/${encodeURIComponent(pedido.waba)}/message_templates?${filtro}`,
    { headers: { authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(10000) });
  const lista = (await r.json().catch(() => null))?.data;
  const t = Array.isArray(lista) ? lista.find((x) => x.name === modelo.nome && x.language === modelo.idioma) : undefined;
  saida = { codigo: r.status, lista: Array.isArray(lista), estado: t?.status ?? 'ausente', categoria: t?.category ?? '',
    texto_aprovado: t === undefined ? null : resumoDosComponentes(t.components) === resumoDe(modelo) };
} catch (e) {
  saida = { erro: e?.motivo ?? e?.code ?? e?.name ?? 'Error' };
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

#: No `onboarding-lote`. A Meta simulada guarda o que lhe pedem em `pedido.contas`, e devolve-o a quem chama. Nunca sai um token.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const pedido = JSON.parse(texto);
const raiz = process.cwd();
const fonte = (c) => import(raiz + '/packages/core-ts/src/' + c);
const { SQL_MODELOS_PARADOS, colunasDosModelos, tratarModelos } = await fonte('modelos_da_meta/index.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool({ ...opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL ?? '', 'lote'), application_name: 'medicao-kam-550', max: 5 });
let saida;
try {
  const contas = pedido.contas;
  const r = await tratarModelos({
    lote, tokenDoWaba: async () => 'medicao', lojas: pedido.lojas,
    buscar: async (url, init) => {
      const conta = contas[new URL(String(url)).pathname.split('/').at(-2)];
      if (init.method === 'GET') return Response.json({ data: conta.tem });
      conta.pedidos += 1;
      if (conta.tem.length > 0) return Response.json({ error: { code: 100, error_subcode: 2388024 } }, { status: 400 });
      const nova = { ...JSON.parse(init.body), id: String(conta.id), status: 'PENDING' };
      conta.tem.push(nova);
      return Response.json({ id: nova.id, status: nova.status, category: nova.category });
    },
  });
  const parados = Object.fromEntries((await lote.query(SQL_MODELOS_PARADOS, colunasDosModelos())).rows.map((l) => [l.motivo, l.quantas]));
  saida = { ...r, contas, parados };
} catch (e) {
  saida = { erro: e?.motivo ?? e?.code ?? e?.name ?? 'Error' };
} finally {
  await lote.end();
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

MEDICAO = r'''
LOJA_DA_MEDICAO = "Medicao KAM-550"


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def no_servico(servico, codigo, **pedido):
    feito = no_pod(servico, codigo, json.dumps(pedido))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o %s nao fez o passo dele (codigo %d)" % (servico, feito.returncode))


def ler_na_meta():
    """As mesmas referencias que a `SQL_TOKENS_DO_WABA` da ao lote."""
    canais = sql("/*q:canais_da_conta*/ SELECT DISTINCT tenant_id::text, token_ref FROM platform.tenant_channels "
                 "WHERE waba_id = '%s' AND token_ref IS NOT NULL AND estado <> 'encerrado' ORDER BY 1, 2;" % WABA)
    return no_servico("worker-canal-entrada", NODE_DA_META_DOS_TEMPLATES, waba=WABA,
                      canais=[{"tenant_id": c[0], "token_ref": c[1]} for c in canais])


def loja_ficticia(rotulo, conta, fase="em_revisao", estado="verificado", sincronizado="true", ha="0 hours"):
    """A loja, o registo, o canal e o guia de quem ja confirmou o numero. O telefone nao se abre: nenhum SMS sai."""
    linha = sql("""/*q:loja_ficticia*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('%(fase)s', 'convite', '%(loja)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(loja)s', 'onboarding' FROM c RETURNING id),
      k AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref)
            SELECT id, '%(conta)s', '%(m)s', 'cloud_only', 'vendedor', 'pme', 'restrito', '%(m)s' FROM t RETURNING tenant_id)
      INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, sincronizado, numero_confirmado, iniciado_at, numero_ligado_at)
      SELECT c.id, k.tenant_id, '%(estado)s', '%(m)s', '%(conta)s', %(sinc)s, true, now() - interval '%(ha)s', now() - interval '%(ha)s'
        FROM c, k RETURNING onboarding_id, tenant_id;"""
                % {"loja": LOJA_DA_MEDICAO, "m": "medicao-550-%s-%s" % (rotulo, TRACO), "conta": conta, "fase": fase,
                   "estado": estado, "sinc": sincronizado, "ha": ha})[0]
    return {"caso": linha[0], "loja": linha[1]}


def o_que_ficou(loja):
    return (sql("/*q:o_que_ficou*/ SELECT status, coalesce(motivo, ''), bloqueado_em IS NOT NULL FROM platform.message_templates "
                "WHERE tenant_id = '%s';" % loja["loja"]) or [["sem linha"]])[0]


def aviso_do_guia(loja):
    return (sql("/*q:aviso_do_guia*/ SELECT a.aviso, a.enviado_at IS NULL, a.tentativas > 0, g.estado, "
                "(SELECT count(*) FROM platform.onboarding_aviso o WHERE o.onboarding_id = g.onboarding_id) "
                "FROM platform.onboarding_guia g LEFT JOIN platform.onboarding_aviso a ON a.onboarding_id = g.onboarding_id "
                "WHERE g.onboarding_id = '%s';" % loja["caso"]) or [["sem guia"]])[0]


def apagar_os_ficticios():
    """So o que tem o nome da medicao, e pela ordem das chaves. As lojas de uma corrida morta tambem saem."""
    casos = "SELECT id FROM platform.onboarding_case WHERE nome_negocio = '%s'" % LOJA_DA_MEDICAO
    lojas = "SELECT id FROM platform.tenants WHERE nome = '%s'" % LOJA_DA_MEDICAO
    sql("/*q:apagar_os_ficticios*/ BEGIN; "
        + "".join("DELETE FROM platform.%s WHERE onboarding_id IN (%s); " % (t, casos)
                  for t in ("onboarding_guia", "onboarding_gate", "onboarding_aviso", "review_case"))
        + "".join("DELETE FROM platform.%s WHERE tenant_id IN (%s); " % (t, lojas) for t in ("message_templates", "tenant_channels"))
        + "DELETE FROM platform.onboarding_case WHERE nome_negocio = '%s'; " % LOJA_DA_MEDICAO
        + "DELETE FROM platform.tenants WHERE nome = '%s'; COMMIT;" % LOJA_DA_MEDICAO)


def medir_os_templates_da_loja():
    lido = ler_na_meta()
    exigir("a Meta lista as mensagens-modelo, com o token da loja", lido.get("lista") is True, "a leitura verdadeira falhou", **lido)
    apagar_os_ficticios()
    try:
        contas = {"medicao-550-%s-%s" % (c, TRACO): {"id": n, "tem": [], "pedidos": 0} for n, c in enumerate(("junta", "ma", "velha"), 550)}
        junta, ma, velha = contas
        contas[velha]["tem"] = [{"id": "1", "name": "retomar_conversa", "language": "pt_PT", "status": "APPROVED", "category": "UTILITY",
                                 "components": [{"type": "BODY", "text": "Outro texto."}]}]
        uma, outra = loja_ficticia("uma", junta), loja_ficticia("outra", junta)
        recusada, trocada = loja_ficticia("recusada", ma), loja_ficticia("trocada", velha)
        todas = [x["loja"] for x in (uma, outra, recusada, trocada)]

        def volta(quais):
            # Mais tarde do que qualquer das esperas, para nao parar a medicao uma hora.
            sql("/*q:mais_tarde*/ UPDATE platform.message_templates SET tentado_at = now() - interval '2 days' WHERE tenant_id IN (%s);"
                % ", ".join("'%s'" % x for x in quais))
            r = no_servico("onboarding-lote", NODE_DOS_TEMPLATES, lojas=quais, contas=contas)
            if "contas" not in r:
                raise Falhou("a volta falhou: %s" % r)
            contas.update(r["contas"])
            return r

        volta([uma["loja"], recusada["loja"], trocada["loja"]])
        volta(todas)
        pedidos = {"junta": contas[junta]["pedidos"], "ma": contas[ma]["pedidos"], "velha": contas[velha]["pedidos"]}
        exigir("pede-se uma so vez por conta, e a segunda loja encontra a da primeira", pedidos == {"junta": 1, "ma": 1, "velha": 0},
               "pediu mais ou menos vezes", **pedidos)
        contas[junta]["tem"][0]["status"] = "APPROVED"
        contas[ma]["tem"][0].update(status="REJECTED", rejected_reason="INVALID_FORMAT")
        parados = volta(todas)["parados"]
        visto = [o_que_ficou(uma), o_que_ficou(outra)]
        exigir("a aprovada fica aprovada nas duas lojas", visto == [["approved", "", "f"]] * 2, "nao ficou", visto=visto)
        visto = o_que_ficou(recusada)
        exigir("a recusada guarda o motivo, e o alerta ve-a", visto == ["rejected", "invalid_format", "f"] and parados.get("invalid_format", 0) >= 1,
               "nao guardou", visto=visto, parados=parados)
        visto = o_que_ficou(trocada)
        exigir("um texto que nao e o aprovado fica bloqueado", visto == ["approved", "", "t"] and parados.get("texto_diferente", 0) >= 1,
               "nao bloqueou", visto=visto, parados=parados)

        # Em `aguarda_teste`: em `aguarda_es` o lote instalado avancava-a, e nascia um evento de uma loja que nao existe.
        parada = loja_ficticia("parada", "medicao-550-parada-%s" % TRACO, "aguarda_teste", "a_sincronizar", "false", "13 hours")
        esperar(lambda: aviso_do_guia(parada)[2] == "t", 180)
        visto = aviso_do_guia(parada)
        exigir("o lembrete do guia escreve-se uma vez, o SMS falhado conta-se e o guia nao muda",
               visto == ["sincronizacao_lembrete", "t", "t", "a_sincronizar", "1"], "nao foi assim", visto=visto)
    finally:
        with a_repor():
            apagar_os_ficticios()
    ficaram = um("/*q:ficaram*/ SELECT count(*) FROM platform.tenants WHERE nome = '%s';" % LOJA_DA_MEDICAO)
    exigir("nada fica", ficaram == "0", "ficaram lojas ficticias", ficaram=ficaram)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("templates-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_templates_da_loja()\n")
    return texto.replace(conversa.ANCORA, f"NODE_DOS_TEMPLATES = {ascii(NODE)}\nNODE_DA_META_DOS_TEMPLATES = {ascii(NODE_DA_META)}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
