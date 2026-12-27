"""A sincronizacao do WhatsApp de uma loja, em `staging` (KAM-543).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Tres registos ficticios, com o numero
ligado em coexistencia e ja confirmado:

1. a volta **instalada** do `onboarding-lote` abre a sincronizacao dos tres sozinha, e a que ligou ha 24 horas falha;
2. o pedido a Meta corre no Pod do `onboarding-lote`, com o codigo e a base instalados e a resposta dela simulada;
3. os avisos da Meta entram pelo GWY, **assinados com o segredo dele**, e atravessam a fila e o `worker-canal-entrada`;
4. a volta instalada le a base e fecha o guia: `verificado` e o `meta_es` verde nos que acabaram, com e sem historico;
   `falhado`, com `sincronizacao_vencida` no que passou do prazo.

**Limites.** O que a Meta responde ao pedido, e a forma dos avisos dela com um numero verdadeiro, ficam por provar ate a
aplicacao estar aprovada (KAM-102).

**O que muda em `staging`.** Os registos, os canais, as lojas ficticias e os avisos apagam-se no fim. Uma loja verdadeira com
um pedido por fazer nesse momento tenta outra vez dez minutos mais tarde. Uma corrida morta a meio deixa lojas
`Medicao KAM-543` e, horas depois, o alerta
`sincronizacao_por_acabar`: correr a medicao outra vez apaga-as.

`python -m k3s_staging --root .. sincronizacao-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `onboarding-lote`. Um numero que nao e dos nossos recebe um 503, e a volta instalada repete-o.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const { numeros } = JSON.parse(texto);
const raiz = process.cwd();
const { sincronizarLojas } = await import(raiz + '/packages/core-ts/src/guia/index.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool({ ...opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL ?? '', 'lote'), application_name: 'medicao-kam-543', max: 3 });
const pedidos = [];
let saida;
try {
  // A volta instalada tambem tenta, sem token que sirva: poe-se a hora para tras aqui, no instante antes de pedir.
  await lote.query(`UPDATE platform.channel_coexistence SET pedido_tentado_em = now() - interval '11 minutes'
    WHERE channel_id IN (SELECT id FROM platform.tenant_channels WHERE waba_id = ANY ($1))`, [numeros]);
  const { falhas } = await sincronizarLojas({
    lote, limite: 50, tokenDoWaba: async () => 'medicao',
    buscar: async (url, opcoes) => {
      const numero = decodeURIComponent(new URL(String(url)).pathname.split('/').at(-2));
      if (!numeros.includes(numero)) return new Response('{}', { status: 503 });
      pedidos.push([numero, JSON.parse(opcoes.body).sync_type]);
      return Response.json({ messaging_product: 'whatsapp', request_id: 'medicao' });
    },
  });
  saida = { pedidos, falhas };
} catch (e) {
  saida = { erro: e?.code ?? e?.name ?? 'Error' };
} finally {
  await lote.end();
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

MEDICAO = r'''
LOJA_DA_MEDICAO = "Medicao KAM-543"
#: O lote passa de minuto a minuto; quatro voltas (*proposta*).
ESPERA_DO_LOTE = 240


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def loja_ligada(rotulo, ha):
    """A loja, o registo, o canal e o guia que uma ligacao em coexistencia deixa. Em `em_revisao`, para nao sair um SMS ao dono."""
    marca = "medicao-543-%s-%s" % (rotulo, TRACO)
    return um("""/*q:loja_ligada*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('em_revisao', 'convite', '%(loja)s', 'mercearia', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(loja)s', 'onboarding' FROM c RETURNING id),
      k AS (INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, origem, estado, token_ref)
            SELECT id, '%(m)s', '%(m)s', 'coexistencia', 'vendedor', 'pme', 'restrito', '%(m)s' FROM t RETURNING tenant_id)
      INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, iniciado_at, numero_ligado_at)
      SELECT c.id, k.tenant_id, 'subscrito', '%(m)s', '%(m)s', true, now(), now() - interval '%(ha)s' FROM c, k RETURNING onboarding_id;"""
              % {"loja": LOJA_DA_MEDICAO, "m": marca, "ha": ha}), marca


def visto_na_loja(caso):
    return sql("/*q:visto_na_loja*/ SELECT g.estado, coalesce(g.motivo, ''), g.sincronizado, coalesce(b.ok::text, ''), "
               "(SELECT count(*) FROM platform.review_case r WHERE r.onboarding_id = g.onboarding_id AND r.tipo = 'es_falhado'), "
               "coalesce(x.estado, ''), coalesce(array_to_string(x.passos_feitos, ' '), ''), coalesce(x.contactos_vistos, -1), "
               "coalesce(x.mensagens_vistas, -1), x.historico_pedido_em IS NOT NULL "
               "FROM platform.onboarding_guia g JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id "
               "LEFT JOIN platform.channel_coexistence x ON x.channel_id = k.id "
               "LEFT JOIN platform.onboarding_gate b ON b.onboarding_id = g.onboarding_id AND b.gate = 'meta_es' "
               "WHERE g.onboarding_id = '%s';" % caso)[0]


