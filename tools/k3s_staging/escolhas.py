"""As escolhas do cliente em `staging` (KAM-458): a compra so com toques, e os toques com o modelo em baixo.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `carrinho`.

1. a flag do tradutor esta ligada em cada Pod do AGR;
2. **para o LiteLLM**: o texto livre recebe o menu de avaria, e o «ver mais», o artigo e a quantidade tocados chegam ao
   resumo. Repoe-no no fim, tambem quando a medicao falha;
3. outro cliente ve as quantidades de um artigo, pergunta por outro e toca na quantidade antiga: o resumo e do primeiro;
4. outro toca no artigo, na quantidade e no «Confirmar»: nasce uma encomenda do artigo tocado, e o segundo toque no mesmo
   «Confirmar» nao cria outra;
5. o registo contou as respostas por toque.

**«O segundo» escrito nao se mede aqui.** O tradutor so liga uma resposta escrita a uma lista com `entregue_at`, e a Meta
recusa os envios ao destino sintetico: mede-se num telefone (`docs/evidencia/KAM-458.md`).

**O que muda em `staging`.** O assistente fica sem modelo para toda a loja de ensaio cerca de dois minutos. E fica **uma
encomenda sintetica**, com uma unidade presa e o contacto dela: a base nao deixa apaga-la, e a cobranca manual nao
expira ate ao KAM-403. Os outros contactos limpam-se. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. escolhas --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

#: Os passos, com a espera do LiteLLM a voltar.
TEMPO_S = 1800

MEDICAO = r'''
def ids_de(dada, prefixo):
    return [i for i in dada["opcoes"].values() if i.startswith(prefixo)]


def tocar_no_id(cliente, dada, ident, tipo="list_reply"):
    return tocar(cliente, dada, [t for t, i in dada["opcoes"].items() if i == ident][0], tipo)


def flags_dos_pods():
    """A flag do tradutor em cada Pod do AGR: com um so ligado, o cliente apanha ora um, ora outro."""
    vistas = []
    for pod in pods_de("agr"):
        feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "agr", "--",
                        *(ESPEC["lancador"] + ["/bin/sh", "-c", 'printf %s "$KAMBA_TRADUTOR_DE_ESCOLHAS"']),
                        entrada="", tempo=60)
        vistas.append(feito.stdout.strip() if feito.returncode == 0 else None)
    return vistas


def procurar(cliente):
    """Uma pesquisa com varios resultados: a lista, com o artigo no id."""
    r = escrever(cliente, "que pel\u00edculas tem?")
    exigir("a lista dos artigos", len(ids_de(r, "opt:")) >= 2, "a pesquisa nao trouxe uma lista de artigos",
           reply_id=r["id"], artigos=len(ids_de(r, "opt:")))
    return r


def ate_a_quantidade(cliente, r):
    """KAM-388: com a flag, a quantidade so se pergunta depois do "Comprar"."""
    comprar = ids_de(r, "art:comprar:")
    return tocar_no_id(cliente, r, comprar[0], "button_reply") if comprar else r


def quantidades(rotulo, r, sku):
    """A resposta e a lista de quantidades deste artigo, e so dele."""
    lidos = ids_de(r, "qty:")
    exigir(rotulo, bool(lidos) and all(i.rsplit(":", 1)[0] == "qty:" + sku for i in lidos),
           "nao abriu as quantidades do artigo escolhido", reply_id=r["id"], sku=sku, quantidades=len(lidos))
    return lidos


def resumo(rotulo, r, **visto):
    exigir(rotulo, len(ids_de(r, "confirm:")) == 1 and "Total: " in r["texto"], "nao chegou ao resumo com o Confirmar",
           reply_id=r["id"], **visto)


def encomendado(cliente):
    """O que cada encomenda do cliente reservou: `[(encomenda, sku, unidades)]`."""
    return [tuple(l) for l in sql(
        "/*q:reservado*/ SELECT o.id, r.sku, r.qty FROM platform.orders_mirror o "
        "JOIN platform.stock_reservations r ON r.tenant_id = o.tenant_id AND r.order_id = o.id "
        "WHERE o.contact_id = '%s' ORDER BY o.id, r.line_no;" % cliente.contacto)]


def confirmar(cliente, r, sku):
    """Toca duas vezes no mesmo 'Confirmar': uma encomenda, de uma unidade deste artigo."""
    ident = ids_de(r, "confirm:")[0]
    try:
        tocar_no_id(cliente, r, ident, "button_reply")
        tocar_no_id(cliente, r, ident, "button_reply")
        time.sleep(5)  # as instrucoes de pagamento podem passar pela resposta ao segundo toque
        feitas = encomendas(cliente)
        linhas = [l[1:] for l in encomendado(cliente)]
        exigir("a encomenda", feitas == 1 and linhas == [(sku, "1")],
               "nao nasceu uma so encomenda do artigo escolhido", encomendas=feitas, linhas=linhas, sku=sku)
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza dos outros.
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))


def so_com_toques():
    cliente = Cliente()
    cliente.consentir("ola")
    r = procurar(cliente)
    artigo = ids_de(r, "opt:")[0]
    sku = artigo[len("opt:"):]
    r = ate_a_quantidade(cliente, tocar_no_id(cliente, r, artigo))
    lidos = quantidades("o artigo tocado", r, sku)
    r = tocar_no_id(cliente, r, lidos[0])
    resumo("a quantidade tocada", r, sku=sku)
    confirmar(cliente, r, sku)


def com_uma_quantidade_antiga():
    cliente = Cliente()
    cliente.consentir("ola")
    r = procurar(cliente)
    artigo = ids_de(r, "opt:")[1]
    antiga = ate_a_quantidade(cliente, tocar_no_id(cliente, r, artigo))
    lidos = quantidades("o segundo artigo tocado", antiga, artigo[len("opt:"):])
    r = ate_a_quantidade(cliente, escrever(cliente, "quanto custa o carregador?"))
    quantidades("outro artigo a vista", r, "stg-carregador")
    r = tocar_no_id(cliente, antiga, lidos[0])
    resumo("a quantidade antiga", r)
    exigir("o artigo da quantidade antiga", "Pel\u00edcula" in r["texto"] and "Carregador" not in r["texto"],
           "a quantidade antiga comprou o artigo mostrado depois", reply_id=r["id"])


def escalar_o_modelo(replicas):
    feito = kubectl("-n", ESPACO, "scale", "deployment/litellm", "--replicas=%d" % replicas, tempo=60)
    return feito.returncode == 0


def repor_o_modelo(replicas):
    """Manda repor antes de imprimir seja o que for: com o `ssh` caido, a primeira linha impressa rebenta."""
    mandado = escalar_o_modelo(replicas)
    pronto = kubectl("-n", ESPACO, "rollout", "status", "deployment/litellm", "--timeout=600s", tempo=630)
    ok = mandado and pronto.returncode == 0
    emitir("o modelo reposto", ok, replicas=replicas)
    if not ok:
        raise Falhou("o LiteLLM nao voltou: reponha com `kubectl scale deployment/litellm --replicas=%d`" % replicas)


def com_o_modelo_em_baixo():
    lido = kubectl("-n", ESPACO, "get", "deployment/litellm", "-o", "jsonpath={.spec.replicas}", tempo=60)
    antes = int(lido.stdout.strip() or 0) if lido.returncode == 0 else 0
    if antes < 1:
        raise Falhou("inconclusivo: o LiteLLM ja estava parado, ou nao se leu")
    cliente = Cliente()
    cliente.consentir("ola")
    lista = procurar(cliente)
    mais = ids_de(lista, "mais:")
    exigir("o 'ver mais' na lista", len(mais) == 1, "a lista nao traz o 'ver mais'", reply_id=lista["id"])
    try:
        if not escalar_o_modelo(0) or not esperar(lambda: not pods_de("litellm"), 120):
            raise Falhou("o LiteLLM nao parou")
        r = escrever(cliente, "preciso de uma prenda para a minha mae")
        exigir("o texto livre sem modelo", bool(ids_de(r, "menu:")), "o texto livre nao recebeu o menu de avaria",
               reply_id=r["id"])
        r = tocar_no_id(cliente, lista, mais[0])
        exigir("o 'ver mais' sem modelo", bool(ids_de(r, "opt:") or ids_de(r, "qty:") or ids_de(r, "art:")) and not ids_de(r, "menu:"),
               "o 'ver mais' nao trouxe mais artigos", reply_id=r["id"])
        artigo = ids_de(lista, "opt:")[0]
        r = ate_a_quantidade(cliente, tocar_no_id(cliente, lista, artigo))
        lidos = quantidades("o artigo sem modelo", r, artigo[len("opt:"):])
        r = tocar_no_id(cliente, r, lidos[0])
        resumo("a quantidade sem modelo", r)
        # Sem isto, um LiteLLM que alguem repos a meio dava a prova por feita com o modelo de pe.
        exigir("o modelo continuou parado", not pods_de("litellm"), "o LiteLLM voltou a meio da medicao")
    finally:
        with a_repor():
            repor_o_modelo(antes)


def contagens():
    """O registo do AGR desde o comeco: quantas respostas por pergunta e por forma. Sem texto do cliente."""
    desde = "--since=%ds" % (time.monotonic() - INICIO + 5)
    total = {}
    for pod in pods_de("agr"):
        feito = kubectl("-n", ESPACO, "logs", pod, "-c", "agr", desde, tempo=60)
        for linha in feito.stdout.splitlines():
            try:
                l = json.loads(linha)
            except ValueError:
                continue
            if isinstance(l, dict) and l.get("outcome") == "escolha" and l.get("tenant_id") == TENANT:
                total[l.get("error_code")] = total.get(l.get("error_code"), 0) + 1
    exigir("a contagem", bool(total.get("resultados_toque")) and bool(total.get("quantidades_toque")),
           "o registo nao contou as respostas por toque", contagem=total)


def medir_as_escolhas():
    flags = flags_dos_pods()
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "o tradutor nao esta ligado em todos",
           flags=flags)
    # A que encomenda no fim: se outra falhar, nao ficou encomenda nenhuma.
    com_o_modelo_em_baixo()
    # O disjuntor do AGR fica aberto trinta segundos (`degradacao.PAUSA_MS`): antes disso o texto livre vai ao menu.
    time.sleep(40)
    com_uma_quantidade_antiga()
    so_com_toques()
    contagens()
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("escolhas: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_as_escolhas()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
