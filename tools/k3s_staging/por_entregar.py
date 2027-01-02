"""O limite do que os clientes pagaram e ainda nao receberam, em `staging` (KAM-676).

Ferramenta de medicao, nao gate: reusa o guiao do G2, os pagamentos da `reembolsos` e os passos da `saida-e-entrega`.

1. liga a regra so na loja de ensaio, com lugar para uma encomenda e meia, e o painel mostra-o;
2. uma encomenda paga antes ocupa o lugar, e outra ja nao se propoe nem se cria. E do mesmo cliente, e tambem passa o que um so
   pode ter por pagar: cada uma das duas regras prova-se por si em `db/tests/test_por_entregar_schema.py`;
3. a loja marca-a entregue e o cliente diz que nao recebeu: o dinheiro continua preso, o painel diz qual e, e abre-se um caso
   da KAMBA;
4. o dono devolve o valor inteiro num so passo. So quando regista que o devolveu e que o lugar se liberta;
5. uma pessoa da KAMBA responde ao caso, e ele sai da lista.

**A flag `KAMBA_LIMITE_POR_ENTREGAR` fica desligada em `staging`**, de proposito: a loja de ensaio tem encomendas pagas que
ninguem entrega, e com a regra sempre ligada deixava de vender a quem paga antes, que e o que as outras medicoes fazem. Este
guiao escreve o limite na `trust_level`, volta a escreve-lo depois de a entrega o apagar, e repoe-no no fim. O que a flag faz, que e escrever esse limite em todas as lojas, prova-se
em `packages/core-ts/tests_bd/confianca.bd.test.ts`.

**Limites.** O «nao recebi» vai pela rota que o assistente chama; o toque no WhatsApp mede-o a `recebeu`. O dinheiro e um facto
escrito no registo do PAY, e a resposta da KAMBA e a funcao da consola, chamada aqui.

**O que muda em `staging`.** O limite e as definicoes voltam ao que eram. Fica uma encomenda sintetica `reembolsada`, com o
contacto dela e um caso respondido. **Conta como uma disputa contra a loja de ensaio:** duas de pessoas diferentes em 30 dias sao
um sinal de risco, e por isso recusa-se a correr outra vez antes disso. Se parar a meio, pode ficar uma encomenda por entregar ou por
devolver e o caso dela por responder: tambem assim recusa a volta seguinte, e acaba-se no painel e na consola. Nao corras isto
durante uma instalacao.

`python -m k3s_staging --root .. por-entregar --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import (
    aplicar,
    carrinho,
    consulta,
    conversa,
    dados_do_cliente,
    entrega_ao_domicilio,
    entregas,
    jornada,
    numerario,
    pagamento,
    preparacao,
    reembolsos,
    saida_e_entrega,
    stock,
    valores,
)

TEMPO_S = 900

MEDICAO = r'''
ACTOR = "medicao-KAM-676"
ARTIGO = "stg-cabo"
DEFINICOES = {"encomendas.conferencia": True}
#: Chega para tudo o que a loja de ensaio ja tem por entregar, enquanto se le quanto e.
SEM_LIMITE = 9000000000000


def confianca():
    """O tecto de uma encomenda e o limite, como estao; o limite vazio e a regra desligada."""
    return sql("/*q:confianca*/ SELECT tecto_pedido_minor, coalesce(por_entregar_max_minor::text, 'NULL') "
               "FROM platform.trust_level WHERE tenant_id = '%s';" % TENANT)[0]


def por_confianca(tecto, limite):
    """O recalculo diario escreve estes dois. Se correr a meio, o passo seguinte falha e diz-se porque."""
    sql("/*q:limitar*/ UPDATE platform.trust_level SET tecto_pedido_minor = %s, por_entregar_max_minor = %s "
        "WHERE tenant_id = '%s';" % (tecto, limite, TENANT))


def no_painel():
    return no_com("/internal/channel-view")["porEntregar"]


def recusada(rotulo, rota, corpo):
    """O pedido do agente que o COM tem de recusar por causa do limite."""
    corpo = dict(corpo, actor={"kind": "agente", "id": ACTOR}, trace_id="medicao-" + TRACO)
    r = json.loads(no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))
                   .stdout.strip().splitlines()[-1])
    exigir(rotulo, r["http"] == 429 and r["corpo"].get("erro") == "LIMIT_EXCEEDED", "nao recusou pelo limite", http=r["http"])


def preso_em(rotulo, quanto, motivo, **esperado):
    visto = no_painel()
    certo = int(visto["presoMinor"]) == quanto and all(visto[k] == v for k, v in esperado.items())
    exigir(rotulo, certo, motivo, preso=visto["presoMinor"], esperado=quanto, queixas=len(visto["naoRecebidas"]))


def esperar_pelo_recalculo():
    """A entrega recalcula a confianca da loja e, com a flag desligada, apaga o limite que este guiao escreveu."""
    exigir("o recalculo da entrega passou", esperar(lambda: confianca()[1] == "NULL", 60) is True, "nao recalculou em 60 s")


def caso_da_kamba(encomenda):
    return esperar(lambda: sql("/*q:queixa*/ SELECT id, estado FROM platform.review_case WHERE tenant_id = '%s' "
                               "AND motivo_codigo = 'nao_recebeu:%s';" % (TENANT, encomenda)), 30)


def responder_ao_caso(caso):
    """Como a consola: le a versao do caso e responde a essa. A volta do lote poe-o a frente das pessoas; aqui nao se espera por ela."""
    linhas = sql("/*q:responder*/ UPDATE platform.review_case SET estado = 'aberto', fila_at = now(), "
                 "sla_alerta_at = now() + interval '1 hour', sla_due_at = now() + interval '2 hours' WHERE id = '%s' "
                 "AND estado = 'em_triagem_automatica'; BEGIN; SET LOCAL app.tenant_id = '%s'; "
                 "SELECT platform.revisao_caso_responder('%s', 'nao_entregou', 'medicao do KAM-676 em staging', '%s', "
                 "(SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = '%s')); COMMIT;" % (caso, TENANT, caso, ACTOR, caso))
    exigir("a KAMBA responde ao caso", linhas[-1:] == [["entrega_por_provar"]], "a resposta nao entrou", desfecho=linhas[-1:])


def no_limite(cliente, tecto):
    rascunho = {"contact_id": cliente.contacto, "draft_id": "medicao-676-" + TRACO, "draft_version": 1,
                "entrega_modo": "levantamento", "linhas": [{"sku": ARTIGO, "qty": 1}]}
    v = no_com_como("agente", "/internal/propose-cart", **rascunho)
    total = int(v["total_minor"])
    # Proposta antes de o lugar se encher: e o cliente que toca em confirmar tarde demais.
    outra = dict(rascunho, draft_id="medicao-676-b-" + TRACO)
    segunda = no_com_como("agente", "/internal/propose-cart", **outra)
    por_confianca(tecto, SEM_LIMITE)
    visto = no_painel()
    antes, por_pagar = int(visto["presoMinor"]), int(visto["porPagarMinor"])
    exigir("a loja nao esta parada", visto["parada"] is False, "inconclusivo: ha queixas por decidir nesta loja")
    limite = antes + por_pagar + total + total // 2
    por_confianca(total, limite)
    exigir("o painel mostra o limite", int(no_painel()["limiteMinor"]) == limite, "mostra outro", esperado=limite)

    encomenda = no_com_como("agente", "/internal/create-order", cart_id=v["cart_id"], total_esperado_minor=v["total_minor"],
                            **rascunho)["orderId"]
    clientes.remove(cliente)
    emitir("fica na loja de ensaio", True, order_id=encomenda, contact_id=cliente.contacto)
    exigir_estado("a encomenda que cabe espera o pagamento", encomenda, "aguarda_pagamento")
    recusada("outra ja nao se propoe", "/internal/propose-cart", outra)
    recusada("nem se cria a que ja estava proposta", "/internal/create-order",
             dict(outra, cart_id=segunda["cart_id"], total_esperado_minor=segunda["total_minor"]))
    pagar_pelo_pay(encomenda)
    exigir_estado("a encomenda paga", encomenda, "paga")
    preso_em("o que esta pago conta", antes + total, "o painel nao o conta")

    esperar(lambda: como_esta(encomenda)[1] == "em_preparacao", 60)
    ate_pronta(encomenda)
    marcada("a loja marca-a entregue", encomenda, "entregue", "entregue", recebido_por="cliente")
    esperar_pelo_recalculo()
    por_confianca(total, limite)
    preso_em("entregue e sem resposta continua a contar", antes + total, "libertou-se sem o cliente falar")
    r = no_com("/internal/refund-undelivered", order_id=encomenda)
    exigir("sem queixa nao ha o que devolver", r == {"feito": False, "motivo": "nao_se_queixou"}, "aceitou", recusa=r.get("motivo"))
    dito = no_com_como("agente", "/internal/confirm-receipt", order_id=encomenda, contact_id=cliente.contacto, recebeu=False)
    exigir("o cliente diz que nao recebeu", dito["feito"] is True, "a resposta nao ficou", recusa=dito.get("motivo"))
    preso_em("o nao recebi prende o dinheiro", antes + total, "o valor ou a lista estao errados",
             naoRecebidas=sorted(visto["naoRecebidas"] + [numero_de(encomenda)]))
    caso = caso_da_kamba(encomenda)
    exigir("a KAMBA ve o caso", len(caso or []) == 1, "nao ha um caso da encomenda", order_id=encomenda)

    exigir("o dono devolve tudo", no_com("/internal/refund-undelivered", order_id=encomenda) == {"feito": True}, "recusou")
    exigir_estado("a encomenda por devolver", encomenda, "reembolso_pendente")
    preso_em("ate devolver continua a contar", antes + total, "libertou-se antes do dinheiro")
    devolver("o valor inteiro devolvido", caso_novo("abre-se a devolucao", encomenda, "disputa"))
    exigir_estado("a encomenda reembolsada", encomenda, "reembolsada")
    preso_em("devolvido, deixa de contar", antes, "o lugar nao se libertou")
    responder_ao_caso(caso[0][0])


def numero_de(encomenda):
    return um("/*q:numero*/ SELECT numero_publico FROM platform.orders_mirror WHERE id = '%s';" % encomenda)


def medir_o_por_entregar():
    flags = {f: flag_do_pod("com", f) for f in ("COM_PERGUNTA_SE_RECEBEU", "COM_SAIDA_E_ENTREGA", "COM_REEMBOLSOS_DO_DONO")}
    disputas = int(um("/*q:disputas*/ SELECT count(*) FROM platform.order_state_log WHERE tenant_id = '%s' AND para = 'em_disputa' "
                      "AND em > now() - interval '30 days';" % TENANT)) + len(sql(
        "/*q:por-responder*/ SELECT id FROM platform.review_case WHERE tenant_id = '%s' AND motivo_codigo LIKE 'nao_recebeu:%%' "
        "AND estado NOT IN ('decidido', 'decidido_final');" % TENANT))
    exigir("as flags, e nenhuma disputa em 30 dias", set(flags.values()) == {"1"} and disputas == 0,
           "falta uma flag, ou outra corrida ja deixou uma disputa: a segunda dava um sinal de risco a loja", flags=flags, disputas=disputas)
    definidas, (tecto, limite) = definicoes(), confianca()
    stock_antes = {ARTIGO: oferta(ARTIGO)["stockQuantidade"]}
    if not stock_antes[ARTIGO]:
        raise Falhou("inconclusivo: %s sem stock declarado" % ARTIGO)
    cliente = Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        cliente.consentir("ola")
        no_limite(cliente, tecto)
    finally:
        # O que falhar num nao deixa os outros por repor.
        with a_repor():
            try:
                por_confianca(tecto, limite)
                exigir("o limite de antes", confianca() == [tecto, limite], "a confianca da loja nao voltou ao de antes")
            finally:
                with a_repor():
                    try:
                        repor_as_definicoes(definidas)
                    finally:
                        with a_repor():
                            repor(stock_antes, {ARTIGO: stock_antes[ARTIGO] - 1})
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("por-entregar: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_por_entregar()\n")
    # As pecas da `saida-e-entrega`, pela ordem dela, e as da `reembolsos`; o que e daqui fica por cima.
    partes = (stock, carrinho, consulta, pagamento, dados_do_cliente, entregas, numerario, preparacao, entrega_ao_domicilio,
              saida_e_entrega, reembolsos)
    return texto.replace(conversa.ANCORA, "".join(p.MEDICAO for p in partes) + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
