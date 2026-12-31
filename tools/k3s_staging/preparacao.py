"""A preparacao da encomenda em `staging` (KAM-406): separada do pagamento, com os avisos ao cliente e o artigo em falta.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as chamadas do painel da `stock` e a compra da `pagamento`. Pede um
ponto de levantamento activo, que a `levantamento` deixa.

1. a flag esta nos tres servicos, e a loja tem um ponto activo;
2. uma encomenda por transferencia, por pagar, nao entra em preparacao; o dono confirma o pagamento, a preparacao comeca
   sozinha, e o aviso de pago di-lo;
3. sem conferir nao fica pronta; na conferencia falta o artigo: o cliente recebe o aviso, pede o reembolso com um toque, o
   segundo toque nao resolve outra vez, e a encomenda nao fica pronta enquanto a loja nao resolve;
4. pronta: o cliente recebe a morada e o horario, e a consulta da conversa diz o mesmo;
5. outra em numerario prepara-se por pagar, e o aviso de pronta diz que se paga ao levantar; paga depois, continua pronta.

**Limites.** As accoes do dono sao as chamadas que o painel faz ao COM: a pagina nao se abre. O pagamento em numerario e um
evento escrito na base, porque a confirmacao pelo dono e do KAM-401. Nao se mede a passagem a um colega sem saidas
activas, que deixava a conversa com uma pessoa, nem o aviso fora da janela de 24 horas, que o WhatsApp recusa.

**O que muda em `staging`.** As tres definicoes voltam ao que eram, em versoes novas. Ficam **duas encomendas sinteticas**
pagas do `stg-carregador`, com os contactos delas: a base nao deixa apaga-las. O dono da loja de ensaio pode receber o
aviso da declaracao. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. preparacao --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-406"
ARTIGO = "stg-carregador"
# O que a medicao precisa ligado na loja de ensaio, e so enquanto corre.
DEFINICOES = {"pagamento.numerario_loja": True, "encomendas.conferencia": True, "encomendas.falta_reembolso": True}


def definicoes():
    return {i["chave"]: i for i in no_com("/internal/store-settings")["itens"] if i["chave"] in DEFINICOES}


def repor_as_definicoes(antes):
    def de(d):
        return {k: (i["valor"], i["daLoja"]) for k, i in d.items()}
    for chave, i in antes.items():
        no_com("/internal/update-store-setting", chave=chave, valor=i["valor"] if i["daLoja"] else None,
               versao=definicoes()[chave]["versao"])
    igual = de(definicoes()) == de(antes)
    emitir("reposicao", igual)
    if not igual:
        raise Falhou("as definicoes nao voltaram ao de antes")


def encomenda_de(cliente, meio):
    """A compra do cliente pela conversa, ate a cobranca nascer. Devolve o id e o numero."""
    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toque = [i for i in ids_de(r, "meio:") if i.split(":")[1] == meio]
    exigir("escolher " + meio, len(toque) == 1, "a pergunta do meio nao o traz", reply_id=r["id"])
    tocar_no_id(cliente, toque[0])
    certo = esperar(lambda: len(do_cliente(cliente)) == 1 and do_cliente(cliente)[0][2], 60)
    exigir("a encomenda em " + meio, bool(certo), "nao ficou uma encomenda com a cobranca dela")
    encomenda, numero = sql("/*q:encomenda*/ SELECT id, numero_publico FROM platform.orders_mirror "
                            "WHERE contact_id = '%s';" % cliente.contacto)[0]
    # A cobranca nasce no PAY, e e o consumidor do COM que diz depois a encomenda que ela existe.
    certo = esperar(lambda: como_esta(encomenda)[0] == "aguarda_pagamento", 90)
    exigir("a encomenda espera o pagamento", bool(certo), "o COM nao soube da cobranca", order_id=encomenda,
           estados=como_esta(encomenda))
    return encomenda, numero


def como_esta(encomenda):
    """`(estado da encomenda, estado da preparacao, versao da preparacao)`, lidos a parte."""
    e, p, v = sql("/*q:como_esta*/ SELECT o.estado, coalesce(p.estado, ''), coalesce(p.version, 0) "
                  "FROM platform.orders_mirror o LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id "
                  "AND p.order_id = o.id WHERE o.id = '%s';" % encomenda)[0]
    return e, p, int(v)


def passo(encomenda, para):
    return no_com("/internal/transition", order_id=encomenda, preparacao=para, expected_version=como_esta(encomenda)[2])


def dar(rotulo, encomenda, para):
    r = passo(encomenda, para)
    exigir(rotulo, r["feito"] and como_esta(encomenda)[1] == para, "o passo nao entrou", order_id=encomenda,
           recusa=r.get("motivo"))


def recusado(rotulo, encomenda, para, motivo):
    antes = como_esta(encomenda)
    r = passo(encomenda, para)
    exigir(rotulo, r.get("motivo") == motivo and como_esta(encomenda) == antes, "devia recusar com " + motivo,
           order_id=encomenda, recusa=r.get("motivo"))


def agora():
    return um("/*q:relogio*/ SELECT clock_timestamp();")


def avisado(rotulo, cliente, desde, *trechos):
    vistos = saida_com(cliente, trechos[0], desde)
    exigir(rotulo, len(vistos) == 1 and all(t in vistos[0] for t in trechos), "o cliente nao recebeu um so aviso certo",
           avisos=len(vistos), falta=[n for n, t in enumerate(trechos) if not vistos or t not in vistos[0]])


def paga_por_transferencia(cliente, morada):
    encomenda, numero = encomenda_de(cliente, "transferencia")
    recusado("por pagar nao se prepara", encomenda, "em_preparacao", "encomenda_nao_prepara")
    escrever(cliente, "ja paguei")
    desde = agora()
    confirmar_como_o_dono(cliente)
    comecou = esperar(lambda: como_esta(encomenda) == ("paga", "em_preparacao", 1), 90)
    exigir("o pagamento comeca a preparacao", bool(comecou), "nao comecou sozinha", order_id=encomenda,
           estados=como_esta(encomenda))
    avisado("o aviso de pago diz que se prepara", cliente, desde, "Valor recebido:", numero, "a ser preparado")
    recusado("sem conferir", encomenda, "pronta", "conferencia_em_falta")
    dar("em conferencia", encomenda, "em_conferencia")

    desde = agora()
    r = no_com("/internal/report-missing-item", order_id=encomenda, linhas=[{"sku": ARTIGO, "qty": 1}])
    exigir("o artigo em falta", r["feito"], "a loja nao o conseguiu registar", recusa=r.get("motivo"))
    falta = r["faltaId"]
    avisado("o aviso do artigo em falta", cliente, desde, "falta isto", numero, "Como prefere fazer?")
    for vez in ("o cliente pede o reembolso", "o segundo toque"):
        r = tocar_no_id(cliente, "falta:pedir_reembolso:" + falta)
        guardado = sql("/*q:falta*/ SELECT resolucao, escolha, resolvida_por FROM platform.order_missing_items WHERE order_id = '%s';"
                       % encomenda)
        exigir(vez, "reembolso ficou registado" in r["texto"] and numero in r["texto"] and
               guardado == [["pedir_reembolso", "pedir_reembolso", "cliente:" + cliente.contacto]], "o toque nao ficou registado uma so vez",
               reply_id=r["id"], faltas=len(guardado))
    recusado("com artigo em falta nao fica pronta", encomenda, "pronta", "artigo_em_falta")
    r = no_com("/internal/resolve-missing-item", falta_id=falta)
    exigir("a loja encontrou o artigo", r["feito"], "a falta nao fechou", recusa=r.get("motivo"))

    desde = agora()
    dar("pronta", encomenda, "pronta")
    avisado("o aviso de pronta", cliente, desde, "pronto para levantar", numero, morada, "Hor\u00e1rio: ")
    r = escrever(cliente, PERGUNTA)
    exigir("a consulta", all(t in r["texto"] for t in (numero, "pronto para levantar", morada)),
           "a conversa nao diz que esta pronta e onde", reply_id=r["id"])


def em_numerario(cliente):
    encomenda, numero = encomenda_de(cliente, "numerario_loja")
    desde = agora()
    dar("em numerario prepara-se por pagar", encomenda, "em_preparacao")
    avisado("o aviso de que se prepara", cliente, desde, "a ser preparado", numero)
    dar("a do numerario em conferencia", encomenda, "em_conferencia")
    desde = agora()
    dar("a do numerario pronta", encomenda, "pronta")
    avisado("pronta e por pagar", cliente, desde, "pronto para levantar", numero, "quando o for levantar")
    antes = como_esta(encomenda)
    # O dono diz que recebeu, pela funcao do WhatsApp dele: sem o registo do pagamento, nao fica paga (KAM-044).
    recebido = sql("/*q:pagar*/ " + dar_tempo("o.id = '%s'" % encomenda) +
                   "SET app.tenant_id = '%s'; SELECT n.decisao, coalesce(n.motivo, '') FROM platform.payment_charges c "
                   "JOIN platform.payment_confirmers p ON p.tenant_id = c.tenant_id AND p.ativo AND p.papel = 'dono' "
                   "CROSS JOIN LATERAL platform.numerario_receber(c.id, p.contact_id, 'medicao-406-%s', c.amount_minor) n "
                   "WHERE c.order_id = '%s' AND c.estado = 'emitida' LIMIT 1;" % (TENANT, TRACO, encomenda))
    exigir("o dono recebe o dinheiro", recebido == [["confirma", ""]], "o recebimento foi recusado, ou a loja nao tem confirmador",
           order_id=encomenda, decisao=recebido)
    esperar(lambda: como_esta(encomenda)[0] == "paga", 90)
    exigir("paga depois de pronta", antes[0] == "aguarda_pagamento" and como_esta(encomenda) == ("paga",) + antes[1:],
           "o pagamento mexeu na preparacao, ou nao entrou", antes=antes, depois=como_esta(encomenda))


def medir_a_preparacao():
    flags = {s: flag_do_pod(s, "COM_PREPARACAO") for s in ("com", "com-pagamentos", "onboarding-web")}
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a flag e o ponto", set(flags.values()) == {"1"} and len(pontos) == 1,
           "falta uma flag, ou a loja nao tem um so ponto activo", flags=flags, pontos=len(pontos))
    antes = definicoes()
    primeiro, segundo = Cliente(), Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        primeiro.consentir("ola")
        paga_por_transferencia(primeiro, " ".join(pontos[0]["endereco"].split()))
        segundo.consentir("ola")
        em_numerario(segundo)
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_as_definicoes(antes)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            for c in [c for c in (primeiro, segundo) if c.contacto and encomendas(c)]:
                clientes.remove(c)
                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("preparacao: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_preparacao()\n")
    # A compra e a confirmacao do dono sao as da `pagamento`; o ACTOR daqui fica por cima.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
