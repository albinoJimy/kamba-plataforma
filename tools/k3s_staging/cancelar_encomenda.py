"""O cancelamento de uma encomenda em `staging` (KAM-399): por pagar cancela o cliente, paga decide a loja.

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `pagamento` e as leituras da `preparacao`. Pede um ponto
de levantamento activo, que a `levantamento` deixa.

1. a flag esta no `com` e no `onboarding-web`, e a loja tem um ponto activo;
2. uma encomenda em numerario, ja pronta: «cancelar» pergunta com a referencia e o total, «Manter pedido» nao muda nada,
   e «Sim, cancelar» cancela-a, liberta a reserva, anula a cobranca e deixa o aviso a loja;
3. o segundo toque em «Sim, cancelar» nao cancela outra vez; e um pagamento que chega depois (KAM-554, um evento escrito
   na base, sem passar pelo ledger) nao muda a encomenda, abre a devolucao, e o cliente ouve-o;
4. outra, paga por transferencia: o pedido vai a loja e a encomenda nao muda; a loja recusa e o cliente ouve-o;
5. o cliente volta a pedir, a loja aceita, a encomenda espera pelo reembolso, abre-se o caso dele e o cliente ouve-o.

**Limites.** A loja decide pela chamada que o painel faz ao COM: a pagina nao se abre. Do aviso ao dono mede-se que ficou
escrito para ele, e nao a chegada a um telefone. O cancelamento com o pagamento a meio esta nos ensaios
(`db/tests_entrada/test_cancelamento.py`), e a escolha entre varias nos do AGR.

**O que muda em `staging`.** As tres definicoes voltam ao que eram, em versoes novas. Ficam **duas encomendas sinteticas** do
`stg-carregador`, uma cancelada e outra a espera de reembolso, com os contactos delas e um caso de devolucao cada: a base nao
deixa apaga-los. O dono da loja de ensaio pode receber os avisos. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. cancelar-encomenda --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-399"
DEFINICOES = {"pagamento.numerario_loja": True, "encomendas.conferencia": True, "encomendas.cancelar_paga": False}


def reservas_vivas(encomenda):
    return int(um("/*q:reservas*/ SELECT count(*) FROM platform.stock_reservations WHERE order_id = '%s' "
                  "AND estado <> 'libertada';" % encomenda))


def cancelamentos(encomenda):
    """Quantas vezes a encomenda passou a cancelada a pedido do cliente."""
    return int(um("/*q:passos*/ SELECT count(*) FROM platform.order_state_log WHERE order_id = '%s' "
                  "AND para = 'cancelada' AND causa = 'cliente_desiste';" % encomenda))


def pedidos(encomenda):
    """`[(id, decisao)]` de cada pedido de cancelar, do mais antigo para o mais novo."""
    return [tuple(l) for l in sql("/*q:pedidos*/ SELECT id, coalesce(decisao, '') FROM platform.order_cancel_requests "
                                  "WHERE order_id = '%s' ORDER BY pedido_at;" % encomenda)]


def avisos_ao_dono(encomenda, tipo):
    return int(um("/*q:avisos*/ SELECT count(*) FROM platform.held_notices WHERE order_id = '%s' "
                  "AND destinatario = 'dono' AND tipo = '%s';" % (encomenda, tipo)))


def casos_de(encomenda):
    return int(um("/*q:casos*/ SELECT count(*) FROM platform.refund_cases WHERE order_id = '%s';" % encomenda))


def total_de(encomenda):
    return kz(int(um("/*q:total*/ SELECT total_minor FROM platform.orders_mirror WHERE id = '%s';" % encomenda)))


def pedir_para_cancelar(rotulo, cliente, encomenda, numero, trecho):
    """Escreve "cancelar" e devolve a pergunta, que tem de vir com os dois botoes, a referencia e o total."""
    r = escrever(cliente, "cancelar")
    exigir(rotulo, sorted(r["opcoes"]) == ["Manter pedido", "Sim, cancelar"] and
           all(t in r["texto"] for t in (numero, total_de(encomenda), trecho)),
           "nao perguntou com a referencia, o total e os dois botoes", reply_id=r["id"], opcoes=len(r["opcoes"]))
    return r


def por_pagar(cliente):
    encomenda, numero = encomenda_de(cliente, "numerario_loja")
    for para in ("em_preparacao", "em_conferencia", "pronta"):
        dar("em numerario: " + para, encomenda, para)
    antes, reservadas = como_esta(encomenda), reservas_vivas(encomenda)
    exigir("ha uma reserva", reservadas > 0, "a encomenda nao reservou stock", reservas=reservadas)
    r = pedir_para_cancelar("a pergunta", cliente, encomenda, numero, "n\u00e3o est\u00e1 pago")
    r = tocar(cliente, r, "Manter pedido")
    exigir("manter nao muda nada", como_esta(encomenda) == antes and reservas_vivas(encomenda) == reservadas and
           numero in r["texto"], "a encomenda mudou", reply_id=r["id"], estados=como_esta(encomenda))
    r = pedir_para_cancelar("a pergunta outra vez", cliente, encomenda, numero, "n\u00e3o est\u00e1 pago")
    r = tocar(cliente, r, "Sim, cancelar")
    exigir("sim cancela", como_esta(encomenda)[0] == "cancelada" and "ficou cancelado" in r["texto"] and numero in r["texto"],
           "a encomenda nao ficou cancelada, ou o cliente nao o ouviu", reply_id=r["id"], estados=como_esta(encomenda))
    exigir("a reserva volta", reservas_vivas(encomenda) == 0, "ficou stock preso", reservas=reservas_vivas(encomenda))
    anulada = esperar(lambda: [e for _m, e in do_cliente(cliente)[0][2]] == ["cancelada"], 90)
    exigir("a cobranca anula-se", bool(anulada), "a cobranca ficou de pe", cobrancas=do_cliente(cliente)[0][2])
    exigir("a loja e avisada", bool(esperar(lambda: avisos_ao_dono(encomenda, "order.cancelled") == 1, 90)),
           "o aviso ao dono nao ficou escrito", avisos=avisos_ao_dono(encomenda, "order.cancelled"))
    tocar_no_id(cliente, "desistir:sim:" + numero)
    exigir("o segundo toque", cancelamentos(encomenda) == 1, "cancelou mais do que uma vez", vezes=cancelamentos(encomenda))
    o_dinheiro_que_chega_depois(cliente, encomenda, numero)


def o_dinheiro_que_chega_depois(cliente, encomenda, numero):
    """KAM-554: o pagamento ja vinha a caminho quando o cliente cancelou."""
    desde = agora()
    payload = json.dumps({"order_id": encomenda, "valor_minor": int(um(
        "/*q:total*/ SELECT total_minor FROM platform.orders_mirror WHERE id = '%s';" % encomenda)), "currency": "AOA",
        "autenticacao": {"authn_method": "manual", "authn_ok": True}})
    sql("/*q:pagar*/ " + dar_tempo("o.id = '%s'" % encomenda) + "SELECT platform.evt_emitir('payment.manual_confirmed', 1::smallint, '%s'::uuid, 'order', '%s', "
        "'%s'::jsonb, p_produtor => '%s');" % (TENANT, encomenda, payload, ACTOR))
    avisado("o cliente sabe do dinheiro que chegou depois", cliente, desde, "j\u00e1 estava cancelado", numero,
            "fale com um colega da loja")
    exigir("continua cancelada, e ha o que devolver", como_esta(encomenda)[0] == "cancelada" and bool(esperar(
        lambda: casos_de(encomenda) == 1, 90)), "a encomenda mudou, ou a loja nao tem o que devolver",
        order_id=encomenda, estados=como_esta(encomenda))


def paga(cliente):
    encomenda, numero = encomenda_de(cliente, "transferencia")
    escrever(cliente, "ja paguei")
    confirmar_como_o_dono(cliente)
    exigir("paga", bool(esperar(lambda: como_esta(encomenda)[0] == "paga", 90)), "o pagamento nao entrou",
           estados=como_esta(encomenda))
    for vez, aceite, trecho, estado in ((1, False, "n\u00e3o aceitou cancelar", "paga"),
                                        (2, True, "aceitou cancelar", "reembolso_pendente")):
        qual = "aceite" if aceite else "recusado"
        r = pedir_para_cancelar("a pergunta da paga, " + qual, cliente, encomenda, numero, "j\u00e1 est\u00e1 pago")
        r = tocar(cliente, r, "Sim, cancelar")
        abertos = [i for i, decisao in pedidos(encomenda) if not decisao]
        exigir("o pedido vai a loja, " + qual, len(abertos) == 1 and len(pedidos(encomenda)) == vez and
               como_esta(encomenda)[0] == "paga" and "Pedi \u00e0 loja" in r["texto"],
               "o pedido nao ficou a espera da loja", reply_id=r["id"], pedidos=len(pedidos(encomenda)))
        exigir("o dono sabe do pedido, " + qual,
               bool(esperar(lambda: avisos_ao_dono(encomenda, "order.exception") == vez, 90)),
               "o aviso ao dono nao ficou escrito", avisos=avisos_ao_dono(encomenda, "order.exception"))
        desde = agora()
        feito = no_com("/internal/resolve-cancellation", cancelamento_id=abertos[0], aceite=aceite)
        exigir("a loja decide, " + qual, feito["feito"] and como_esta(encomenda)[0] == estado,
               "a decisao nao entrou", recusa=feito.get("motivo"), estados=como_esta(encomenda))
        avisado("o cliente ouve a decisao, " + qual, cliente, desde, trecho, numero)
    casos = esperar(lambda: casos_de(encomenda) == 1, 90)
    exigir("o caso de devolucao", bool(casos), "a loja nao tem o que devolver", order_id=encomenda)


def medir_o_cancelamento():
    flags = {s: flag_do_pod(s, "COM_CANCELAMENTO") for s in ("com", "onboarding-web")}
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a flag e o ponto", set(flags.values()) == {"1"} and len(pontos) == 1,
           "falta uma flag, ou a loja nao tem um so ponto activo", flags=flags, pontos=len(pontos))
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
        raise aplicar.Recusado("cancelar-encomenda: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_cancelamento()\n")
    # A compra e a da `pagamento`; o ACTOR e as DEFINICOES daqui ficam por cima dos da `preparacao`.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
