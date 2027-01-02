"""A saida e a entrega de uma encomenda em `staging` (KAM-408): por pagar a porta, uma falha com outro dia, e o levantamento.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as zonas da `entregas`, a compra da `pagamento` e a confirmacao do
dinheiro da `numerario`. Pede um ponto de levantamento activo, que a `levantamento` deixa.

1. as flags estao nos servicos, e a loja tem um ponto activo;
2. uma encomenda para entregar, em numerario na entrega: por preparar nao sai; pronta, sai por pagar, e o cliente ouve que
   vai a caminho e quanto paga;
3. a caminho, «cancelar» diz que ja saiu e oferece um colega, e a encomenda nao muda;
4. nao estava ninguem: o cliente escolhe outro dia num toque, e um segundo toque noutro dia nao muda o primeiro;
5. volta a sair, entrega-se, o cliente ouve-o, e so depois a loja confirma o dinheiro: a encomenda fica entregue e a venda
   concluida;
6. outra, para levantar e paga por transferencia, passa de pronta a entregue num passo, e o cliente diz que a recebeu
   (KAM-675); o que ele responde quando nao recebeu mede-o a `recebeu`;
7. dessa, do «ola» a venda concluida, a sequencia do que a `platform.estado_da_venda` responde (KAM-445);
8. uma terceira, para entregar e paga por transferencia: a taxa entra no valor, o dono le a morada depois de paga, sai ja
   paga sem o cliente ouvir que ainda paga, entrega-se, e ele diz que a recebeu.

**Limites.** As accoes da loja sao as chamadas que o painel faz ao COM: a pagina nao se abre. A confirmacao do dinheiro e a
funcao da base que o WhatsApp do dono chama. Nao se mede a passagem a um colega (segunda falha, morada que nao se encontra),
que deixava a conversa com uma pessoa, nem o prazo que passa: estao nos ensaios (`db/tests_entrada/test_entrega.py`).

**O que muda em `staging`.** As definicoes voltam ao que eram, em versoes novas, e as zonas desligam-se. Ficam **tres
encomendas sinteticas** entregues do `stg-carregador`, com os contactos delas: a base nao deixa apaga-las. O dono da loja de
ensaio pode receber os avisos. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. saida-e-entrega --ambiente staging --ssh <destino> --chave <chave>`.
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
    stock,
    valores,
)

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-408"
# Com os dois numerarios ligados ha sempre mais do que um meio, e a conversa pergunta qual.
DEFINICOES = {"pagamento.numerario_loja": True, "pagamento.numerario_entrega": True, "encomendas.conferencia": True,
              "entregas.periodo_manha": True, "entregas.periodo_tarde": True}


# KAM-445: por esta ordem, e com o que houver pelo meio. O pagamento confirmado dura o tempo de a preparacao comecar.
SEQUENCIA = ["atendimento_inicial", "revisao_da_encomenda", "pagamento_pendente", "pagamento_em_verificacao",
             "preparacao_da_encomenda", "expedicao_ou_levantamento", "venda_concluida"]
vistos = []


def anotar(cliente):
    """O estado da venda, se mudou. O passo de um turno grava-se depois de a resposta sair."""
    def mudou():
        estado = um("/*q:estado*/ SELECT coalesce(platform.estado_da_venda(id), 'nenhum') FROM platform.conversations "
                    "WHERE contact_id = '%s';" % cliente.contacto)
        return estado if [estado] != vistos[-1:] else None
    estado = esperar(mudou, 3)
    if estado:
        vistos.append(estado)


def a_seguir(cliente, turno):
    """O mesmo turno, com o estado anotado no fim, se for deste cliente."""
    def com_nota(quem, *resto):
        r = turno(quem, *resto)
        if quem is cliente:
            anotar(quem)
        return r
    return com_nota


def exigir_a_sequencia():
    falta = list(SEQUENCIA)
    for estado in vistos:
        if falta and estado == falta[0]:
            falta.pop(0)
    exigir("a sequencia dos estados da venda", not falta, "faltou, ou veio fora de ordem", vistos=vistos, falta=falta)


def entrega_de(encomenda):
    """`(estado da encomenda, estado da entrega, versao dela, dia escolhido)`."""
    e, d, v, dia = sql("/*q:entrega*/ SELECT o.estado, coalesce(d.estado, ''), coalesce(d.version, 0), "
                       "coalesce(d.nova_data || ':' || d.novo_periodo, '') FROM platform.orders_mirror o "
                       "LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id "
                       "WHERE o.id = '%s';" % encomenda)[0]
    return e, d, int(v), dia


def marcar(encomenda, entrega, **resto):
    return no_com("/internal/transition", order_id=encomenda, entrega=entrega, expected_version=entrega_de(encomenda)[2], **resto)


def marcada(rotulo, encomenda, entrega, estado, **resto):
    r = marcar(encomenda, entrega, **resto)
    exigir(rotulo, r["feito"] and entrega_de(encomenda)[:2] == (estado, entrega), "o passo nao entrou",
           order_id=encomenda, recusa=r.get("motivo"), estados=entrega_de(encomenda)[:3])


def encomendar_para_entregar(cliente, norte, meio="numerario_entrega"):
    r = pedir_o_carregador(cliente)
    r = tocar_no_id(cliente, "modo:entrega")
    r = tocar_no_id(cliente, "zona:" + norte["id"], "list_reply")
    r = escrever(cliente, "Rua " + RUA + ", casa azul")
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toque = [i for i in ids_de(r, "meio:") if i.split(":")[1] == meio]
    exigir("escolher como paga a entrega", len(toque) == 1, "a pergunta do meio nao o traz", reply_id=r["id"])
    tocar_no_id(cliente, toque[0])
    esperar(lambda: (a_ultima(cliente) or [None] * 7)[4] == "emitida", 90)
    vista = a_ultima(cliente)
    exigir("a encomenda para entregar", bool(vista) and vista[4] == "emitida", "nao ficou com a cobranca emitida")
    certo = esperar(lambda: como_esta(vista[0])[0] == "aguarda_pagamento", 90)
    exigir("espera o pagamento", bool(certo), "o COM nao soube da cobranca", estados=como_esta(vista[0]))
    return vista


def paga_e_entregue(cliente, norte):
    """A encomenda que se paga por transferencia e so depois vai a casa do cliente."""
    encomenda, numero, _, _, _, valor, _ = encomendar_para_entregar(cliente, norte, "transferencia")
    modo, taxa, total = sql("/*q:a_taxa*/ SELECT entrega_modo, entrega_minor, total_minor FROM platform.orders_mirror "
                            "WHERE id = '%s';" % encomenda)[0]
    exigir("a taxa entra no que se paga", modo == "entrega" and int(taxa) == int(norte["precoMinor"]) and
           int(valor) == int(total) > int(taxa), "a cobranca nao leva a taxa", modo=modo, taxa=taxa, total=total, valor=valor)
    escrever(cliente, "ja paguei")
    confirmar_como_o_dono(cliente)
    exigir("paga antes de sair", bool(esperar(lambda: como_esta(encomenda)[0] == "paga", 90)), "o pagamento nao entrou",
           estados=como_esta(encomenda))
    esperar(lambda: como_esta(encomenda)[1] == "em_preparacao", 60)
    morada = no_com("/internal/order-address", order_id=encomenda).get("referencia") or ""
    exigir("o dono le a morada da paga", RUA in morada, "a morada nao chegou a quem entrega", order_id=encomenda)
    ate_pronta(encomenda)
    desde = agora()
    marcada("sai ja paga", encomenda, "em_transito", "em_entrega")
    ditos = saida_com(cliente, "a caminho", desde)
    exigir("vai a caminho, sem nada a pagar", len(ditos) == 1 and numero in ditos[0] and "numer\u00e1rio" not in ditos[0]
           and "Valor a pagar" not in ditos[0],
           "nao recebeu um so aviso, ou ouviu que ainda paga", avisos=len(ditos))
    desde = agora()
    marcada("entrega-se ja paga", encomenda, "entregue", "entregue", recebido_por="cliente")
    avisado("o aviso de entregue da paga", cliente, desde, "marcou o seu pedido como entregue", numero, "Recebeu o seu pedido?")
    confirmar_que_recebeu(cliente, encomenda, numero)


def ate_pronta(encomenda):
    for para in ("em_preparacao", "em_conferencia", "pronta"):
        if como_esta(encomenda)[1] != para:
            dar("prepara-se: " + para, encomenda, para)


def dias_da_lista(cliente, desde):
    """Os ids `dia:` do aviso da falha, que sai por evento e nao por um turno."""
    linhas = sql("/*q:dias*/ SELECT lista::text FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s' "
                 "AND lista IS NOT NULL ORDER BY criado_at DESC LIMIT 1;" % (cliente.contacto, desde))
    return [o["id"] for o in json.loads(linhas[0][0]) if o["id"].startswith("dia:")] if linhas else []


def por_pagar_a_porta(cliente, norte):
    encomenda, numero, _, cobranca, _, valor, _ = encomendar_para_entregar(cliente, norte)
    r = marcar(encomenda, "em_transito")
    exigir("por preparar nao sai", r.get("motivo") == "ainda_nao_pronta" and entrega_de(encomenda)[1] == "",
           "devia recusar", recusa=r.get("motivo"))
    ate_pronta(encomenda)

    desde = agora()
    marcada("sai por pagar", encomenda, "em_transito", "aguarda_pagamento")
    avisado("o aviso de que vai a caminho", cliente, desde, "a caminho", numero, kz(int(valor)))
    antes = entrega_de(encomenda)
    r = escrever(cliente, "cancelar")
    exigir("a caminho nao se cancela", "saiu para entrega" in r["texto"] and "falar_com_humano" in r["opcoes"].values() and
           entrega_de(encomenda) == antes, "nao disse que ja saiu, ou mexeu na encomenda", reply_id=r["id"])

    desde = agora()
    marcada("nao estava ninguem", encomenda, "falhada", "aguarda_pagamento", motivo="cliente_ausente")
    avisado("o aviso da falha", cliente, desde, "encontrou ningu\u00e9m", numero, "volte a tentar?")
    dias = dias_da_lista(cliente, desde)
    exigir("os dias a escolher", len(dias) == 6 and len(set(dias)) == 6, "nao deu tres dias com duas partes", dias=len(dias))
    r = tocar_no_id(cliente, dias[1], "list_reply")
    escolhido = ":".join(dias[1].split(":")[2:])
    exigir("fica combinado", "combinado" in r["texto"] and numero in r["texto"] and entrega_de(encomenda)[3] == escolhido,
           "o dia nao ficou guardado", reply_id=r["id"])
    r = tocar_no_id(cliente, dias[4], "list_reply")
    exigir("o segundo toque", entrega_de(encomenda)[3] == escolhido and "J\u00e1 tinha escolhido" in r["texto"],
           "mudou o dia, ou nao disse qual vale", reply_id=r["id"])

    marcada("volta a sair", encomenda, "em_transito", "aguarda_pagamento")
    desde = agora()
    marcada("entrega-se por pagar", encomenda, "entregue", "aguarda_pagamento", recebido_por="cliente")
    avisado("o aviso de entregue", cliente, desde, "marcou o seu pedido como entregue", numero, "Recebeu o seu pedido?")
    dado = confirmar_o_dinheiro(cobranca, int(valor), 1)
    exigir("a loja confirma o dinheiro", dado == [["paga", "confirma", ""]], "a confirmacao foi recusada", decisao=dado)
    fechou = esperar(lambda: entrega_de(encomenda)[0] == "entregue", 90)
    exigir("o dinheiro fecha a encomenda", bool(fechou), "ficou paga e nao entregue", estados=entrega_de(encomenda)[:3])


def resposta_de(encomenda):
    """KAM-675: `(recebeu, quando)`; vazios enquanto o cliente nao responde."""
    return tuple(sql("/*q:resposta*/ SELECT coalesce(recebeu::text, ''), coalesce(respondeu_at::text, '') "
                     "FROM platform.order_deliveries WHERE order_id = '%s';" % encomenda)[0])


def confirmar_que_recebeu(cliente, encomenda, numero):
    exigir("sem resposta nada fica escrito", resposta_de(encomenda) == ("", ""), "a loja marcou, e ja conta como respondido")
    for rotulo in ("o cliente diz que recebeu", "repetir o toque"):
        r = tocar_no_id(cliente, "recebi:sim:" + numero)
        agora_esta = resposta_de(encomenda)
        exigir(rotulo, "Ficou registado que recebeu" in r["texto"] and agora_esta[0] == "true", "a resposta nao ficou escrita",
               reply_id=r["id"], resposta=agora_esta[0])
        if rotulo == "repetir o toque":
            exigir("repetir nao muda a hora", agora_esta == primeira, "escreveu outra vez")
        primeira = agora_esta


def levantada(cliente):
    global escrever, tocar_no_id
    # Ficam assim ate ao fim: os turnos do outro cliente passam sem nota.
    escrever, tocar_no_id = a_seguir(cliente, escrever), a_seguir(cliente, tocar_no_id)
    anotar(cliente)
    encomenda, numero = encomenda_de(cliente, "transferencia")
    anotar(cliente)
    escrever(cliente, "ja paguei")
    confirmar_como_o_dono(cliente)
    exigir("paga", bool(esperar(lambda: como_esta(encomenda)[0] == "paga", 90)), "o pagamento nao entrou",
           estados=como_esta(encomenda))
    esperar(lambda: como_esta(encomenda)[1] == "em_preparacao", 60)
    anotar(cliente)
    ate_pronta(encomenda)
    anotar(cliente)
    desde = agora()
    marcada("levantou-se", encomenda, "entregue", "entregue", recebido_por="outra_pessoa")
    avisado("o aviso de levantada", cliente, desde, "marcou o seu pedido como levantado", numero, "Recebeu o seu pedido?")
    confirmar_que_recebeu(cliente, encomenda, numero)
    anotar(cliente)
    exigir_a_sequencia()


def medir_a_saida():
    flags = {s: flag_do_pod(s, "COM_SAIDA_E_ENTREGA") for s in ("com", "com-pagamentos", "onboarding-web")}
    flags["estados"] = flag_do_pod("com", "COM_DELIVERY_ENABLED")
    flags["pergunta"] = flag_do_pod("com", "COM_PERGUNTA_SE_RECEBEU")
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("as flags e o ponto", set(flags.values()) == {"1"} and len(pontos) == 1,
           "falta uma flag, ou a loja nao tem um so ponto activo", flags=flags, pontos=len(pontos))
    antes = definicoes()
    primeiro, segundo, terceiro = Cliente(), Cliente(), Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        segundo.consentir("ola")
        levantada(segundo)
        velhas = as_nossas()
        for nome, (bairro, preco) in ZONAS.items():
            z = velhas.get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
            gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
        primeiro.consentir("ola")
        por_pagar_a_porta(primeiro, as_nossas()[list(ZONAS)[0]])
        terceiro.consentir("ola")
        paga_e_entregue(terceiro, as_nossas()[list(ZONAS)[0]])
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            desligar()
            repor_as_definicoes(antes)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            for c in [c for c in (primeiro, segundo, terceiro) if c.contacto and encomendas(c)]:
                clientes.remove(c)
                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("saida-e-entrega: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_saida()\n")
    # O ACTOR e as DEFINICOES daqui ficam por cima dos das pecas.
    partes = (stock, carrinho, consulta, pagamento, dados_do_cliente, entregas, numerario, preparacao, entrega_ao_domicilio)
    pecas = "".join(p.MEDICAO for p in partes) + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
