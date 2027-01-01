"""Doze clientes a escrever ao mesmo tempo a mesma loja, em `staging` (KAM-625).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa os contactos sinteticos no fim. Nao compra nem muda nada na loja.

1. um cliente sozinho pergunta por um artigo: a espera dele e o termo de comparacao;
2. doze clientes, que ja aceitaram a conversa, perguntam o mesmo no mesmo instante, e **todos** tem a resposta certa;
3. cada resposta chega ao envio;
4. nenhum turno ficou sem ligacao a base, e cada Pod do AGR grava o estado por duas ou tres ligacoes, nunca mais;
5. o traco diz quanto esperou a metade e o ultimo, quantos turnos esperaram por vaga, e a carga do no antes e depois.

**A espera regista-se, e nao reprova**: nao ha limite decidido. Conta-se do instante em que os webhooks saem, dentro do Pod do
GWY, ate a resposta estar escrita e ate nascer o envio. O relogio do Pod e o da base sao o do mesmo no. A entrega da Meta fica
de fora: os numeros sao ficticios, e ela recusa-os.

`python -m k3s_staging --root .. varios-clientes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

#: No GWY, pelo lancador: assina cada corpo com o *app secret* do Pod e manda-os todos de uma vez. Saida: a hora em que
#: comecou e os estados HTTP, ou `SEM` sem o segredo.
NODE_RAJADA = """
import { createHmac } from 'node:crypto';
let t = '';
for await (const p of process.stdin) t += p;
const segredo = process.env.@APP@ || '';
if (!segredo) { process.stdout.write('SEM'); process.exit(0); }
const pedidos = JSON.parse(t).map((corpo) => [corpo, 'sha256=' + createHmac('sha256', segredo).update(corpo).digest('hex')]);
const inicio = Date.now();
const estados = await Promise.all(pedidos.map(([body, assinatura]) => fetch('http://127.0.0.1:' + process.env.PORT + '/wa/webhook', {
  method: 'POST', body, headers: { 'content-type': 'application/json', 'x-hub-signature-256': assinatura },
}).then((r) => r.status, () => 0)));
process.stdout.write(JSON.stringify({ inicio, estados }));
""".replace("@APP@", jornada.APP_SECRET)

MEDICAO = r'''
import collections, os

CLIENTES = 12
PERGUNTA = "quanto custa o carregador de parede?"
#: Os dois minutos que um turno pode esperar por vaga (`PRAZO_DA_VAGA_MS`, no shim), e mais um.
ESPERA_DA_RAJADA = 180
#: `VIAS`, no `checkpointer.py` do AGR.
VIAS = 3


def mandar_ao_mesmo_tempo(juntos):
    """Uma mensagem de cada cliente, todas no mesmo instante. Devolve o instante, em milissegundos."""
    relogio = um("/*q:relogio*/ SELECT clock_timestamp();")
    corpos = []
    for c in juntos:
        wamid = "wamid." + base64.urlsafe_b64encode(secrets.token_bytes(18)).decode().rstrip("=")
        c.escritas.append(relogio)
        c.wamids.append(wamid)
        corpos.append(corpo_do_webhook(c.numero, c.bsuid, wamid, int(time.time()),
                                       {"type": "text", "text": {"body": PERGUNTA}}, WABA, TELEFONE_ID))
    feito = no_pod("gwy", NODE_RAJADA, json.dumps(corpos))
    try:
        dado = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("a rajada nao saiu do GWY (codigo %d)" % feito.returncode)
    if dado["estados"] != [200] * len(juntos):
        raise Falhou("o GWY nao aceitou todos os webhooks: %s" % dado["estados"])
    return dado["inicio"]


def respondidos(juntos, inicio):
    """`{contacto: (ms ate a resposta, ms ate nascer o envio ou None, se e a resposta certa, quantas)}`."""
    linhas = sql(
        "/*q:rajada*/ WITH r AS (SELECT contact_id, min(criado_at) AS em, bool_or(position('Carregador de parede' in texto) > 0) "
        "AS certa, count(*) AS quantas FROM platform.agent_replies WHERE tenant_id = '%(t)s' AND contact_id IN (%(c)s) "
        "AND criado_at >= to_timestamp(%(i)d / 1000.0) AND chave NOT LIKE '%%:notificar_cliente%%' GROUP BY 1), "
        "s AS (SELECT contact_id, min(created_at) AS em FROM platform.outbound_messages WHERE tenant_id = '%(t)s' "
        "AND contact_id IN (%(c)s) AND created_at >= to_timestamp(%(i)d / 1000.0) GROUP BY 1) "
        "SELECT r.contact_id, round(extract(epoch FROM r.em) * 1000) - %(i)d, "
        "coalesce((round(extract(epoch FROM s.em) * 1000) - %(i)d)::text, ''), r.certa, r.quantas "
        "FROM r LEFT JOIN s USING (contact_id);"
        % {"t": TENANT, "c": ", ".join("'%s'" % c.contacto for c in juntos), "i": inicio})
    return {l[0]: (int(l[1]), int(l[2]) if l[2] else None, l[3] == "t", int(l[4])) for l in linhas}


def resumo(ms):
    ms = sorted(ms)
    return {"mediana_ms": ms[len(ms) // 2], "ultimo_ms": ms[-1]} if ms else None


def rajada(rotulo, juntos):
    inicio = mandar_ao_mesmo_tempo(juntos)

    def todos():
        vistos = respondidos(juntos, inicio)
        return vistos if len(vistos) == len(juntos) and all(v[1] is not None for v in vistos.values()) else None

    vistos = esperar(todos, ESPERA_DA_RAJADA) or respondidos(juntos, inicio)
    sairam = [v[1] for v in vistos.values() if v[1] is not None]
    certas = sum(v[2] for v in vistos.values())
    emitir(rotulo, True, clientes=len(juntos), responderam=len(vistos), certas=certas, com_envio=len(sairam),
           mais_de_uma_resposta=sum(v[3] > 1 for v in vistos.values()), ate_a_resposta=resumo([v[0] for v in vistos.values()]),
           ate_ao_envio=resumo(sairam), esperas_ms=sorted(v[0] for v in vistos.values()))
    exigir(rotulo + ": todos com resposta", len(vistos) == len(juntos), "ficaram clientes sem resposta ao fim de %d s" % ESPERA_DA_RAJADA,
           sem_resposta=sorted(c.contacto for c in juntos if c.contacto not in vistos))
    exigir(rotulo + ": a resposta certa", certas == len(juntos), "a resposta nao fala do artigo", certas=certas)
    exigir(rotulo + ": todas no envio", len(sairam) == len(juntos), "ha respostas escritas que nao chegaram ao envio",
           com_envio=len(sairam))


def registos(deployment, desde):
    """As linhas de cada Pod escritas desde `desde`. Um registo que nao se le nao conta como limpo."""
    linhas = []
    for pod in pods_de(deployment):
        feito = kubectl("-n", ESPACO, "logs", pod, "-c", deployment,
                        "--since=%ds" % (int(time.monotonic() - INICIO) + 60), tempo=60)
        if feito.returncode != 0:
            raise Falhou("o registo de um Pod do %s nao se leu (codigo %d)" % (deployment, feito.returncode))
        for linha in feito.stdout.splitlines():
            try:
                lida = json.loads(linha)
            except ValueError:
                lida = {}
            # Uma linha sem hora (um rasto do Python) nao se sabe de quando e: conta.
            if not isinstance(lida, dict):
                lida = {}
            if lida.get("ts", "9") >= desde:
                linhas.append((linha, lida))
    return linhas


def medir_os_varios_clientes():
    juntos = []
    for _ in range(CLIENTES):
        cliente = Cliente()
        cliente.consentir("ola")
        juntos.append(cliente)
    antes = {d: sorted(pods_de(d)) for d in ("agr", "worker-canal-agr-shim")}
    rajada("um cliente sozinho", juntos[:1])
    time.sleep(5)
    desde, carga = hora(), os.getloadavg()
    rajada("doze ao mesmo tempo", juntos)
    sessoes = [int(l[1]) for l in sql("/*q:vias*/ SELECT client_addr, count(*) FROM pg_stat_activity "
                                      "WHERE application_name = 'kamba-agr:checkpoint' GROUP BY 1;")]
    do_agr, do_shim = registos("agr", desde), registos("worker-canal-agr-shim", desde)
    falhas = collections.Counter(l.get("error_code") or "sem_codigo" for _, l in do_shim if l.get("level") == "error")
    emitir("o que se passou por dentro", True, pods=[len(antes[d]) for d in sorted(antes)], sessoes_do_estado=sessoes,
           turnos_a_espera_de_vaga=sum(l.get("outcome") == "tecto_do_tenant" and l.get("level") == "info" for _, l in do_shim),
           falhas_do_shim=dict(falhas), carga_antes=[round(x, 2) for x in carga], carga_depois=[round(x, 2) for x in os.getloadavg()])
    exigir("os mesmos Pods", antes == {d: sorted(pods_de(d)) for d in antes}, "inconclusivo: um Pod trocou-se a meio")
    exigir("nenhum turno sem ligacao a base", not [1 for texto, _ in do_agr if "SemVagaDeLigacao" in texto],
           "houve turnos sem vaga de ligacao")
    exigir("as ligacoes que gravam o estado", bool(sessoes) and max(sessoes) <= VIAS and max(sessoes) > 1,
           "mais do que tres num Pod, ou uma so: a versao instalada pode nao ser a do KAM-625", sessoes=sessoes)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("varios-clientes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_varios_clientes()\n")
    partes = f"NODE_RAJADA = {NODE_RAJADA!r}\n" + stock.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
