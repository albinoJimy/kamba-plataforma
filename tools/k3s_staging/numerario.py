"""O numerario em `staging` (KAM-401): o pedido por pagar que expira, e o dinheiro que o dono confirma sem o «paguei».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `pagamento`.

1. a flag esta no PAY e em cada Pod do AGR;
2. a loja liga o numerario e o cliente encomenda em numerario: as instrucoes dizem ate quando;
3. o prazo da cobranca empurra-se para tras, so nessa: o PAY expira-a, o COM fecha a encomenda e solta a reserva;
4. o cliente diz «ja paguei»: ouve que o prazo passou, e nada se reabre;
5. encomenda outra vez: um valor errado do dono nao mexe na cobranca, e o certo paga-a, sem o cliente dizer nada; o aviso
   traz o pedido e o valor.

**Limites.** A confirmacao do dono e a funcao da base que o WhatsApp dele chama, com o confirmador da loja de ensaio, e nao
uma mensagem dele: isso prova-se no telefone. O aviso de pedido expirado so se ve ser escrito, porque a Meta recusa o
numero ficticio.

**O que muda em `staging`.** A definicao do numerario volta ao que era, numa versao nova. Ficam **duas encomendas
sinteticas** do `stg-carregador`, uma expirada e uma paga, com o contacto delas: a base nao deixa apaga-las. Nao corras isto
durante uma instalacao.

`python -m k3s_staging --root .. numerario --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-401"


def a_ultima(cliente):
    """`[encomenda, numero, estado, cobranca, estado da cobranca, valor, reservas por soltar]` da mais recente."""
    linhas = sql("/*q:ultima*/ SELECT o.id, o.numero_publico, o.estado, c.id, c.estado, c.amount_minor, "
                 "(SELECT count(*) FROM platform.stock_reservations r WHERE r.tenant_id = o.tenant_id "
                 "AND r.order_id = o.id AND r.estado = 'ativa') FROM platform.orders_mirror o "
                 "JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
                 "WHERE o.contact_id = '%s' ORDER BY o.criado_at DESC, c.tentativa DESC LIMIT 1;" % cliente.contacto)
    return linhas[0] if linhas else None


def esperar_pela_ultima(cliente, certa):
    def ja_esta():
        vista = a_ultima(cliente)
        return vista is not None and certa(vista)
    return bool(esperar(ja_esta, ESPERA_DO_EVENTO_S)), a_ultima(cliente)


def encomendar_em_numerario(cliente, quantas):
    r = ate_ao_resumo(cliente)
    antes = um("/*q:relogio*/ SELECT clock_timestamp();")
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toques = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "numerario_loja"]
    exigir("a pergunta %d" % quantas, len(toques) == 1, "nao ofereceu o numerario", reply_id=r["id"])
    tocar_no_id(cliente, toques[0])
    certa, vista = esperar_pela_ultima(cliente, lambda v: v[4] == "emitida")
    exigir("em numerario %d" % quantas, certa and encomendas(cliente) == quantas,
           "nao ficou uma encomenda nova com a cobranca emitida", encomenda=vista)
    return vista, antes


def confirmar_o_dinheiro(cobranca, valor, vez):
    """O que o WhatsApp do dono faz com o numero e o valor: a mesma funcao, com o confirmador da loja."""
    return sql("/*q:recebido*/ SET app.tenant_id = '%s'; SELECT n.estado_novo, n.decisao, coalesce(n.motivo, '') "
               "FROM platform.payment_confirmers p CROSS JOIN LATERAL platform.numerario_receber("
               "'%s', p.contact_id, 'medicao-401-%s-%d', %d) n WHERE p.tenant_id = '%s' AND p.ativo "
               "AND p.papel = 'dono' LIMIT 1;" % (TENANT, cobranca, TRACO, vez, valor, TENANT))


def o_que_expira(cliente):
    vista, antes = encomendar_em_numerario(cliente, 1)
    exigir("diz ate quando", bool([t for t in saida_com(cliente, "na loja, quando for levantar", antes) if "at\u00e9" in t]),
           "as instrucoes nao dizem o prazo")
    # O tempo empurra-se na base, so nesta cobranca: a folga da expiracao sao 15 minutos.
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges SET valid_until = now() - interval '20 minutes' "
        "WHERE tenant_id = '%s' AND id = '%s' AND estado = 'emitida';" % (TENANT, vista[3]))
    certa, vista = esperar_pela_ultima(cliente, lambda v: (v[2], v[4], v[6]) == ("expirada", "expirada", "0"))
    exigir("expira e solta o stock", certa, "a cobranca, a encomenda ou a reserva ficaram de pe", encomenda=vista)
    r = escrever(cliente, "ja paguei")
    exigir("o paguei tardio", vista[1] in r["texto"] and "prazo" in r["texto"] and a_ultima(cliente) == vista,
           "nao disse que o prazo passou, ou mexeu no pedido", reply_id=r["id"])


def o_que_o_dono_confirma(cliente):
    vista, _ = encomendar_em_numerario(cliente, 2)
    cobranca, valor = vista[3], int(vista[5])
    dado = confirmar_o_dinheiro(cobranca, valor + 100, 1)
    exigir("o valor errado", dado == [["emitida", "rejeita", "valor_nao_bate"]] and a_ultima(cliente)[4] == "emitida",
           "mexeu na cobranca, ou a loja nao tem confirmador", decisao=dado)
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    dado = confirmar_o_dinheiro(cobranca, valor, 2)
    exigir("o dono confirma", dado == [["paga", "confirma", ""]], "a confirmacao foi recusada", decisao=dado)
    certa, vista = esperar_pela_ultima(cliente, lambda v: v[2] == "paga")
    exigir("a encomenda paga", certa, "o pagamento nao chegou a encomenda", encomenda=vista)
    pagos = saida_com(cliente, "Valor recebido:", desde)
    exigir("o aviso de pago", len(pagos) == 1 and vista[1] in pagos[0] and kz(valor) in pagos[0],
           "o aviso nao traz o pedido e o valor", avisos=len(pagos))


def medir_o_numerario():
    no_pay, no_agr = flag_do_pod("pay", "KAMBA_NUMERARIO"), flags_dos_pods("KAMBA_NUMERARIO")
    exigir("as flags", no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag",
           pay=no_pay, agr=no_agr)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(True)
        o_que_expira(cliente)
        o_que_o_dono_confirma(cliente)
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
        raise aplicar.Recusado("numerario: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_numerario()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
