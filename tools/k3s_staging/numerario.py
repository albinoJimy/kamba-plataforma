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

**Com o telefone do dono.** `--telefone preparar` ve que o dono da loja e quem confirma e que escreveu nos ultimos 15
minutos (nunca o numero dele), cria um pedido em numerario de um cliente ficticio e para, a dizer o numero e o valor.
Depois de ele escrever, `--telefone conferir` le o que ficou: um valor recusado, o certo aceite e o pedido pago.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-401"
#: Acima disto o nivel da loja de ensaio pede outra pessoa.
UMA_PESSOA_MINOR = 2_000_000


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
    anterior = (a_ultima(cliente) or [None])[0]
    r = ate_ao_resumo(cliente)
    antes = um("/*q:relogio*/ SELECT clock_timestamp();")
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toques = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "numerario_loja"]
    exigir("a pergunta %d" % quantas, len(toques) == 1, "nao ofereceu o numerario", reply_id=r["id"])
    tocar_no_id(cliente, toques[0])
    # A cobranca nasce por evento, depois da encomenda: ate la, a ultima com cobranca e a anterior, ja `emitida`.
    certa, vista = esperar_pela_ultima(cliente, lambda v: v[0] != anterior and v[4] == "emitida")
    exigir("em numerario %d" % quantas, certa and encomendas(cliente) == quantas,
           "nao ficou uma encomenda nova com a cobranca emitida", encomenda=vista)
    # As instrucoes saem por evento, depois da resposta: a chegarem na compra seguinte, passavam pela pergunta dela.
    exigir("as instrucoes %d" % quantas, bool(saida_com(cliente, "na loja, quando for levantar", antes)),
           "as instrucoes do numerario nao sairam", encomenda=vista)
    return vista, antes


def confirmar_o_dinheiro(cobranca, valor, vez):
    """O que o WhatsApp do dono faz com o numero e o valor: a mesma funcao, com o confirmador da loja."""
    return sql("/*q:recebido*/ " + dar_tempo("o.id = (SELECT c.order_id FROM platform.payment_charges c WHERE c.id = '%s')" % cobranca) +
               "SET app.tenant_id = '%s'; SELECT n.estado_novo, n.decisao, coalesce(n.motivo, '') "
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


def o_dono_ao_telefone():
    """Quem confirma tem de ser a pessoa que tem o telefone na mao. So o identificador: nem numero, nem texto."""
    linhas = sql("/*q:o-dono*/ SELECT k.contact_id, EXISTS (SELECT 1 FROM platform.agent_messages m "
                 "WHERE m.tenant_id = k.tenant_id AND m.contact_id = k.contact_id AND m.canal = 'whatsapp' "
                 "AND m.criado_at > now() - interval '15 minutes') FROM platform.contacts k "
                 "JOIN platform.payment_confirmers p ON p.tenant_id = k.tenant_id AND p.contact_id = k.contact_id "
                 "AND p.ativo AND p.papel = 'dono' WHERE k.tenant_id = '%s' AND k.papel = 'dono';" % TENANT)
    exigir("o dono confirma pagamentos", len(linhas) == 1, "a loja nao tem um dono que seja confirmador", donos=len(linhas))
    exigir("o dono escreveu agora", linhas[0][1] in ("t", "True"),
           "o dono da loja nao escreveu nos ultimos 15 minutos: ou nao e este telefone, ou falta a mensagem dele")


def preparar_para_o_telefone(cliente):
    o_dono_ao_telefone()
    vista, _ = encomendar_em_numerario(cliente, 1)
    exigir("sem segunda pessoa", int(vista[5]) <= UMA_PESSOA_MINOR, "o valor pede uma segunda pessoa (KAM-433)",
           valor_minor=int(vista[5]))
    emitir("para o dono escrever", True, pedido=vista[1], valor=kz(int(vista[5])))


def conferir_o_telefone():
    """O ultimo pedido em numerario da loja, e o que o dono escreveu sobre ele: nada disto o guiao confirmou."""
    linhas = sql("/*q:do-telefone*/ SELECT o.contact_id, o.estado, c.estado, "
                 "(SELECT string_agg(m.fase || ':' || coalesce(m.motivo, ''), ',' ORDER BY m.criado_at) "
                 "FROM platform.manual_confirmations m WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id "
                 "AND m.canal_msg_id NOT LIKE 'medicao-%%') FROM platform.payment_charges c "
                 "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
                 "WHERE c.tenant_id = '%s' AND c.metodo = 'cod' ORDER BY o.criado_at DESC, c.tentativa DESC LIMIT 1;" % TENANT)
    # O cliente e o ficticio do `preparar`, noutra corrida: a encomenda que ele pagou tambem se entrega no fim (KAM-528).
    nascidos.extend(l[0] for l in linhas)
    exigir("o dono confirmou no telefone",
           [l[1:] for l in linhas] == [["paga", "paga", "rejeicao:valor_nao_bate,confirmacao:"]],
           "o pedido nao ficou pago com um valor recusado e o certo aceite", visto=linhas)


def medir_o_numerario():
    if TELEFONE == "conferir":
        return conferir_o_telefone()
    no_pay, no_agr = flag_do_pod("pay", "KAMBA_NUMERARIO"), flags_dos_pods("KAMBA_NUMERARIO")
    exigir("as flags", no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag",
           pay=no_pay, agr=no_agr)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(True)
        if TELEFONE == "preparar":
            preparar_para_o_telefone(cliente)
        else:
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


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--telefone", choices=("preparar", "conferir"),
                            help="o dono confirma no telefone dele: criar o pedido e parar, ou ler o que ficou")


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], telefone: str | None = None) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("numerario: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    # Com o telefone na mao, o dono tem de ser o verdadeiro.
    chamada = "    recuperar_o_dono()\n    medir_o_numerario()\n" if telefone else "    with dono_desviado():\n        medir_o_numerario()\n"
    texto = texto.replace(conversa.LACO_DO_G2, chamada)
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + f"\nTELEFONE = {telefone!r}\n" + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, opcoes.telefone)
    return valores.correr_no_no(transporte, texto, tempo=TEMPO_S)