def pedir_a_meta(marcas):
    feito = no_pod("onboarding-lote", NODE_DA_SINCRONIZACAO, json.dumps({"numeros": marcas}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o onboarding-lote nao fez o pedido (codigo %d)" % feito.returncode)


def aviso_da_meta(marca, campo, valor):
    """Assinado no Pod do GWY, como todos os avisos do G2."""
    valor = dict({"messaging_product": "whatsapp", "metadata": {"display_phone_number": "999000543001", "phone_number_id": marca}}, **valor)
    corpo = json.dumps({"object": "whatsapp_business_account",
                        "entry": [{"id": marca, "time": int(time.time()), "changes": [{"field": campo, "value": valor}]}]})
    feito = no_pod("gwy", ESPEC["node"], corpo)
    if feito.returncode != 0 or feito.stdout.strip()[-3:] != "200":
        raise Falhou("o GWY nao aceitou o aviso assinado (codigo %d)" % feito.returncode)


def historico(marca, progresso, mensagens):
    aviso_da_meta(marca, "history", {"history": [{
        "metadata": {"phase": 1, "chunk_order": 1, "progress": progresso},
        "threads": [{"id": "999000543002", "messages": [{"id": "m%d" % i, "type": "text", "text": {"body": "x"}} for i in range(mensagens)]}]}]})


def apagar_os_ficticios():
    """So o que tem o nome da medicao, e pela ordem das chaves. As lojas de uma corrida morta tambem saem."""
    casos = "SELECT id FROM platform.onboarding_case WHERE nome_negocio = '%s'" % LOJA_DA_MEDICAO
    lojas = "SELECT id FROM platform.tenants WHERE nome = '%s'" % LOJA_DA_MEDICAO
    sql("/*q:apagar_os_ficticios*/ BEGIN; "
        + "".join("DELETE FROM platform.%s WHERE onboarding_id IN (%s); " % (t, casos)
                  for t in ("onboarding_guia", "onboarding_gate", "onboarding_aviso", "review_case"))
        + "DELETE FROM platform.channel_coexistence WHERE tenant_id IN (%s); " % lojas
        + "DELETE FROM platform.tenant_channels WHERE tenant_id IN (%s); " % lojas
        + "DELETE FROM platform.onboarding_case WHERE nome_negocio = '%s'; " % LOJA_DA_MEDICAO
        + "DELETE FROM platform.inbound_events WHERE waba_id LIKE 'medicao-543-%'; "
        + "DELETE FROM platform.tenants WHERE nome = '%s'; COMMIT;" % LOJA_DA_MEDICAO)


def medir_a_sincronizacao():
    apagar_os_ficticios()
    try:
        completa, recusada, vencida = loja_ligada("completa", "0 s"), loja_ligada("recusada", "0 s"), loja_ligada("vencida", "24 hours")
        esperar(lambda: visto_na_loja(vencida[0])[3] == "false" and all(visto_na_loja(l[0])[0] == "a_sincronizar" for l in (completa, recusada)), ESPERA_DO_LOTE)
        for loja in (completa, recusada):
            visto = visto_na_loja(loja[0])
            exigir("a volta instalada abriu a sincronizacao", visto[0] == "a_sincronizar" and visto[5] == "a_sincronizar", "nao abriu", visto=visto)
        visto = visto_na_loja(vencida[0])
        exigir("a que passou do prazo falhou",
               visto[:6] == ["falhado", "sincronizacao_vencida", "f", "false", "0", "falhado"], "nao falhou", visto=visto)

        # Se a volta instalada se meteu no meio, repete-se.
        pedidos = []
        for _ in range(3):
            feito = pedir_a_meta([completa[1], recusada[1]])
            pedidos += feito.get("pedidos", [])
            if all(visto_na_loja(l[0])[9] == "t" for l in (completa, recusada)):
                break
        esperados = sorted([l[1], t] for l in (completa, recusada) for t in ("smb_app_state_sync", "history"))
        exigir("os contactos e o historico pedem-se uma vez cada", sorted(pedidos) == esperados, "pedidos a mais ou a menos", quantos=len(pedidos),
               falhas=feito.get("falhas", feito.get("erro")))

        aviso_da_meta(completa[1], "smb_app_state_sync", {"state_sync": [
            {"type": "contact", "contact": {"full_name": "Ficticio", "first_name": "F", "phone_number": "999000543002"}, "action": "add"}]})
        historico(completa[1], 100, 2)
        historico(completa[1], 40, 3)
        aviso_da_meta(recusada[1], "history", {"history": [{"errors": [
            {"code": 2593109, "title": "x", "message": "x", "error_data": {"details": "x"}}]}]})
        fechadas = lambda: all(visto_na_loja(l[0])[3] == "true" for l in (completa, recusada))
        esperar(fechadas, ESPERA_DO_LOTE)
        visto = visto_na_loja(completa[0])
        # O lote dos 40 pode chegar depois do fim: conta-se ou nao, e o fecho e o mesmo.
        exigir("com historico, o guia fecha", visto[:6] == ["verificado", "", "t", "true", "0", "sincronizado"] and visto[7] == "1"
               and visto[8] in ("2", "5"), "nao fechou", visto=visto)
        visto = visto_na_loja(recusada[0])
        exigir("sem historico, o guia tambem fecha", visto[:6] == ["verificado", "", "t", "true", "0", "sincronizado_sem_historico"],
               "nao fechou", visto=visto)
    finally:
        with a_repor():
            apagar_os_ficticios()
    ficaram = um("/*q:ficaram*/ SELECT count(*) FROM platform.tenants WHERE nome = '%s';" % LOJA_DA_MEDICAO)
    exigir("nada fica", ficaram == "0", "ficaram lojas ficticias", ficaram=ficaram)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("sincronizacao-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_sincronizacao()\n")
    return texto.replace(conversa.ANCORA, f"NODE_DA_SINCRONIZACAO = {ascii(NODE)}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
