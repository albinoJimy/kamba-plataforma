"""O comprovativo pedido com o modelo em baixo, em `staging` (KAM-563), sem por o modelo em baixo.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `pagamento` e da `numerario`.

1. um cliente ficticio encomenda em numerario, e o dono confirma o dinheiro;
2. ele escreve «quero o comprovativo», e a loja responde em modo normal;
3. a **mesma** mensagem corre outra vez, como um turno novo que **nasce** em modo reduzido: o pedido vem com o botao;
4. o toque no botao, tambem em modo reduzido, traz o comprovativo.

**Como se chega ao modo reduzido.** O disjuntor do modelo e por loja, e abri-lo punha a loja inteira assim. Aqui corre um
segundo processo do AGR dentro do Pod dele, com o codigo, os segredos e a base verdadeiros e uma so diferenca: o detector
responde `breaker`. Nao abre porta nenhuma, corre um turno e acaba. O toque entra por ai, e nao pelo webhook. O processo que serve a loja nao muda, e as metricas
dele tambem nao. O que nao se prova e a abertura do disjuntor, que e do KAM-037 e nao deste ticket.

**A memoria.** O segundo processo conta para o limite do Pod. Sem folga num Pod, a medicao para antes de encomendar, e volta
a ver a folga antes de cada turno. O limite proprio do segundo processo reduz o risco para o da loja, e nao o tira: se a
loja crescer ao mesmo tempo, o limite do Pod e dos dois.

**O que muda em `staging`.** A definicao do numerario volta ao que era. Fica **uma encomenda sintetica** paga do
`stg-carregador`, com o contacto dela. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. comprovativo-sem-modelo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-563"

# No Pod do AGR, pelo lancador: um turno, num processo a parte. So sai o desfecho.
TURNO_REDUZIDO = r"""
import asyncio, json, resource, signal, sys, threading
# Quem espera por ele desiste aos 180 s; ele nao fica a correr sozinho no Pod.
signal.alarm(150)
corpo = json.loads(sys.stdin.read())
FOLGA, TECTO = 350 << 20, 200 << 20


def dizer(**linha):
    print(json.dumps(linha), flush=True)


def folga():
    try:
        with open('/sys/fs/cgroup/memory.max') as f:
            maximo = f.read().strip()
        if maximo == 'max':
            return None
        with open('/sys/fs/cgroup/memory.stat') as f:
            ficheiros = dict(l.split() for l in f)['inactive_file']
        with open('/sys/fs/cgroup/memory.current') as f:
            return int(maximo) - int(f.read()) + int(ficheiros)
    except (OSError, KeyError, ValueError):
        return 0


livre = folga()
if livre is not None and livre < FOLGA:
    dizer(recusado='memoria', livre_mib=livre >> 20)
    sys.exit(0)
if not corpo:
    dizer(cabe=True)
    sys.exit(0)
# A pilha de cada fio conta para o limite, mesmo sem se usar.
threading.stack_size(1 << 20)
resource.setrlimit(resource.RLIMIT_DATA, (TECTO, TECTO))

from kamba_agr import __main__ as agr, api_interna, degradacao

motivos, credencial = [], []
rotas = agr.rotas
contar = degradacao.DetectorDeDegradacao.registar_turno


def registar(self, tenant_id, turn_id, motivo):
    motivos.append(motivo)
    return contar(self, tenant_id, turn_id, motivo)


def as_rotas(**portas):
    credencial.append(portas['credencial'])
    return rotas(**portas)


agr.rotas = as_rotas
degradacao.DetectorDeDegradacao.motivo_antes_do_turno = lambda self, tenant_id: degradacao.MOTIVO_BREAKER
degradacao.DetectorDeDegradacao.registar_turno = registar


async def um_turno(app):
    dito = {'estado': None, 'corpo': b''}
    pedido = json.dumps(corpo).encode()
    ambito = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
              'path': '/internal/turn', 'raw_path': b'/internal/turn', 'root_path': '', 'query_string': b'',
              'client': ('127.0.0.1', 0), 'server': ('127.0.0.1', 0),
              'headers': [(b'content-type', b'application/json'),
                          (api_interna.CABECALHO.encode(), credencial[0]().encode())]}

    async def receber():
        return {'type': 'http.request', 'body': pedido, 'more_body': False}

    async def mandar(m):
        if m['type'] == 'http.response.start':
            dito['estado'] = m['status']
        else:
            dito['corpo'] += m.get('body', b'')
    async with app.router.lifespan_context(app):
        await app(ambito, receber, mandar)
    dizer(http=dito['estado'], outcome=json.loads(dito['corpo'] or b'{}').get('outcome'), motivos=motivos,
          pico_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss >> 10)


