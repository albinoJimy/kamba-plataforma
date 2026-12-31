"""Compras durante uma instalacao inteira em `staging` (KAM-459): o cliente fica com o assistente?

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa os contactos sinteticos no fim. **Comeca-se antes da
instalacao e nao a provoca**: espera que o `com` e o `agr` troquem de imagem.

Quatro clientes pedem o mesmo artigo a vez, um pedido a cada 15 s, e cancelam o carrinho que sair. Nada se confirma:
nao nasce encomenda, nem mudam precos ou stock. No fim conta-se o desfecho de cada pedido e as passagens abertas.

Conta tambem as paragens do `com`, do `idx`, do Chatwoot e do LiteLLM. Reprova com uma passagem aberta, com um pedido
entregue e sem resposta, ou se o `com` parou. E **inconclusiva** se o `com` e o `agr` nao trocaram de imagem dentro do
tempo, ou se a loja nao vendia antes e depois da troca.

**O proxy do modelo (KAM-567).** Um quinto cliente escreve de 15 em 15 s uma frase que so o modelo percebe. Se o `litellm` se
trocar, contam-se as chamadas entre o Pod novo nascer e ficar ele so, pronto: uma que falhe, ou a ultima
frase sem resposta, reprova. Sem troca, com menos de tres chamadas nesse tempo, ou com menos respostas do que frases (o AGR
junta num turno as que lhe chegam juntas), ou se uma frase se tomou por perigo e o cliente passou a uma pessoa a meio da troca, nao prova nada: `provado` fica nulo, e o codigo de saida nao o diz. O gasto do
proxy compara-se com o nosso registo, em todas as lojas, e so se diz: o proxy escreve de 10 a 15 s, e uma diferenca
pequena pode vir dai.

**Limites.** Um pedido que o GWY nao aceitou, por ele proprio estar a ser trocado, conta-se a parte: na vida real a Meta
volta a manda-lo, e aqui nao. Os servicos olham-se de 15 em 15 s: o tempo de paragem tem esse erro, e uma paragem mais
curta pode nao se ver.

`python -m k3s_staging --root .. instalacao --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: O tecto da medicao, com a espera pela instalacao; o `ssh` espera mais, para a limpeza caber.
DURACAO_S = 3000
ESPERA_DO_SSH_S = DURACAO_S + 900
#: A base do LiteLLM (`docker-compose.staging.yml`, `DATABASE_NAME`).
BASE_DO_PROXY = "kamba_litellm"

FUNCOES = r'''
def classificar(texto):
    """O desfecho de um pedido, pela resposta que o AGR lhe deu."""
    if texto is None:
        return "sem_resposta"
    for marca, nome in (("n\u00e3o respondeu agora", "falha_de_momento"), ("ficou como estava", "carrinho_por_actualizar"),
                        ("Total:", "carrinho"), ("passar a conversa", "passagem")):
        if marca in texto:
            return nome
    return "outra"


def veredicto(desfechos, passagens, completa, com_parou):
    """`(passou, porque)` a partir dos desfechos dos pedidos entregues, por ordem, e do numero de passagens."""
    if passagens or "passagem" in desfechos:
        return False, "um cliente foi entregue a uma pessoa"
    if "sem_resposta" in desfechos:
        return False, "um pedido entregue ficou sem resposta"
    if not completa:
        return False, "inconclusivo: a instalacao nao acabou dentro do tempo"
    # Sem carrinhos antes e depois, a loja nao vendia e a medicao nao diz nada da instalacao.
    if not desfechos or desfechos[0] != "carrinho" or desfechos[-1] != "carrinho" or "outra" in desfechos:
        return False, "inconclusivo: a loja nao vendia fora da instalacao"
    if com_parou or "falha_de_momento" in desfechos:
        return False, "ninguem foi entregue a uma pessoa, mas o com parou"
    return True, "o com nao parou e ninguem foi entregue a uma pessoa"


def veredicto_do_proxy(trocou, acabou, chamadas, sem_resposta, ultima_respondida, passagens=0):
    """`(passou, porque)` da troca do litellm; `None` se nao prova nada. `chamadas`: `{resultado: quantas}`."""
    if not trocou:
        return None, "o litellm nao se trocou"
    maus = sorted(nome for nome in chamadas if nome not in ("ok", "ok_fallback"))
    # O tecto gasto e o destino recusado nao sao paragens do proxy.
    if set(maus) - {"budget_exhausted", "destino_negado"}:
        return False, "chamadas falhadas durante a troca: " + ", ".join(maus)
    if passagens:
        return None, "inconclusivo: o cliente do modelo passou a uma pessoa, e o assistente calou-se"
    if not ultima_respondida:
        return False, "a ultima frase ficou sem resposta"
    if maus or sem_resposta > 0:
        return None, "inconclusivo: frases juntas ou por responder (%d), %s" % (sem_resposta, ", ".join(maus) or "sem chamadas falhadas")
    if not acabou or sum(chamadas.values()) < 3:
        return None, "inconclusivo: a troca nao acabou, ou houve menos de tres chamadas"
    return True, "nenhuma chamada falhou enquanto o litellm se trocava"
'''

MEDICAO = r'''
import calendar

PEDIDO = "quero comprar carregador"
CADENCIA_S = 15
VIGIADOS = ("com", "idx", "chatwoot", "litellm")
TROCAM = ("com", "agr")
DEPOIS_S = 120
#: Frases que as regras nao decidem (`frases.py`): cada uma chama o modelo.
#: O `acertar as contas` saiu: a 2026-12-31 o modelo tomou-o por perigo.
DO_MODELO = ("a minha cena ja saiu dai?", "quanto e que cobram pra levar ate ao Kilamba?")


def do_deployment(nome, caminho):
    feito = kubectl("-n", ESPACO, "get", "deployment", nome, "-o", "jsonpath=" + caminho, tempo=30)
    return feito.stdout.strip() if feito.returncode == 0 else None


IMAGEM = "{.spec.template.spec.containers[0].image}"


def trocado(nome, antes):
    """O Deployment ja so tem Pods da imagem nova, e prontos."""
    estado = do_deployment(nome, IMAGEM + "|{.metadata.generation}|{.status.observedGeneration}|{.spec.replicas}|{.status.replicas}|{.status.updatedReplicas}|{.status.readyReplicas}")
    if not estado:
        return False
    imagem, pedida, vista, *contas = estado.split("|")
    # Sem a geracao, logo a seguir ao `apply` as contas ainda eram as do Pod antigo.
    return imagem != antes and pedida == vista and len(set(contas)) == 1


def tentar(accao):
    """A base e o GWY tambem podem estar a ser trocados: `None`, e a volta seguinte tenta outra vez."""
    try:
        return accao()
    except (Falhou, subprocess.TimeoutExpired, ValueError):
        return None


def resposta(cliente, desde, ate=None):
    linhas = sql("/*q:instalacao*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex') FROM platform.agent_replies "
                 "WHERE contact_id = '%s' AND criado_at > '%s' %s ORDER BY criado_at LIMIT 1;"
                 % (cliente.contacto, desde, "AND criado_at <= '%s'" % ate if ate else ""))
    return bytes.fromhex(linhas[0][0]).decode() if linhas else None


def pedir(cliente):
    """Um pedido; devolve a hora dele na base, ou `None` se o GWY nao o aceitou. Cancela o carrinho que sair."""
    antes = len(cliente.escritas)
    try:
        cliente.escrever(PEDIDO)
    except (Falhou, subprocess.TimeoutExpired):
        del cliente.escritas[antes:]
        return None
    desde = cliente.escritas[-1]
    texto = tentar(lambda: esperar(lambda: resposta(cliente, desde), 12))
    if texto and classificar(texto) in ("carrinho", "carrinho_por_actualizar"):
        tentar(lambda: cliente.tocar("cancelar"))
    return desde


def pods_do_proxy():
    """`{nome: (criado, pronto, mandado parar)}` do litellm, pelo relogio do no; `None` se nao se leu."""
    feito = kubectl("-n", ESPACO, "get", "pods", "-l", "app.kubernetes.io/name=litellm", "-o", "json", tempo=30)
    if feito.returncode != 0:
        return None
    vistos = {}
    for pod in json.loads(feito.stdout)["items"]:
        if pod["status"].get("phase") in ("Failed", "Succeeded"):
            continue
        pronto = [c["lastTransitionTime"] for c in pod["status"].get("conditions", []) if c["type"] == "Ready" and c["status"] == "True"]
        meta = pod["metadata"]
        # O `deletionTimestamp` e o fim do prazo: a ordem foi dada o prazo antes.
        fim = meta.get("deletionTimestamp")
        parar = fim and time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(
            calendar.timegm(time.strptime(fim, "%Y-%m-%dT%H:%M:%SZ")) - meta.get("deletionGracePeriodSeconds", 0)))
        vistos[meta["name"]] = (meta["creationTimestamp"], pronto[0] if pronto else None, parar)
    return vistos


def passagens_de(contactos, desde="-infinity"):
    return int(um("/*q:instalacao-passagens*/ SELECT count(*) FROM platform.handoffs h JOIN platform.conversations c "
                  "ON c.id = h.conversation_id WHERE c.contact_id IN (%s) AND h.opened_at >= '%s';" % (contactos, desde)) or 0)


def novo_do_modelo():
    """Um cliente que ja consentiu. Nasce outro se o assistente se calar com o de antes, por o passar a uma pessoa."""
    cliente = Cliente()
    cliente.consentir("ola")
    return cliente


def gastos():
    """`(o que o proxy contou, o que o AGR registou)` desde sempre, em USD; as diferencas e que contam."""
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "--", "psql", "-U", ESPEC["admin"], "-d",
                    "ESPEC_BASE_DO_PROXY", "-v", "ON_ERROR_STOP=1", "-qAt", entrada='SELECT coalesce(sum(spend), 0) FROM "LiteLLM_VerificationToken";', tempo=60)
    nosso = um("/*q:custo*/ SELECT coalesce(sum(custo_usd), 0) FROM dat.llm_call_log;")
    return (float(feito.stdout), float(nosso)) if feito.returncode == 0 else None


def medir_o_proxy(clientes_do_modelo, frases, proxy, antes):
    """Diz as horas da troca, as chamadas durante ela e o gasto. Devolve se passou, ou `None`."""
    velhos, historia, so_o_novo = proxy
    novos = sorted((v[0], nome) for nome, v in historia.items() if nome not in velhos)
    chamadas, sem_resposta = {}, 0
    contactos = ", ".join("'%s'" % c.contacto for c in clientes_do_modelo)
    passagens = 0
    if novos:
        passagens = passagens_de(contactos, novos[0][0])
        fim = so_o_novo or um("/*q:relogio*/ SELECT clock_timestamp();")
        chamadas = {l[0]: int(l[1]) for l in sql(
            "/*q:proxy*/ SELECT resultado, count(*) FROM dat.llm_call_log WHERE tenant_id = '%s' AND ts >= '%s' "
            "AND ts <= '%s'::timestamptz + interval '30 seconds' GROUP BY 1;" % (TENANT, novos[0][0], fim))}
        # Contam-se, e nao se casam uma a uma: com o no carregado, a resposta pode vir depois da frase seguinte.
        lista = ", ".join("('%s'::timestamptz)" % f for _, f in frases) or "(NULL::timestamptz)"
        sem_resposta = int(um(
            "/*q:frases*/ SELECT (SELECT count(*) FROM (VALUES %s) f(hora) WHERE hora >= '%s') - (SELECT count(*) "
            "FROM platform.agent_replies WHERE contact_id IN (%s) AND criado_at >= '%s');"
            % (lista, novos[0][0], contactos, novos[0][0])))
    ultima = not frases or resposta(*frases[-1]) is not None
    passou, porque = veredicto_do_proxy(bool(novos), so_o_novo is not None, chamadas, sem_resposta, ultima, passagens)
    depois = tentar(gastos)
    gasto = {"proxy_usd": round(depois[0] - antes[0], 7), "registo_usd": round(depois[1] - antes[1], 7)} if antes and depois else None
    if gasto and min(gasto.values()) < 0:  # o ciclo do tecto recomecou a meio
        gasto = None
    emitir("o proxy do modelo", passou is not False, provado=passou, porque=porque, chamadas_na_troca=chamadas, frases_a_mais=sem_resposta, passagens=passagens, gasto=gasto,
           pods={nome: {"criado": v[0], "pronto": v[1], "a_parar": v[2]} for nome, v in historia.items()}, so_o_novo=so_o_novo)
    return passou


def medir_a_instalacao():
    imagens = {nome: do_deployment(nome, IMAGEM) for nome in TROCAM}
    if not all(imagens.values()):
        raise Falhou("a imagem do com ou do agr nao se leu")
    pessoas = [Cliente() for _ in range(4)]
    for cliente in pessoas:
        cliente.consentir("ola")
    do_modelo, frases, frases_recusadas = [novo_do_modelo()], [], 0
    historia = tentar(pods_do_proxy) or {}
    if not historia:
        raise Falhou("os Pods do litellm nao se leram")
    velhos, so_o_novo, antes_do_gasto = set(historia), None, tentar(gastos)
    emitir("pronto", True, clientes=len(pessoas))
    pedidos, recusados, acabou, volta = [], 0, None, 0
    paragens, parado = {nome: [] for nome in VIGIADOS}, {}
    inicio = time.monotonic()
    while time.monotonic() - inicio < ESPEC_DURACAO and (acabou is None or time.monotonic() - acabou < DEPOIS_S):
        comeco = time.monotonic()
        for nome in VIGIADOS:
            livre = do_deployment(nome, "{.status.readyReplicas}")
            if livre in ("", "0") and nome not in parado:
                parado[nome] = comeco
                emitir("parou", True, servico=nome, hora=time.strftime("%H:%M:%S", time.gmtime()))
            elif livre not in (None, "", "0") and nome in parado:
                paragens[nome].append(round(comeco - parado.pop(nome)))
                emitir("voltou", True, servico=nome, hora=time.strftime("%H:%M:%S", time.gmtime()),
                       parado_s=paragens[nome][-1])
        agora = tentar(pods_do_proxy)
        historia.update(agora or {})
        a_trocar = agora is None or len(agora) > 1
        if agora and so_o_novo is None and not velhos & set(agora) and any(v[1] for v in agora.values()):
            so_o_novo = tentar(lambda: um("/*q:relogio*/ SELECT clock_timestamp();"))
        if acabou is None and not parado and not a_trocar and all(trocado(nome, imagens[nome]) for nome in TROCAM):
            acabou = time.monotonic()
            emitir("a instalacao trocou o com e o agr", True, hora=time.strftime("%H:%M:%S", time.gmtime()))
        cliente = pessoas[volta % len(pessoas)]
        volta += 1
        desde = pedir(cliente)
        if desde is None:
            recusados += 1
        else:
            pedidos.append((cliente, desde))
        try:
            if do_modelo[-1].modo() != "bot":
                emitir("o cliente do modelo passou a uma pessoa", True, contact_id=do_modelo[-1].contacto)
                do_modelo.append(novo_do_modelo())
            do_modelo[-1].escrever(DO_MODELO[volta % len(DO_MODELO)])
            frases.append((do_modelo[-1], do_modelo[-1].escritas[-1]))
        except (Falhou, subprocess.TimeoutExpired):
            frases_recusadas += 1
        time.sleep(max(0, CADENCIA_S - (time.monotonic() - comeco)))
    for nome, desde_quando in parado.items():
        paragens[nome].append(round(time.monotonic() - desde_quando))
        emitir("ficou parado", False, servico=nome)
    time.sleep(30)
    desfechos = []
    for cliente, desde in pedidos:
        seguinte = min((e for e in cliente.escritas if e > desde), default=None)
        nome = classificar(resposta(cliente, desde, seguinte))
        desfechos.append(nome)
        if nome != "carrinho":
            emitir("pedido", nome in ("falha_de_momento", "carrinho_por_actualizar"), hora=desde, desfecho=nome)
    contactos = ", ".join("'%s'" % c.contacto for c in pessoas)
    passagens = passagens_de(contactos)
    passou, porque = veredicto(desfechos, passagens, acabou is not None, bool(paragens["com"]))
    emitir("a instalacao", passou, porque=porque, passagens=passagens, nao_aceites_pelo_gwy=recusados, frases_nao_aceites=frases_recusadas,
           parados_s=paragens, instalacao_completa=acabou is not None,
           desfechos={d: desfechos.count(d) for d in sorted(set(desfechos))})
    do_proxy = medir_o_proxy(do_modelo, frases, (velhos, historia, so_o_novo), antes_do_gasto)
    if not passou:
        raise Falhou(porque)
    if do_proxy is False:
        raise Falhou("o proxy do modelo falhou durante a troca")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("instalacao: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_instalacao()\n")
    medicao = MEDICAO.replace("ESPEC_DURACAO", str(DURACAO_S)).replace("ESPEC_BASE_DO_PROXY", BASE_DO_PROXY)
    return texto.replace(conversa.ANCORA, FUNCOES + medicao + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(
        transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=ESPERA_DO_SSH_S, em_directo=True
    )
