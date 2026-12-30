"""O conteudo das conversas apaga-se ao fim de 90 dias, em `staging` (KAM-564).

Ferramenta de medicao, nao gate: reusa o guiao do G2. A volta das 03:00 UTC so prova que a tarefa corre: a loja de ensaio
nasceu a 2026-12-07 e nada la dentro tem 90 dias. Aqui dois clientes ficticios conversam e pedem uma pessoa, e as datas
**deles** recuam: 92 dias as do primeiro, que ja venceram, e 90 dias e meio as do segundo, a que falta meio dia.

1. a mesma tarefa, com a mesma imagem e os mesmos segredos, so conta: o que diz que apagaria e o que envelheceu, e **mais
   nada**. Com uma linha a mais que seja, a medicao para antes de apagar;
2. a tarefa corre a serio: em cada tabela sai o do primeiro e fica o do segundo, e o `purge_log` diz os mesmos numeros;
3. o mesmo no Chatwoot, pela volta do `onboarding-lote`.

Com `--so-o-chatwoot` corre so o ponto 3, e na base nada se apaga.

**Apaga a serio**, e por isso a contagem vem primeiro, na base e no Chatwoot. As outras classes da tarefa (eventos, ficheiros,
memoria do assistente parada ha 30 dias) saem umas horas antes das 03:00, em que sairiam na mesma.

**Limites.** O tempo anda pelas datas, e nao pelo relogio. A `draft_decisions`, a `tool_idempotency` e a `tool_audit` levam
linhas ficticias: a ultima nao deixa mudar uma data. As passagens so se medem nos ensaios: a mais recente de cada conversa fica
sempre. Fica uma linha ficticia na `tool_audit`, que a volta das 03:00 leva um ou dois dias depois; uma
medicao que pare a meio deixa duas, e a seguinte conta com elas.

`python -m k3s_staging --root .. purga-das-conversas --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No Pod da tarefa, em vez dela: a volta inteira em `dry_run`, que conta e nao apaga.
SO_CONTAR = """
import os
from dataclasses import replace
from kamba_agr import retencao_diaria
from kamba_core.retencao import jobs
raise SystemExit(1 if jobs.executar(replace(retencao_diaria.montar(os.environ, None), dry_run=True)).sev2 else 0)
"""

#: No `onboarding-lote`: uma volta da purga do Chatwoot, a mesma do processo e com o ambiente dele.
NODE = r"""
const raiz = process.cwd();
const { MetricaDasConversas, conversasDoAtendimento } = await import(raiz + '/services/onboarding-web/src/lote/conversas.ts');
const { opcoesDoConjunto } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const { pathToFileURL } = await import('node:url');
const doServico = createRequire(raiz + '/services/onboarding-web/src/lote.ts');
// A mesma copia que o `conversas.ts` usa: com a do `src`, o segredo que falta era de outra classe, e o servico nao o reconhecia.
const { EnvSecretProvider } = await import(pathToFileURL(doServico.resolve('@kamba/core-ts/secrets')).href);
const pg = doServico('pg');
const lote = new pg.Pool({ ...opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL ?? '', 'lote'), application_name: 'medicao-kam-564', max: 2 });
const vistos = [];
const log = Object.fromEntries(['info', 'warn', 'error'].map((n) => [n, (l) => vistos.push(l.error_code ?? l.outcome)]));
try {
  const portas = await conversasDoAtendimento({ lote, base: new EnvSecretProvider({ ambiente: 'staging' }), env: process.env, log });
  if (portas !== null) await new MetricaDasConversas().volta(portas, log);
} catch (e) {
  vistos.push(e?.code ?? e?.name ?? 'Error');
} finally {
  await lote.end();
}
process.stdout.write('\n' + JSON.stringify(vistos) + '\n');
"""

#: No Chatwoot. Entrada: `{"passagens": {handoffId: dias}, "envelhecer": bool}`. Saida: as que existem, e quantas **outras**, de
#: qualquer conta, ja venceram.
RUBY = """
pedido = JSON.parse(STDIN.read)
nossas = pedido["passagens"].to_h { |id, dias| [id, [Conversation.where("custom_attributes->>'handoffId' = ?", id).to_a, dias]] }
nossas.each_value { |cs, dias| cs.each { |c| c.update_columns(last_activity_at: dias.to_f.days.ago) } } if pedido["envelhecer"]
ids = nossas.values.flat_map { |cs, _| cs.map(&:id) }
puts JSON.generate({ ha: nossas.transform_values { |cs, _| cs.size }, outras: Conversation.where.not(id: ids).where("last_activity_at < ?", 91.days.ago).count })
"""

MEDICAO = r'''
TAREFA = "retencao-e-purga"
#: O prazo conta do fecho da janela de 24 h: 91 dias desde que a mensagem se escreveu.
VENCIDO, POR_VENCER = "92 days", "90 days 12 hours"
MARCA = "medicao-564-" + TRACO
#: Onde esta o que e destes clientes: tabela -> (coluna da data, quais sao).
DE_QUEM = {
    "outbound_messages": ("created_at", "contact_id = '%(contacto)s'"),
    "agent_messages": ("criado_at", "contact_id = '%(contacto)s'"),
    "agent_replies": ("criado_at", "contact_id = '%(contacto)s'"),
    "inbound_events": ("recebido_at", "kind = 'message' AND event_key IN (%(wamids)s)"),
    "draft_decisions": ("criado_at", "thread_id = '%(marca)s' OR thread_id = '%(tenant)s:%(contacto)s'"),
    "tool_idempotency": ("created_at", "key = encode(sha256('%(marca)s'), 'hex')"),
    "tool_audit": ("ts", "turn_id = '%(marca)s'"),
}
#: Estas recebem linhas ficticias, em vez de se lhes mudar a data.
FICTICIAS = ("draft_decisions", "tool_idempotency", "tool_audit")


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def quais(tabela, cliente):
    return DE_QUEM[tabela][1] % {"contacto": cliente.contacto, "tenant": TENANT, "marca": "%s-%s" % (MARCA, cliente.contacto),
                                 "wamids": ", ".join("'%s'" % w for w in cliente.wamids)}


def envelhecer(cliente, idade):
    """So as linhas deste cliente ficticio, e numa transaccao."""
    marca = "%s-%s" % (MARCA, cliente.contacto)
    ordens = ["UPDATE platform.%s SET %s = %s - interval '%s' WHERE %s;" % (t, data, data, idade, quais(t, cliente))
              for t, (data, _) in DE_QUEM.items() if t not in FICTICIAS]
    ordens.append(
        "UPDATE platform.conversations SET last_inbound_at = last_inbound_at - interval '%(i)s', window_expires_at = window_expires_at "
        "- interval '%(i)s', last_human_activity_at = last_human_activity_at - interval '%(i)s' WHERE contact_id = '%(c)s';"
        "INSERT INTO platform.draft_decisions (draft_id, tenant_id, thread_id, turn_seq, turn_id, criado_at) "
        "VALUES (encode(sha256('%(m)s'), 'hex'), '%(t)s', '%(m)s', 1, '%(m)s', now() - interval '%(i)s');"
        "INSERT INTO platform.tool_idempotency (key, tenant_id, tool, args_hash, created_at) "
        "VALUES (encode(sha256('%(m)s'), 'hex'), '%(t)s', 'medicao', sha256('%(m)s'), now() - interval '%(i)s');"
        "INSERT INTO platform.tool_audit (tenant_id, contact_id, turn_id, tool, klass, args_hash, status, ts) "
        "VALUES ('%(t)s', '%(c)s', '%(m)s', 'medicao', 'read', sha256('%(m)s'), 'ok', now() - interval '%(i)s');"
        % {"i": idade, "c": cliente.contacto, "t": TENANT, "m": marca})
    sql("/*q:envelhecer*/ BEGIN; " + " ".join(ordens) + " COMMIT;")


def linhas_de(cliente):
    """tabela -> as linhas antigas deste cliente. As de agora (um aviso que saia a meio) nao contam."""
    return {t: int(n) for t, n in sql("/*q:linhas_de*/ " + " UNION ALL ".join(
        "SELECT '%s', count(*) FROM platform.%s WHERE (%s) AND %s < now() - interval '90 days'" % (t, t, quais(t, cliente), data)
        for t, (data, _) in DE_QUEM.items()) + ";")}


def com_as_de_outra_vez(sai):
    """Uma medicao que parou a meio deixa na `tool_audit` a linha ficticia vencida, que so a tarefa pode apagar: conta-se com as desta."""
    sobras = um("/*q:de_outra_vez*/ SELECT count(*) FROM platform.tool_audit WHERE tenant_id = '%s' AND turn_id LIKE 'medicao-564-%%' "
                "AND turn_id NOT LIKE '%s-%%' AND tool = 'medicao' AND ts < now() - interval '91 days';" % (TENANT, MARCA))
    return {**sai, "tool_audit": sai["tool_audit"] + int(sobras)}


def no_purge_log(modo, desde):
    """tabela -> linhas, da classe `conversas`, e o que nao acabou em `ok`."""
    lidas = sql("/*q:purge_log*/ SELECT split_part(tabela, '.', 2), resultado, coalesce(motivo, ''), sum(linhas) FROM platform.purge_log "
                "WHERE classe = 'conversas' AND modo = '%s' AND registado_at >= '%s' GROUP BY 1, 2, 3;" % (modo, desde))
    return {l[0]: int(l[3]) for l in lidas if l[1] == "ok" and int(l[3])}, [l[:3] for l in lidas if l[1] != "ok"]


def do_registo(texto):
    """O que se pode dizer do registo de um Pod que falhou: codigos, o sitio e o nome do erro. Nunca a mensagem, que pode levar valores."""
    visto = []
    for linha in texto.splitlines():
        sitio = re.match(r'  File "([^"]+)", line ([0-9]+)', linha)
        erro = re.match(r"([A-Za-z_][A-Za-z0-9_.]*)(:|$)", linha)
        if sitio:
            visto.append("%s:%s" % sitio.groups())
        elif linha.startswith("{"):
            try:
                lida = json.loads(linha)
                visto.append(" ".join(str(lida[c]) for c in ("outcome", "error_code") if lida.get(c)))
            except ValueError:
                continue
        elif erro and not linha.startswith("Traceback"):
            visto.append(erro.group(1))
    return [v for v in visto if v][-8:]


def correr_a_tarefa(sufixo, codigo=None):
    """A tarefa do `CronJob`, agora, com o molde dela. Com `codigo`, o mesmo Pod corre-o em vez da tarefa. Apaga o `Job` no fim."""
    lido = kubectl("-n", ESPACO, "get", "cronjob", TAREFA, "-o", "json", tempo=60)
    if lido.returncode != 0:
        raise Falhou("a tarefa %s nao se leu" % TAREFA)
    tarefa = json.loads(lido.stdout)
    if tarefa.get("status", {}).get("active"):
        raise Falhou("inconclusivo: a tarefa %s esta a correr agora" % TAREFA)
    nome = "%s-564-%s-%s" % (TAREFA, TRACO, sufixo)
    molde = tarefa["spec"]["jobTemplate"]
    if codigo is not None:
        molde["spec"]["template"]["spec"]["containers"][0]["args"] = ["python", "-c", codigo]
    feito = kubectl("-n", ESPACO, "create", "-f", "-", tempo=60, entrada=json.dumps({
        "apiVersion": "batch/v1", "kind": "Job", "spec": molde["spec"], "metadata": {"name": nome, "namespace": ESPACO}}))
    if feito.returncode != 0:
        raise Falhou("o Job %s nao se criou" % nome)

    def fim():
        time.sleep(2)
        estado = json.loads(kubectl("-n", ESPACO, "get", "job", nome, "-o", "json", tempo=60).stdout or "{}").get("status", {})
        return "ok" if estado.get("succeeded") else "falhou" if estado.get("failed") else None
    try:
        acabou = esperar(fim, 600)
        if acabou != "ok":
            # Antes de o `Job` se apagar: o registo vai com ele, e a 2026-12-30 a causa perdeu-se assim.
            registo = kubectl("-n", ESPACO, "logs", "job/" + nome, "-c", TAREFA, "--tail=60", tempo=60)
            emitir("o registo do Pod que falhou", False, visto=do_registo(registo.stdout), lido=registo.returncode == 0)
        return acabou
    finally:
        with a_repor():
            kubectl("-n", ESPACO, "delete", "job", nome, "--wait=false", tempo=60)


def no_chatwoot(passagens, envelhecer=False):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--",
                    *(ESPEC["lancador"] + ["bundle", "exec", "rails", "runner", RUBY_DA_PURGA]),
                    entrada=json.dumps({"passagens": passagens, "envelhecer": envelhecer}), tempo=300)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Chatwoot nao respondeu (codigo %d)" % feito.returncode)


def medir_a_base(vencido, por_vencer):
    envelhecer(vencido, VENCIDO)
    envelhecer(por_vencer, POR_VENCER)
    sai, fica = linhas_de(vencido), linhas_de(por_vencer)
    exigir("ha o que medir em cada tabela", all(sai.values()) and all(fica.values()), "uma tabela ficou sem linhas", sai=sai, fica=fica)
    esperado = com_as_de_outra_vez(sai)
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    fim = correr_a_tarefa("conta", SO_CONTAR)
    contado, por_fazer = no_purge_log("dry_run", desde)
    exigir("a contagem diz so o que envelheceu", fim == "ok" and contado == esperado and not por_fazer,
           "ha mais do que o cliente ficticio para apagar, ou a contagem falhou: nada se apagou", fim=fim, contado=contado, esperado=esperado, sem_ok=por_fazer)
    exigir("contar nao apaga", (linhas_de(vencido), linhas_de(por_vencer)) == (sai, fica), "faltam linhas depois de so contar")
    esperado = com_as_de_outra_vez(sai)
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    fim = correr_a_tarefa("apaga")
    apagado, por_fazer = no_purge_log("efectiva", desde)
    exigir("a tarefa corre e diz o que apagou", fim == "ok" and apagado == esperado and not por_fazer, "os numeros nao sao os da contagem",
           fim=fim, apagado=apagado, sem_ok=por_fazer)
    exigir("o que venceu saiu", not any(linhas_de(vencido).values()), "ficou conteudo com mais de 91 dias", ficou=linhas_de(vencido))
    exigir("o que falta meio dia para vencer ficou", linhas_de(por_vencer) == fica, "saiu conteudo dentro do prazo", ficou=linhas_de(por_vencer))


def medir_o_chatwoot(vencida, por_vencer):
    # Com 92 dias a volta dizia que se atrasou: ja a de ontem a devia ter levado.
    passagens = {vencida: 91.5, por_vencer: 90.5}
    antes = no_chatwoot(passagens, envelhecer=True)
    exigir("no Chatwoot so venceu a conversa ficticia", antes == {"ha": {vencida: 1, por_vencer: 1}, "outras": 0},
           "ha outras conversas vencidas, ou falta uma das nossas: nada se apagou", visto=antes)
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    feito = no_pod("onboarding-lote", NODE_DA_PURGA, "")
    vistos = (feito.stdout.strip().splitlines() or ["sem resposta"])[-1]
    exigir("a volta do Chatwoot corre", vistos == '["atendimento_purga_em_dia"]', "esta desligada, ou falhou numa loja", registo=vistos)
    # O Chatwoot apaga numa fila dele, depois de responder.
    esperar(lambda: time.sleep(5) or no_chatwoot(passagens)["ha"][vencida] == 0, 120)
    depois = no_chatwoot(passagens)
    exigir("no Chatwoot saiu uma e ficou a outra", depois["ha"] == {vencida: 0, por_vencer: 1}, "nao e o que o prazo manda", visto=depois)
    linhas = sql("/*q:purge_do_chatwoot*/ SELECT resultado, linhas FROM platform.purge_log WHERE classe = 'chatwoot' "
                 "AND registado_at >= '%s';" % desde)
    exigir("o purge_log diz a conversa apagada", linhas == [["ok", "1"]], "o registo nao bate", linhas=linhas)


def medir_a_purga(com_a_base):
    dois = [Cliente(), Cliente()]
    passagens = []
    for cliente in dois:
        cliente.consentir("ola, tem carregadores?")
        passagens.append(pedir_humano(cliente))
    # Um aviso por tratar de uma resposta que a purga levasse acabava na fila de mortos.
    esperar_pelos_avisos(", ".join("'%s'" % c.contacto for c in dois), min(c.escritas[0] for c in dois))
    try:
        if com_a_base:
            medir_a_base(*dois)
        medir_o_chatwoot(*passagens)
    finally:
        with a_repor():
            # Sem a parte da base nao ha nada destes clientes nas duas, e a ordem nao apaga nada.
            for tabela in ("draft_decisions", "tool_idempotency"):
                sql("/*q:arrumar*/ DELETE FROM platform.%s WHERE %s;" % (tabela, " OR ".join("(%s)" % quais(tabela, c) for c in dois)))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], so_o_chatwoot: bool = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("purga-das-conversas: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, f"    medir_a_purga(com_a_base={not so_o_chatwoot})\n")
    codigos = f"SO_CONTAR = {SO_CONTAR!r}\nNODE_DA_PURGA = {NODE!r}\nRUBY_DA_PURGA = {RUBY!r}\n"
    return texto.replace(conversa.ANCORA, codigos + MEDICAO + "\n\n" + conversa.ANCORA)


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--so-o-chatwoot", action="store_true", help="so o ponto 3: a tarefa que apaga na base nao se lanca")


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`). So em `staging`: apaga."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, opcoes.so_o_chatwoot), tempo=2400, em_directo=True)