agr.uvicorn.run = lambda app, **_: asyncio.run(um_turno(app))
sys.exit(agr.main())
"""


def no_agr_a_parte(pod, corpo):
    """Corre o segundo processo e devolve o que ele disse. Sem desfecho, so codigos e o nome da excepcao: o resto nao sai do Pod."""
    feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "agr", "--",
                    *(ESPEC["lancador"] + ["python", "-c", TURNO_REDUZIDO]), entrada=json.dumps(corpo), tempo=180)
    ditas = []
    for linha in feito.stdout.splitlines():
        try:
            dita = json.loads(linha)
        except ValueError:
            continue
        if isinstance(dita, dict):
            ditas.append(dita)
    for dita in ditas:
        if {"http", "recusado", "cabe"} & set(dita):
            return dita
    erros = [d for d in ditas if d.get("level") == "error"] or [{}]
    # Antes de o registo do AGR estar montado, a excepcao sai no `stderr`, e o `kubectl` acrescenta-lhe a linha dele.
    nomes = re.findall(r"^([A-Za-z_.]+(?:Error|Exception|Exit|Interrupt))\b", feito.stderr, re.M)
    return {"codigo": feito.returncode, "outcome": erros[-1].get("outcome"), "error_code": erros[-1].get("error_code"),
            "excepcao": nomes[-1] if nomes else None}


def pod_com_folga():
    """O primeiro Pod do AGR onde o segundo processo cabe."""
    ditos = []
    for pod in pods_de("agr"):
        ditos.append(no_agr_a_parte(pod, {}))
        if ditos[-1].get("cabe"):
            return pod
    raise Falhou("inconclusivo: nenhum Pod do AGR tem memoria livre para o segundo processo: %s" % ditos)


def turno_em_modo_reduzido(cliente, rotulo, **mensagem):
    """Um turno novo do cliente, em modo reduzido. Devolve a resposta **desse turno**: `{id, texto, opcoes}`."""
    conversa, canal_id = sql("/*q:a-conversa*/ SELECT id, channel_id FROM platform.conversations WHERE tenant_id = '%s' "
                             "AND contact_id = '%s' ORDER BY last_inbound_at DESC NULLS LAST LIMIT 1;"
                             % (TENANT, cliente.contacto))[0]
    turno = "wamid.medicao-563-" + secrets.token_hex(8)
    corpo = {"tenant_id": TENANT, "contact_id": cliente.contacto, "conversation_id": conversa, "channel_id": canal_id,
             "wamid": turno, "modo": "bot", "thread_id": TENANT + ":" + cliente.contacto, "vertical": "vendedor", **mensagem}
    cliente.escritas.append(um("/*q:relogio*/ SELECT clock_timestamp();"))
    dito = no_agr_a_parte(pod_com_folga(), corpo)
    exigir(rotulo + ": o turno nasce em modo reduzido", dito.get("http") == 200 and dito.get("outcome") == "executado"
           and dito.get("motivos") == ["breaker"], "o turno nao correu, ou nao nasceu em modo reduzido", dito=dito)
    linhas = sql("/*q:do-turno*/ SELECT reply_id, encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to("
                 "(coalesce(botoes, '[]'::jsonb) || coalesce(lista, '[]'::jsonb))::text, 'UTF8'), 'hex') "
                 "FROM platform.agent_replies WHERE contact_id = '%s' AND chave LIKE '%s:%%' ORDER BY criado_at DESC LIMIT 1;"
                 % (cliente.contacto, turno))
    if not linhas:
        raise Falhou("o turno em modo reduzido nao respondeu")
    # A saida **deste** turno, pela chave dele: um aviso do pagamento que saia agora nao conta.
    saiu = esperar(lambda: [l for l in sql(
        "/*q:saida-do-turno*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
        "WHERE contact_id = '%s' AND idempotency_key LIKE '%s:%%' ORDER BY created_at;" % (cliente.contacto, turno))
        if de(l) in FINAIS] or None)
    exigir(rotulo + ": a resposta sai", bool(saiu), "a resposta deste turno nao saiu", saida=[[l[0], de(l)] for l in saiu or []])
    ident, texto, opcoes = linhas[0]
    return {"id": ident, "texto": " ".join(bytes.fromhex(texto).decode().split()),
            "opcoes": {o["titulo"]: o["id"] for o in json.loads(bytes.fromhex(opcoes).decode())}}


def medir_o_comprovativo_sem_modelo():
    flags = flags_dos_pods("KAMBA_COMPROVATIVO_DA_VENDA")
    exigir("a flag do comprovativo", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    # Antes de encomendar: sem folga, nao fica encomenda nenhuma.
    pod_com_folga()
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(True)
        vista, _ = encomendar_em_numerario(cliente, 1)
        numero = vista[1]
        dado = confirmar_o_dinheiro(vista[3], int(vista[5]), 1)
        exigir("o dono confirma", dado == [["paga", "confirma", ""]], "a confirmacao foi recusada", decisao=dado)
        certa, vista = esperar_pela_ultima(cliente, lambda v: v[2] == "paga")
        exigir("a encomenda paga", certa, "o pagamento nao chegou a encomenda", encomenda=vista)

        r = escrever(cliente, "quero o comprovativo")
        exigir("em modo normal", ids_de(r, "comprovativo:") == ["comprovativo:" + numero], "nao oferece o botao", reply_id=r["id"])
        mensagem = um("/*q:a-mensagem*/ SELECT message_id FROM platform.agent_messages WHERE tenant_id = '%s' "
                      "AND contact_id = '%s' ORDER BY criado_at DESC LIMIT 1;" % (TENANT, cliente.contacto))
        r = turno_em_modo_reduzido(cliente, "o pedido", type="text", message_id=mensagem)
        exigir("em modo reduzido", ids_de(r, "comprovativo:") == ["comprovativo:" + numero] and numero in r["texto"],
               "nao mostra o pedido com o botao", reply_id=r["id"], opcoes=len(r["opcoes"]))
        r = turno_em_modo_reduzido(cliente, "o toque", type="interactive", botao="comprovativo:" + numero)
        exigir("o comprovativo", r["texto"].startswith("Comprovativo do pedido " + numero), "o toque nao o trouxe", reply_id=r["id"])
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_o_numerario(antes)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras).
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("comprovativo-sem-modelo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_comprovativo_sem_modelo()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
