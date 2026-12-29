"""O cliente muda de meio de pagamento e paga pela cobranca que ja tinha, em `staging` (KAM-555).

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `preparacao` e as mensagens da `pagamento`. Pede um ponto
de levantamento activo, que a `levantamento` deixa.

1. uma encomenda em numerario muda para transferencia: a primeira cobranca fica anulada e nasce a segunda;
2. o dinheiro entra pela primeira: a encomenda fica paga, e o cliente ouve-o uma so vez;
3. o `pay` instalado le o `order.paid` e anula a segunda, que ja ninguem tem de pagar;
4. o botao «Ja paguei» da segunda diz que o pedido ja esta pago, e nada muda.

**O que e simulado.** So a chegada do dinheiro: um facto escrito pela porta do ledger, na cobranca anulada. A loja de ensaio
nao cobra por referencia, e por isso a cobranca antiga e a de numerario. Se uma referencia anulada ainda se paga no ProxyPay
fica por saber.

**O que muda em `staging`.** As definicoes voltam ao que eram, em versoes novas. Fica **uma encomenda sintetica** paga e
entregue do `stg-carregador`, com o contacto dela: a base nao deixa apaga-los. O dono da loja de ensaio pode receber os
avisos. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. pagar-a-antiga --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-555"
DEFINICOES = {"pagamento.numerario_loja": True}
#: Quanto se espera para dizer que nao veio um segundo aviso.
SEGUNDO_AVISO_S = 20


def cobrancas_de(encomenda):
    """`[(id, metodo, estado)]`, da primeira tentativa para a ultima."""
    return [tuple(l) for l in sql("/*q:cobrancas*/ SELECT id, metodo, estado FROM platform.payment_charges "
                                  "WHERE order_id = '%s' ORDER BY tentativa;" % encomenda)]


def entra_o_dinheiro(encomenda, cobranca):
    """Os dois factos que o `pay` escreve quando o facilitador diz que uma cobranca foi paga, pela mesma porta."""
    facto = ("SELECT f.estado_novo FROM platform.payment_charges c CROSS JOIN LATERAL platform.append_payment_event(c.id, '%s', "
             "c.account_id, c.amount_minor, 'consulta', true, '%s', NULL, 'provider', NULL, 'medicao-555-%s', '{}', NULL) f "
             "WHERE c.id = '%s';")
    linhas = sql("/*q:pagar*/ BEGIN; SET LOCAL application_name = 'pay'; SET LOCAL app.tenant_id = '%s'; " % TENANT
                 + "".join(facto % (tipo, decisao, TRACO, cobranca)
                           for tipo, decisao in (("pagamento_recebido", "informativo"), ("pagamento_confirmado", "aceite")))
                 + " COMMIT;")
    exigir("o ledger aceita o dinheiro na anulada", linhas[-1:] == [["paga"]], "a cobranca antiga nao ficou paga",
           order_id=encomenda, estados=linhas)


def mudar_e_pagar_a_antiga(cliente):
    encomenda, numero = encomenda_de(cliente, "numerario_loja")
    desde = agora()
    tocar_no_id(cliente, "forma:transferencia:" + numero)
    esperado = [("cod", "cancelada"), ("manual", "emitida")]
    esperar(lambda: [c[1:] for c in cobrancas_de(encomenda)] == esperado, 90)
    antes = cobrancas_de(encomenda)
    exigir("mudar de meio", [c[1:] for c in antes] == esperado, "a primeira nao ficou anulada com a segunda emitida",
           order_id=encomenda, cobrancas=[c[1:] for c in antes])
    avisado("as instrucoes novas", cliente, desde, "Valor a transferir:")

    desde = agora()
    entra_o_dinheiro(encomenda, antes[0][0])
    exigir("a encomenda fica paga", bool(esperar(lambda: como_esta(encomenda)[0] == "paga", 90)), "ficou por pagar",
           order_id=encomenda, estados=como_esta(encomenda))
    esperado = [("cod", "paga"), ("manual", "cancelada")]
    esperar(lambda: [c[1:] for c in cobrancas_de(encomenda)] == esperado, 90)
    ficou = [c[1:] for c in cobrancas_de(encomenda)]
    exigir("a cobranca nova anula-se", ficou == esperado, "a segunda ainda se pode pagar", order_id=encomenda, cobrancas=ficou)

    avisado("o cliente sabe que esta pago", cliente, desde, "Valor recebido:", numero, "est\u00e1 pago", total_de(encomenda))
    r = tocar_no_id(cliente, "paguei:" + antes[1][0])
    exigir("o botao da nova", "j\u00e1 est\u00e1 pago" in r["texto"] and [c[1:] for c in cobrancas_de(encomenda)] == esperado,
           "nao diz que ja esta pago, ou mudou a cobranca", reply_id=r["id"])
    time.sleep(SEGUNDO_AVISO_S)
    avisado("e sabe-o uma so vez", cliente, desde, "Valor recebido:")
    casos = int(um("/*q:casos*/ SELECT count(*) FROM platform.refund_cases WHERE order_id = '%s';" % encomenda))
    exigir("nada a devolver", casos == 0, "abriu-se uma devolucao de um pagamento so", order_id=encomenda, casos=casos)


def total_de(encomenda):
    return kz(int(um("/*q:total*/ SELECT total_minor FROM platform.orders_mirror WHERE id = '%s';" % encomenda)))


def medir_a_antiga():
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("o ponto", len(pontos) == 1, "a loja nao tem um so ponto activo", pontos=len(pontos))
    antes = definicoes()
    cliente = Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        cliente.consentir("ola")
        mudar_e_pagar_a_antiga(cliente)
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_as_definicoes(antes)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras).
            if cliente.contacto and encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("pagar-a-antiga: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_antiga()\n")
    # O ACTOR e as DEFINICOES daqui ficam por cima dos da `preparacao`.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
