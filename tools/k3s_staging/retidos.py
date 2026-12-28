"""Dois pagamentos retidos em `staging` (KAM-484): para medir quem os decide, ou para duas pessoas ensaiarem na consola.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. um cliente ficticio encomenda em numerario, e uma pessoa ficticia da loja confirma, ate ao limite por cliente em 24 h;
2. as duas encomendas seguintes ficam retidas, por esse limite e nao por o termos mexido;
3. uma decisao de uma so pessoa, mesmo repetida, nao liberta; a de outra liberta, e o pedido fica pago;
4. recusar pede uma, e o pedido nao fica pago.

**Com duas pessoas.** `--ensaio preparar` para depois do passo 2: ficam dois pagamentos por decidir, e diz os pedidos e os
ids. As duas pessoas decidem-nos na consola (`docs/runbooks/pagamento-retido.md`), e `--ensaio conferir` le o que ficou:
um libertado por duas chaves, um recusado, e as confirmacoes paradas e retomadas, tambem por duas. Conferir tira a pessoa
ficticia da loja, e recusa o que ficou por decidir.

**Limites.** Sem `--ensaio`, as decisoes sao as funcoes da base que a consola chama, e nao a consola. O `conferir` le dois
codigos de pessoa diferentes: nao prova que fossem duas pessoas, que isso so quem la esteve o sabe.

**O que muda em `staging`.** A definicao do numerario volta ao que era, numa versao nova. Ficam **quatro encomendas
sinteticas** do `stg-carregador`, tres pagas e entregues e uma recusada, e o contacto delas: a base nao deixa apaga-las.
Entre o `preparar` e o `conferir`, a loja tem uma segunda pessoa ficticia: a `segunda-pessoa` recusa-se a correr. Depois de
retomar as confirmacoes nenhum pedido da loja expira durante 24 h (KAM-495): o ensaio faz-se no fim das medicoes do dia.

`python -m k3s_staging --root .. retidos --ambiente staging --ssh <destino> --chave <chave> [--ensaio preparar|conferir]`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 2400

MEDICAO = r'''
ACTOR = "medicao-KAM-484"
#: O que marca as confirmacoes daqui: e por ela que o `conferir`, noutra corrida, as encontra.
MARCA_DAS_DAQUI = "medicao-484-"


def pessoas_que_confirmam():
    return int(um("/*q:funcionarios*/ SELECT count(*) FROM platform.payment_confirmers WHERE tenant_id = '%s' AND ativo "
                  "AND papel <> 'dono';" % TENANT) or 0)


def confirmar_por(pessoa, cobranca, valor):
    """O que o WhatsApp de quem confirma faz com o numero e o valor: a mesma funcao."""
    return sql("/*q:recebido_por*/ " + dar_tempo("o.id = (SELECT c.order_id FROM platform.payment_charges c WHERE c.id = '%s')" % cobranca) +
               "SET app.tenant_id = '%s'; SELECT n.estado_novo, n.decisao, coalesce(n.motivo, '') "
               "FROM platform.numerario_receber('%s', '%s', '%s%s', %d) n;"
               % (TENANT, cobranca, pessoa, MARCA_DAS_DAQUI, cobranca, valor))


def retidos_daqui():
    """`[confirmacao, pedido, cobranca]` do que as confirmacoes daqui deixaram por decidir."""
    return sql("/*q:retidos*/ SELECT r.confirmacao_id, r.numero_publico, r.charge_id FROM platform.pagamentos_retidos() r "
               "JOIN platform.manual_confirmations m ON m.id = r.confirmacao_id WHERE r.tenant_id = '%s' "
               "AND starts_with(m.canal_msg_id, '%s') ORDER BY r.retido_at;" % (TENANT, MARCA_DAS_DAQUI))


def decidir(retido, decisao, quem):
    """A funcao que a consola chama, com a pessoa que ela tira da chave."""
    return um("/*q:decidir*/ SET app.tenant_id = '%s'; SELECT platform.retido_decidir('%s', '%s', 'medicao em staging', '%s');"
              % (TENANT, retido, decisao, quem))


def ate_ficarem_dois_retidos(cliente, pessoa):
    limite = int(um("/*q:por_contacto*/ SELECT platform.ten_tecto('%s', 'manual_max_por_contacto_24h');" % TENANT) or -1)
    if not 0 <= limite <= 3:
        raise Falhou("inconclusivo: com o limite por cliente a %d, eram precisas encomendas a mais" % limite)
    for vez in range(1, limite + 3):
        vista, _ = encomendar_em_numerario(cliente, vez)
        dado = confirmar_por(pessoa.contacto, vista[3], int(vista[5]))
        if vez <= limite:
            exigir("dentro do limite %d" % vez, dado == [["paga", "confirma", ""]], "a confirmacao nao entrou", decisao=dado)
            exigir("paga %d" % vez, esperar_pela_ultima(cliente, lambda v: v[2] == "paga")[0], "o pagamento nao chegou a encomenda")
        else:
            exigir("retida %d" % vez, dado == [["pendente_confirmacao", "retem", "limite_por_contacto"]],
                   "o limite nao a reteve", decisao=dado)


def estado_do_pedido(cobranca):
    return um("/*q:estado_da_cobranca*/ SELECT estado FROM platform.payment_charges WHERE id = '%s';" % cobranca)


def decidir_como_a_consola():
    libertar, recusar = retidos_daqui()
    passos = [decidir(libertar[0], "liberta", q) for q in (ACTOR + "-a", ACTOR + "-a")]
    exigir("uma so pessoa nao liberta", passos == ["falta_outra_pessoa"] * 2 and estado_do_pedido(libertar[2]) == "pendente_confirmacao",
           "libertou-se com uma, ou a base recusou", passos=passos)
    feito = decidir(libertar[0], "liberta", ACTOR + "-b")
    exigir("a segunda liberta", feito == "pago" and estado_do_pedido(libertar[2]) == "paga", "o pedido nao ficou pago", desfecho=feito)
    feito = decidir(recusar[0], "recusa", ACTOR + "-b")
    exigir("uma recusa", feito == "recusado" and estado_do_pedido(recusar[2]) != "paga" and not retidos_daqui(),
           "nao recusou, ou ainda ha retidos", desfecho=feito)


def retirar_quem_confirmou(contacto):
    """So a pessoa ficticia daqui: a loja pode ter uma verdadeira."""
    sql("/*q:retirar_daqui*/ DELETE FROM platform.payment_confirmers WHERE tenant_id = '%s' AND papel = 'funcionario' "
        "AND contact_id = '%s' RETURNING contact_id;" % (TENANT, contacto))
    ficaram = pessoas_que_confirmam()
    emitir("reposicao de quem confirma", ficaram == 0, ficaram=ficaram)
    if ficaram:
        raise Falhou("a pessoa ficticia continua a confirmar pagamentos")


def nao_recusar_o_que_espera(desde):
    """No `preparar`, os retidos ficam: sao o que as duas pessoas vao decidir."""


def conferir_as_duas_pessoas():
    """O que as duas fizeram na consola desde o `preparar` mais recente. Reposta a loja, passe ou nao."""
    daqui = sql("/*q:do_preparar*/ SELECT m.id, c.estado, o.contact_id, m.actor_contact_id, "
                "(SELECT count(DISTINCT d.operador) FROM platform.retained_payment_reviews d WHERE d.confirmacao_id = m.id AND d.decisao = 'liberta' "
                "AND NOT starts_with(d.operador, 'medicao-')), "
                "(SELECT count(*) FROM platform.retained_payment_reviews d WHERE d.confirmacao_id = m.id AND d.decisao = 'recusa' "
                "AND NOT starts_with(d.operador, 'medicao-')) "
                "FROM platform.manual_confirmations m JOIN platform.payment_charges c ON c.id = m.charge_id "
                "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
                "WHERE m.tenant_id = '%s' AND m.decisao = 'retem' AND starts_with(m.canal_msg_id, '%s') "
                "ORDER BY m.criado_at DESC LIMIT 2;" % (TENANT, MARCA_DAS_DAQUI))
    if len(daqui) != 2:
        raise Falhou("inconclusivo: nao ha dois retidos deste ensaio; corra antes o `preparar`")
    # O cliente nasceu noutra corrida: a encomenda que as duas libertaram tambem se entrega no fim (KAM-528).
    nascidos.append(daqui[0][2])
    try:
        libertados = [l for l in daqui if l[1] == "paga" and int(l[4]) == 2]
        recusados = [l for l in daqui if l[1] != "paga" and int(l[5]) == 1]
        exigir("um libertado por duas pessoas", len(libertados) == 1, "nenhum ficou pago com dois codigos diferentes",
               vistos=[[l[1], l[4], l[5]] for l in daqui])
        exigir("um recusado", len(recusados) == 1, "nenhum ficou recusado", vistos=[[l[1], l[4], l[5]] for l in daqui])
        # Retomar com uma so pessoa e impossivel: a tabela recusa a linha.
        paragens = sql("/*q:paragens*/ SELECT (levantado_at IS NOT NULL)::text "
                       "FROM platform.payment_confirmation_suspensions WHERE tenant_id = '%s' AND contact_id IS NULL "
                       "AND criado_at >= (SELECT criado_at FROM platform.manual_confirmations WHERE id = '%s') AND NOT starts_with(operador, 'medicao-') ORDER BY criado_at DESC;" % (TENANT, daqui[-1][0]))
        exigir("parada e retomada por duas pessoas", bool(paragens) and all(p == ["true"] for p in paragens),
               "nao se parou, ou ainda esta parada", paragens=paragens)
    finally:
        with a_repor():
            for retido in retidos_daqui():
                emitir("o que ficou por decidir recusado", decidir(retido[0], "recusa", ACTOR) == "recusado", pedido=retido[1])
            retirar_quem_confirmou(daqui[0][3])


def medir_os_retidos():
    global recusar_o_que_espera
    if ENSAIO == "conferir":
        return conferir_as_duas_pessoas()
    no_pay, no_agr = flag_do_pod("pay", "KAMBA_NUMERARIO"), flags_dos_pods("KAMBA_NUMERARIO")
    exigir("as flags", no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag", pay=no_pay, agr=no_agr)
    if pessoas_que_confirmam() or retidos_daqui():
        raise Falhou("inconclusivo: ha um ensaio por conferir, ou a loja ja tem uma segunda pessoa; corra o `conferir`")
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente, pessoa = Cliente(), Cliente()
    cliente.consentir("ola")
    pessoa.consentir("ola")
    prontos = False
    try:
        gravar_numerario(True)
        # Quem confirma nao e o dono: o papel dele volta ao verdadeiro no fim, e a base ja nao libertava o que ele confirmou.
        sql("/*q:por_a_confirmar*/ INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao) "
            "VALUES ('%s', '%s', 'funcionario', false) RETURNING contact_id;" % (TENANT, pessoa.contacto))
        ate_ficarem_dois_retidos(cliente, pessoa)
        vistos = retidos_daqui()
        exigir("dois por decidir", len(vistos) == 2, "nao sao dois", retidos=[[v[1], v[0]] for v in vistos])
        prontos = ENSAIO == "preparar"
        if prontos:
            recusar_o_que_espera = nao_recusar_o_que_espera
        else:
            decidir_como_a_consola()
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_o_numerario(antes)
            if not prontos:
                retirar_quem_confirmou(pessoa.contacto)
            # Quem encomendou ou confirmou nao se apaga (chaves estrangeiras).
            if encomendas(cliente):
                for quem in (cliente, pessoa):
                    clientes.remove(quem)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--ensaio", choices=("preparar", "conferir"),
                            help="duas pessoas decidem na consola: deixar dois retidos e parar, ou ler o que elas fizeram")


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], ensaio: str | None = None) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("retidos: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_retidos()\n")
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO
             + f"\nENSAIO = {ensaio!r}\n" + MEDICAO)
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, opcoes.ensaio)
    return valores.correr_no_no(transporte, texto, tempo=TEMPO_S)
