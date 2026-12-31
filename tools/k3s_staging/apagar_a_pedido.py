"""O pedido de apagamento de um cliente aplica-se aos seis sitios, em `staging` (KAM-576).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas da `carrinho`. Dois clientes ficticios conversam, dao o
nome, guardam um carrinho, tem um ficheiro no armazem e pedem uma pessoa. O primeiro pede para se apagar; o segundo nao.
**Quem apaga e a volta verdadeira do `onboarding-lote`**, de cinco em cinco minutos: aqui so se recuam as datas deste cliente,
para nao esperar um dia pelo fim da conversa com a pessoa, nem dez minutos pelo fecho: essas esperas medem-se em
`db/tests_lote/test_apagamentos.py`. Demora cerca de meia hora, e cabe na reserva.

1. antes de comecar, nao ha outro pedido a andar: com um que seja, para;
2. o cliente pede, toca em «Apagar os dados», e o pedido fica registado **sem se apagar nada** enquanto se fala;
3. a volta apaga nos seis sitios, e o que ele escreveu nao se le em tabela nenhuma, nem no armazem, nem no Chatwoot;
4. o segundo cliente tem tudo como estava, sem contar os avisos que o HND repete a um numero que a Meta recusa;
5. a pessoa volta a escrever antes de o pedido fechar, e e atendida como um contacto novo;
6. o pedido fecha, com seis linhas de prova e seis anuncios.

`python -m k3s_staging --root .. apagar-a-pedido --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

#: No `onboarding-lote`, com a credencial dele. Entrada: `{"tenant", "guardar"}` ou `{"tenant", "chaves"}`.
NODE = r"""
const raiz = process.cwd();
const { armazenamentoDoLote } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { novaChave } = await import(raiz + '/packages/core-ts/src/storage/index.ts');
const { chaveDoContactoNoProvedor } = await import(raiz + '/packages/core-ts/src/modos/index.ts');
let entrada = '';
for await (const p of process.stdin) entrada += p;
const o = JSON.parse(entrada);
const ctx = { tenantId: o.tenant };
const sto = armazenamentoDoLote({ ambiente: 'staging', env: process.env });
let saida;
if (o.guardar) {
  const key = novaChave(ctx, 'media_imagem');
  await sto.put(ctx, key, Buffer.from(o.guardar), { contentType: 'image/jpeg', classe: 'media_imagem', retainUntil: new Date(Date.now() + 86400000) });
  saida = { chave: key, no_chatwoot: chaveDoContactoNoProvedor(o.tenant, o.contacto) };
} else {
  saida = {};
  for (const key of o.chaves) saida[key] = await sto.head(ctx, { key }).then(() => true, (e) => { if (e?.name === 'ObjectoInexistenteError') return false; throw e; });
}
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

#: No Chatwoot. Entrada: `{"chaves": [identificador], "canario": texto}`.
RUBY = """
pedido = JSON.parse(STDIN.read)
puts JSON.generate({ contactos: pedido["chaves"].map { |c| Contact.where(identifier: c).count },
                     conversas: pedido["chaves"].map { |c| Conversation.where(contact_id: Contact.where(identifier: c)).count },
                     canario: Message.where("content LIKE ?", "%" + pedido["canario"] + "%").count })
"""

