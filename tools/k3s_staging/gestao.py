"""A gestao das vendas em `staging` (KAM-411): a loja prolonga, corrige e liberta, e o cliente aceita ou recusa.

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `pagamento` e as leituras da `preparacao` e da
`cancelar_encomenda`.

1. a flag esta no `com` e no `onboarding-web`;
2. a loja ve a reserva de uma encomenda por pagar e da-lhe mais uma hora: a cobranca nao muda, e o cliente ouve-o;
3. a loja propoe mais uma unidade: o cliente le como fica, com dois botoes. «Manter como esta» nao muda nada;
4. propoe outra vez, e «Aceitar mudanca» faz nascer uma encomenda, cancela a de antes e deixa so a reserva da nova;
5. o segundo toque responde o mesmo e nao faz outra; a nova recebe a cobranca dela;
6. a loja liberta a nova: cancela-se, o stock volta, o cliente ouve-o, e ela entra nas vendas perdidas sem a corrigida;
7. uma ja paga nao se corrige: devolve-se uma parte, abre-se o caso, e ela continua paga;
8. a ficha do cliente abre-se, e cada passo da loja ficou auditado.

**Limites.** A loja age pela chamada que o painel faz ao COM: as paginas nao se abrem. A entrega que muda, o stock que se
esgota a meio e as recusas estao em `db/tests_entrada/test_gestao_das_vendas.py`.

**O que muda em `staging`.** Ficam **tres encomendas sinteticas** do `stg-carregador`, duas canceladas e uma paga com um
caso de devolucao aberto, e os contactos delas: a base nao deixa apaga-los. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. gestao --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, cancelar_encomenda, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-411"
DEVOLVER_MINOR = 100_000


def linhas_de(encomenda):
    return [tuple(l) for l in sql("/*q:linhas*/ SELECT l ->> 'sku', (l ->> 'qty')::int FROM platform.orders_mirror o, "
                                  "jsonb_array_elements(o.lines_snapshot) l WHERE o.id = '%s';" % encomenda)]


def auditadas(encomenda):
    """As accoes da loja sobre a encomenda, pela ordem em que as fez."""
    return [l[0] for l in sql("/*q:auditoria*/ SELECT action FROM platform.audit_log WHERE entity_id = '%s' "
                              "AND actor_id = '%s' ORDER BY id;" % (encomenda, ACTOR))]


def nascida_de(encomenda):
    """`[(id, numero)]` das encomendas que nasceram de uma versao nova desta."""
    return [tuple(l) for l in sql("/*q:novas*/ SELECT n.id, n.numero_publico FROM platform.order_corrections k "
                                  "JOIN platform.orders_mirror n ON n.tenant_id = k.tenant_id AND n.id = k.nova_order_id "
                                  "WHERE k.order_id = '%s';" % encomenda)]


def fazer(rotulo, rota, **corpo):
    r = no_com("/internal/" + rota, **corpo)
    exigir(rotulo, r["feito"], "a loja nao o conseguiu fazer", recusa=r.get("motivo"))
    return r


def propor_mais_uma(vez, cliente, encomenda, numero):
    linhas = [{"sku": s, "qty": int(q) + 1} for s, q in linhas_de(encomenda)]
    desde = agora()
    feita = fazer("a loja propoe, " + vez, "propose-correction", order_id=encomenda, motivo="pedido_do_cliente", linhas=linhas)
    avisado("o cliente le como fica, " + vez, cliente, desde, "prop\u00f5e uma mudan\u00e7a", numero,
            "%d x " % linhas[0]["qty"], "Novo total: ")
    return feita["correccaoId"]


def reserva_de(encomenda):
    return [r for r in no_com("/internal/active-reservations")["linhas"] if r["orderId"] == encomenda]


def por_pagar(cliente):
    encomenda, numero = encomenda_de(cliente, "transferencia")
    vista = reserva_de(encomenda)
    exigir("a reserva ve-se", len(vista) == 1 and vista[0]["naoLiberta"] is None and vista[0]["naoProlonga"] is None,
           "a lista nao a traz, ou nao deixa mexer-lhe", vistas=len(vista))
    desde = agora()
    fazer("a loja prolonga", "extend-reservation", order_id=encomenda, horas=1, prazo=vista[0]["prazoAt"])
    depois = reserva_de(encomenda)
    exigir("mais tempo", len(depois) == 1 and depois[0]["prazoAt"] > vista[0]["prazoAt"], "o prazo nao andou")
    avisado("o cliente sabe do prazo", cliente, desde, "mais tempo para pagar", numero, "Pode pagar at\u00e9: ")

    antes, reservadas = como_esta(encomenda), reservas_vivas(encomenda)
    qual = propor_mais_uma("a que se recusa", cliente, encomenda, numero)
    r = tocar_no_id(cliente, "corr:recusar:" + qual)
    exigir("recusar nao muda nada", "fica como estava" in r["texto"] and numero in r["texto"] and
           como_esta(encomenda) == antes and reservas_vivas(encomenda) == reservadas and not nascida_de(encomenda),
           "a encomenda mudou", reply_id=r["id"], estados=como_esta(encomenda))

    qual = propor_mais_uma("a que se aceita", cliente, encomenda, numero)
    r = tocar_no_id(cliente, "corr:aceitar:" + qual)
    novas = nascida_de(encomenda)
    exigir("aceitar faz a nova", len(novas) == 1 and novas[0][1] in r["texto"] and como_esta(encomenda)[0] == "cancelada",
           "nao nasceu uma so encomenda, ou a de antes ficou de pe", reply_id=r["id"], novas=len(novas),
           estados=como_esta(encomenda))
    nova, novo_numero = novas[0]
    exigir("so a nova prende stock", reservas_vivas(encomenda) == 0 and reservas_vivas(nova) > 0, "as reservas nao mudaram de mao",
           antes=reservas_vivas(encomenda), depois=reservas_vivas(nova))
    r = tocar_no_id(cliente, "corr:aceitar:" + qual)
    exigir("o segundo toque", nascida_de(encomenda) == novas and novo_numero in r["texto"], "fez outra encomenda",
           reply_id=r["id"], novas=len(nascida_de(encomenda)))
    exigir("a nova espera o pagamento", bool(esperar(lambda: como_esta(nova)[0] == "aguarda_pagamento", 90)),
           "a cobranca dela nao nasceu", estados=como_esta(nova))

    desde = agora()
    fazer("a loja liberta", "release-reservation", order_id=nova)
    exigir("libertar cancela", como_esta(nova)[0] == "cancelada" and reservas_vivas(nova) == 0 and not reserva_de(nova),
           "a encomenda ou a reserva ficou de pe", estados=como_esta(nova), reservas=reservas_vivas(nova))
    avisado("o cliente sabe que se cancelou", cliente, desde, "A loja cancelou o seu pedido")
    causas = {p["orderId"]: p["causa"] for p in no_com("/internal/lost-sales")["perdidas"]["linhas"]}
    exigir("as vendas perdidas", causas.get(nova) == "loja_liberta" and encomenda not in causas,
           "a lista nao diz a que se perdeu, ou conta a corrigida", causa=causas.get(nova))
    feitas = auditadas(encomenda) + auditadas(nova)
    exigir("a auditoria das reservas", feitas == ["reservation.extend", "order.correct", "order.correct", "reservation.release"],
           "falta ou sobra uma linha", accoes=feitas)


def paga(cliente):
    encomenda, _numero = encomenda_de(cliente, "transferencia")
    escrever(cliente, "ja paguei")
    confirmar_como_o_dono(cliente)
    exigir("paga", bool(esperar(lambda: como_esta(encomenda)[0] == "paga", 90)), "o pagamento nao entrou",
           estados=como_esta(encomenda))
    antes = como_esta(encomenda)
    linhas = [{"sku": s, "qty": int(q) + 1} for s, q in linhas_de(encomenda)]
    r = no_com("/internal/propose-correction", order_id=encomenda, motivo="outro", linhas=linhas)
    exigir("a paga nao se corrige", r.get("motivo") == "ja_paga", "devia recusar", recusa=r.get("motivo"))
    maximo = no_com("/internal/order-corrections", order_id=encomenda)["maximoMinor"]
    fazer("devolver uma parte", "request-partial-refund", order_id=encomenda, valor_minor=DEVOLVER_MINOR, maximo_minor=maximo, motivo="outro")
    casos = esperar(lambda: [tuple(l) for l in sql("/*q:casos*/ SELECT motivo, valor_minor::text FROM platform.refund_cases "
                                                   "WHERE order_id = '%s';" % encomenda)], 90)
    exigir("o caso da parte", casos == [("correccao_da_loja", str(DEVOLVER_MINOR))] and como_esta(encomenda) == antes,
           "o caso nao se abriu com o valor pedido, ou a encomenda mudou", casos=casos, estados=como_esta(encomenda))
    ficha = no_com("/internal/customer-record", order_id=encomenda)
    exigir("a ficha", ficha["totais"]["encomendas"] == 1 and [e["orderId"] for e in ficha["encomendas"]["linhas"]] == [encomenda],
           "a ficha nao e a deste cliente", totais=ficha["totais"]["encomendas"])
    feitas = auditadas(encomenda)
    exigir("a auditoria da paga", feitas == ["order.correct", "customer.record_view"], "falta ou sobra uma linha", accoes=feitas)


def medir_a_gestao():
    flags = {s: flag_do_pod(s, "COM_PAINEL_DE_GESTAO") for s in ("com", "onboarding-web")}
    exigir("a flag", set(flags.values()) == {"1"}, "falta a flag num dos dois", flags=flags)
    antes = definicoes()
    primeiro, segundo = Cliente(), Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        primeiro.consentir("ola")
        por_pagar(primeiro)
        segundo.consentir("ola")
        paga(segundo)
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
        raise aplicar.Recusado("gestao: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_gestao()\n")
    # O ACTOR, o `por_pagar` e o `paga` daqui ficam por cima dos da `cancelar_encomenda`.
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO
             + cancelar_encomenda.MEDICAO + MEDICAO)
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