MEDICAO = r'''
#: Inventados, e diferentes em cada corrida: procuram-se em tudo sem achar os de outra.
CANARIO = "".join(chr(97 + b % 26) for b in secrets.token_bytes(12))
SITIOS = "agr,chatwoot,cofre,dat,idx,sto"


def ultima_linha(feito, quem):
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o %s nao respondeu (codigo %d)" % (quem, feito.returncode))


def no_armazem(**pedido):
    return ultima_linha(no_pod("onboarding-lote", NODE_DO_APAGAR, json.dumps(dict(pedido, tenant=TENANT))), "armazem")


def no_chatwoot(chaves, canario):
    return ultima_linha(kubectl("-n", ESPACO, "exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--",
                                *(ESPEC["lancador"] + ["bundle", "exec", "rails", "runner", RUBY_DO_APAGAR]),
                                entrada=json.dumps({"chaves": chaves, "canario": canario}), tempo=300), "Chatwoot")


def onde_se_le(canario):
    """As tabelas em que o texto aparece, tambem dentro dos octetos. So os nomes saem daqui."""
    tabelas = [l[0] for l in sql(
        "/*q:tabelas*/ SELECT c.oid::regclass::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind = 'r' AND n.nspname IN ('platform', 'servicos', 'lg', 'dat', 'idx');")]
    hexa = canario.encode().hex()
    return sorted(l[0] for l in sql("/*q:canario*/ " + " UNION ALL ".join(
        "SELECT '%s' WHERE EXISTS (SELECT 1 FROM %s l WHERE strpos(l::text, '%s') > 0 OR strpos(l::text, '%s') > 0)"
        % (t, t, canario, hexa) for t in tabelas) + ";"))


def linhas_de(cliente, sem_repeticoes=False):
    """Quantas linhas tem em cada sitio que se apaga. `sem_repeticoes`: a Meta recusa o aviso a um numero ficticio, e o HND
    repete-o ao fim de 1, 5 e 15 minutos. Essas linhas nascem durante a espera pela volta, e nao sao de ninguem lhe mexer."""
    return {l[0]: int(l[1]) for l in sql("/*q:linhas_de*/ " + " UNION ALL ".join(
        "SELECT '%s', count(*) FROM platform.%s WHERE contact_id = '%s'%s" % (
            t, t, cliente.contacto, " AND idempotency_key !~ '%s'" % REPETICAO if sem_repeticoes and t == "outbound_messages" else "")
        for t in ("agent_messages", "agent_replies", "outbound_messages", "saved_carts", "media_assets", "contact_details",
                  "contact_endpoints", "conversations")) + " UNION ALL SELECT 'checkpoints', count(*) FROM lg.checkpoints "
        "WHERE thread_id = '%s:%s';" % (TENANT, cliente.contacto))}


def pedido_de(cliente):
    """`[estado, porque espera, sitios feitos, anuncios]`."""
    linhas = sql(
        "/*q:pedido*/ SELECT d.estado, coalesce(d.espera_motivo, ''), "
        "(SELECT coalesce(string_agg(e.escopo, ',' ORDER BY e.escopo), '') FROM platform.erasure_ledger e WHERE e.dsar_id = d.dsar_id), "
        "(SELECT count(*) FROM platform.events_outbox o WHERE o.tipo = 'privacy.erasure_applied' "
        "AND o.envelope->>'correlacao_id' = d.dsar_id::text) "
        "FROM platform.dsar_requests d WHERE d.contact_id = '%s' AND d.tipo = 'eliminacao';" % cliente.contacto)
    return linhas[0] if len(linhas) == 1 else None


def povoar(cliente, canario):
    """Dados nos seis sitios. Devolve `{chave no armazem, chave no Chatwoot}`."""
    cliente.identificado = True
    cliente.consentir("ola " + canario)
    escrever(cliente, "quero comprar carregador")
    no_com("/internal/save-customer-detail", contact_id=cliente.contacto, campo="nome", resposta="dado", valor="Ensaio " + canario)
    guardado = no_armazem(guardar=canario, contacto=cliente.contacto)
    sql("/*q:ficheiro*/ INSERT INTO platform.media_assets (tenant_id, contact_id, conversation_id, wamid, media_id, classe, estado, "
        "storage_ref, sha256, size, retain_until) SELECT tenant_id, contact_id, id, '%s', 'medicao-576', 'media_imagem', 'armazenado', "
        "'%s', repeat('0', 64), %d, now() + interval '1 day' FROM platform.conversations WHERE contact_id = '%s';"
        % (cliente.wamids[0], guardado["chave"], len(canario), cliente.contacto))
    return guardado


def medir_o_apagamento():
    exigir("o interruptor", flag_do_pod("onboarding-lote", "KAMBA_APAGAR_A_PEDIDO") == "ligada", "esta desligado no onboarding-lote")
    outros = int(um("/*q:outros*/ SELECT count(*) FROM platform.dsar_requests WHERE tipo = 'eliminacao' AND estado <> 'concluido';"))
    exigir("nao ha outro pedido a andar", outros == 0, "ha pedidos por fechar que nao sao desta medicao: ve primeiro de quem sao", outros=outros)
    sai, fica = Cliente(), Cliente()
    canarios = {sai: CANARIO + "a", fica: CANARIO + "b"}
    guardados = {c: povoar(c, canarios[c]) for c in (sai, fica)}
    r = escrever(sai, "apaguem os meus dados")
    r = tocar(sai, r, "Apagar os dados")
    exigir("o pedido regista-se e nada se apaga enquanto se fala", (pedido_de(sai) or [""])[0] == "recebido" and
           linhas_de(sai)["contact_details"] > 0, "nao ha pedido, ou ja faltam dados", pedido=pedido_de(sai), linhas=linhas_de(sai))
    for c in (fica, sai):
        pedir_humano(c)
    esperar_pelos_avisos(", ".join("'%s'" % c.contacto for c in (sai, fica)), min(c.escritas[0] for c in (sai, fica)))
    chaves = [guardados[c]["no_chatwoot"] for c in (sai, fica)]
    antes, todas, la = linhas_de(fica, sem_repeticoes=True), linhas_de(fica), no_chatwoot(chaves, canarios[sai])
    exigir("ha o que apagar em cada sitio", all(linhas_de(sai).values()) and all(antes.values()) and la["contactos"] == [1, 1] and
           all(no_armazem(chaves=[guardados[c]["chave"] for c in (sai, fica)]).values()) and "platform.agent_messages" in onde_se_le(canarios[sai]),
           "falta semear um sitio", linhas=linhas_de(sai), chatwoot=la)
    # So as datas deste cliente: a conversa com a pessoa parou ha dois dias, o Assistente calou-se ha uma hora, e o pedido tem
    # uma hora. Sem recuar as respostas, a volta esperava dez minutos pela ultima, com razao, e a medicao desistia antes dela.
    sql("/*q:recuar*/ BEGIN; UPDATE platform.conversations SET last_inbound_at = last_inbound_at - interval '2 days', "
        "window_expires_at = window_expires_at - interval '2 days', last_human_activity_at = last_human_activity_at - interval '2 days' "
        "WHERE contact_id = '%s'; UPDATE platform.dsar_requests SET recebido_at = recebido_at - interval '1 hour' WHERE contact_id = '%s'; "
        "UPDATE platform.agent_replies SET criado_at = criado_at - interval '1 hour' WHERE contact_id = '%s'; "
        "COMMIT;" % (sai.contacto, sai.contacto, sai.contacto))
    def os_seis():
        time.sleep(5)
        visto = pedido_de(sai)
        return visto if visto and visto[2] == SITIOS else None
    # O Chatwoot pede duas voltas: a primeira tira as conversas, e a segunda o contacto. Sao ate dez minutos, e a folga.
    feito = esperar(os_seis, 780)
    exigir("a volta passa pelos seis sitios", bool(feito), "em treze minutos, duas voltas e a folga, nao acabou", pedido=pedido_de(sai))
    ficou = linhas_de(sai)
    exigir("na base nao ficou nada", not any(ficou.values()), "ficaram linhas", linhas=ficou)
    exigir("o que escreveu nao se le em tabela nenhuma", onde_se_le(canarios[sai]) == [], "ainda se le", tabelas=onde_se_le(canarios[sai]))
    exigir("o controlo: o do outro le-se", "platform.agent_messages" in onde_se_le(canarios[fica]), "a procura nao procura")
    armazem = no_armazem(chaves=[guardados[c]["chave"] for c in (sai, fica)])
    exigir("no armazem saiu um ficheiro e ficou o outro", list(armazem.values()) == [False, True], "nao e o que devia", visto=armazem)
    la = no_chatwoot(chaves, canarios[sai])
    exigir("no Chatwoot saiu um contacto e ficou o outro", la["contactos"] == [0, 1] and la["conversas"][0] == 0 and la["canario"] == 0,
           "nao e o que devia", visto=la)
    depois, agora = linhas_de(fica, sem_repeticoes=True), linhas_de(fica)
    exigir("o outro cliente tem tudo", depois == antes and agora["outbound_messages"] >= todas["outbound_messages"],
           "mexeu-se em quem nao pediu", antes=antes, depois=depois,
           avisos_repetidos=agora["outbound_messages"] - todas["outbound_messages"])
    volta = Cliente()
    volta.numero, volta.bsuid = sai.numero, sai.bsuid
    volta.consentir("voltei, tem carregadores?")
    exigir("quem volta e um contacto novo, e tem resposta", volta.contacto != sai.contacto, "e o mesmo contacto")
    # O fecho espera dez minutos depois do cofre, por uma mensagem que venha a caminho. Quem volta ja voltou: recua-se a hora.
    sql("/*q:recuar_o_cofre*/ UPDATE platform.erasure_ledger SET aplicado_at = aplicado_at - interval '10 minutes' "
        "WHERE escopo = 'cofre' AND contact_id = '%s';" % sai.contacto)
    def fechado():
        time.sleep(5)
        visto = pedido_de(sai)
        return visto if visto and visto[0] == "concluido" else None
    fim = esperar(fechado, 600)
    exigir("o pedido fecha com seis provas e seis anuncios", fim == ["concluido", "", SITIOS, "6"], "nao fechou", pedido=pedido_de(sai))
    exigir("fechar nao tocou em quem voltou", linhas_de(volta)["agent_messages"] > 0, "apagou o contacto novo", linhas=linhas_de(volta))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("apagar-a-pedido: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_apagamento()\n")
    codigos = f"NODE_DO_APAGAR = {NODE!r}\nRUBY_DO_APAGAR = {RUBY!r}\n"
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + codigos + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`). So em `staging`: apaga."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=2600, em_directo=True)
