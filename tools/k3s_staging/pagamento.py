"""O meio de pagamento em `staging` (KAM-400): escolher, mudar de meio, e o aviso de pago com o valor.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as chamadas do painel da `stock`, as mensagens da `carrinho` e os
toques por id da `consulta`.

1. a lista dos meios esta no COM, e a flag em cada Pod do AGR;
2. so com a transferencia, o resumo di-la e nao pergunta;
3. a loja liga o numerario: o «Confirmar» pergunta «como quer pagar?» e nada fica encomendado; o toque
   regista uma encomenda com uma cobranca em numerario, sem os dados bancarios;
4. o toque no outro botao da mesma pergunta muda de meio: a primeira cobranca fica anulada e nasce a segunda, sem outra
   encomenda, e as instrucoes novas chegam;
5. a loja desliga o numerario: o toque nele nao muda nada, e diz que o pedido nao tem outra forma, porque so sobra a dele;
6. o cliente toca em «Ja paguei» (KAM-402), ouve o pedido do comprovativo e manda uma imagem: a cobranca continua a
   espera da loja; o dono confirma, o aviso traz o pedido, o valor e o estado, e o botao velho diz que ja esta pago;
   uma imagem a seguir ouve o mesmo, com «Procurar produto» e «Falar com um colega» (KAM-523);
7. com a flag do KAM-407, o mesmo aviso traz o comprovativo, um so; perguntar pelo pedido oferece o botao, e o toque
   repete-o; o numero de outra pessoa nao o mostra.

**Limites.** A confirmacao do dono e a funcao da base que o WhatsApp dele chama, com o confirmador da loja de ensaio, e
nao uma mensagem dele. O meio **escrito** nao se mede aqui: um texto so se liga a uma pergunta entregue, e a Meta recusa o
numero ficticio (mediu-se a 2026-12-24, e parou ai). O Multicaixa Express tambem nao: a loja de ensaio nao tem a conta do
facilitador. O ficheiro do comprovativo tem um `id` que nao existe na Meta: mede-se a resposta e que nao conta como prova,
e nao que se guarda nem que o dono o abre, que sao da volta no telefone.

**O que muda em `staging`.** A definicao do numerario volta ao que era, numa versao nova. Fica **uma encomenda
sintetica** paga do `stg-carregador`, com o contacto dela: a base nao deixa apaga-las. O dono da loja de ensaio pode
receber o aviso da declaracao. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. pagamento --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-400"
NUMERARIO = "pagamento.numerario_loja"
# O que sai por evento espera ate 120 s pela entrega da mensagem anterior (KAM-361), que a um numero ficticio nunca
# chega, e so depois tenta outra vez: mediu-se 2 min 40 s.
ESPERA_DO_EVENTO_S = 240


def definicoes_de_pagamento():
    return {i["chave"]: i for i in no_com("/internal/store-settings")["itens"] if i["chave"].startswith("pagamento.")}


def gravar_numerario(valor):
    """`None` volta a omissao da plataforma. Gravar o que ja la esta nao escreve nada."""
    no_com("/internal/update-store-setting", chave=NUMERARIO, valor=valor,
           versao=definicoes_de_pagamento()[NUMERARIO]["versao"])


def repor_o_numerario(antes):
    gravar_numerario(antes["valor"] if antes["daLoja"] else None)
    ficou = definicoes_de_pagamento()[NUMERARIO]
    igual = [ficou[k] for k in ("valor", "daLoja")] == [antes[k] for k in ("valor", "daLoja")]
    emitir("reposicao", igual, valor=ficou["valor"], da_loja=ficou["daLoja"])
    if not igual:
        raise Falhou("a definicao do numerario nao voltou ao de antes")


def do_cliente(cliente):
    """`[(numero, meio, [(metodo, estado) por tentativa])]` de cada encomenda do cliente."""
    linhas = sql("/*q:meios*/ SELECT o.numero_publico, coalesce(o.meio_pagamento, ''), coalesce(string_agg("
                 "c.metodo || ':' || c.estado, ',' ORDER BY c.tentativa), '') FROM platform.orders_mirror o "
                 "LEFT JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
                 "WHERE o.contact_id = '%s' GROUP BY o.id ORDER BY o.criado_at;" % cliente.contacto)
    return [(n, m, [tuple(c.split(":")) for c in cs.split(",") if c]) for n, m, cs in linhas]


def esperar_por(cliente, meio, cobrancas):
    """A unica encomenda do cliente com este meio e estas cobrancas, ou o que la estiver ao fim do prazo."""
    def ja_esta():
        feitas = do_cliente(cliente)
        return len(feitas) == 1 and feitas[0][1:] == (meio, cobrancas)
    return bool(esperar(ja_esta, 60)), do_cliente(cliente)


def saida_com(cliente, trecho, desde):
    """Uma mensagem do Assistente com este trecho, das que saem por evento e nao por resposta."""
    def textos():
        return [" ".join(bytes.fromhex(l[0]).decode().split()) for l in sql(
            "/*q:saidas*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex') FROM platform.agent_replies "
            "WHERE contact_id = '%s' AND criado_at > '%s';" % (cliente.contacto, desde))]
    return esperar(lambda: [t for t in textos() if trecho in t], ESPERA_DO_EVENTO_S) or []


def ate_ao_resumo(cliente):
    r = pedir_o_carregador(cliente)
    exigir("o resumo", len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar", reply_id=r["id"])
    return r


def confirmar_como_o_dono(cliente):
    """O que o WhatsApp do dono faz quando ele confirma: a mesma funcao, com o confirmador da loja."""
    linhas = sql("/*q:confirmar*/ " + dar_tempo("o.contact_id = '%s'" % cliente.contacto) +
                 "SET app.tenant_id = '%s'; SELECT m.decisao, coalesce(m.motivo, '') "
                 "FROM (SELECT c.id, c.amount_minor, (SELECT p.contact_id FROM platform.payment_confirmers p "
                 "WHERE p.tenant_id = c.tenant_id AND p.ativo AND p.papel = 'dono' LIMIT 1) AS dono "
                 "FROM platform.payment_charges c JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id "
                 "AND o.id = c.order_id WHERE o.contact_id = '%s' AND c.estado = 'pendente_confirmacao') x "
                 "CROSS JOIN LATERAL platform.manual_confirmar(x.id, x.dono, 'medicao-400-%s', x.amount_minor) m "
                 "WHERE x.dono IS NOT NULL;" % (TENANT, cliente.contacto, TRACO))
    exigir("o dono confirma", linhas == [["confirma", ""]], "a confirmacao foi recusada, ou a loja nao tem confirmador",
           decisao=linhas)


def comprar_e_mudar(cliente):
    r = ate_ao_resumo(cliente)
    exigir("um so meio", "Forma de pagamento: transfer" in r["texto"], "o resumo nao diz o meio", reply_id=r["id"])

    gravar_numerario(True)
    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toques = {i.split(":")[1]: i for i in ids_de(r, "meio:")}
    meios = list(toques)
    exigir("a pergunta", meios == ["transferencia", "numerario_loja"] and encomendas(cliente) == 0,
           "nao perguntou pelos dois, ou encomendou antes", reply_id=r["id"], meios=meios)
    antes = um("/*q:relogio*/ SELECT clock_timestamp();")
    tocar_no_id(cliente, toques["numerario_loja"])
    certo, feitas = esperar_por(cliente, "numerario_loja", [("cod", "emitida")])
    exigir("em numerario", certo, "nao ficou uma encomenda com uma cobranca em numerario", encomendas=feitas)
    exigir("as instrucoes do numerario", bool(saida_com(cliente, "na loja, quando for levantar", antes)),
           "o cliente nao recebeu como pagar")

    antes = um("/*q:relogio*/ SELECT clock_timestamp();")
    tocar_no_id(cliente, toques["transferencia"])
    certo, feitas = esperar_por(cliente, "transferencia", [("cod", "cancelada"), ("manual", "emitida")])
    # As instrucoes saem por evento, e podem ser ja a ultima mensagem: procura-se em todas.
    disse = bool(saida_com(cliente, "passou a ser transfer", antes))
    exigir("mudar de meio", certo and disse, "a primeira nao ficou anulada com a segunda emitida, ou nao o disse",
           disse=disse, encomendas=feitas)
    numero = feitas[0][0]
    exigir("as instrucoes novas", bool(saida_com(cliente, "Valor a transferir:", antes)),
           "o cliente nao recebeu os dados do meio novo")
    return numero


def o_comprovativo(cliente, numero, aviso, total):
    """KAM-407: no aviso de pago, na consulta, e nunca o de outra pessoa."""
    flags = flags_dos_pods("KAMBA_COMPROVATIVO_DA_VENDA")
    exigir("a flag do comprovativo", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    # O cliente pediu o artigo duas vezes, e o carrinho soma: a quantidade certa e a que a encomenda guardou.
    qty = um("/*q:quantidade*/ SELECT lines_snapshot->0->>'qty' FROM platform.orders_mirror WHERE contact_id = '%s';"
             % cliente.contacto)
    trechos = ("Comprovativo do pedido " + numero, "- %s \u00d7 " % qty, "Total: " + kz(total), "Meio de pagamento: Transfer",
               "Confirmado em: ", "n\u00e3o \u00e9 factura nem recibo fiscal")
    falta = [n for n, t in enumerate(trechos) if t not in aviso]
    exigir("o comprovativo no aviso", not falta, "falta-lhe um dos campos", falta=falta)
    r = escrever(cliente, "quero o comprovativo")
    exigir("o botao do comprovativo", ids_de(r, "comprovativo:") == ["comprovativo:" + numero],
           "a consulta nao o oferece", reply_id=r["id"])
    r = tocar_no_id(cliente, "comprovativo:" + numero)
    dito = " ".join(r["texto"].split())
    exigir("o comprovativo outra vez", dito.startswith(trechos[0]) and aviso.endswith(dito),
           "nao e o mesmo do aviso", reply_id=r["id"])
    outro = Cliente()
    outro.consentir("ola")
    r = tocar_no_id(outro, "comprovativo:" + numero)
    exigir("o comprovativo de outra pessoa", "nenhum pedido seu com esse" in r["texto"] and kz(total) not in r["texto"],
           "o numero de outro cliente serviu", reply_id=r["id"])


def dizer_que_pagou(cliente):
    """KAM-402: pelo botao da cobranca, e com um ficheiro a seguir, que nao prova nada. Devolve o botao."""
    flags = flags_dos_pods("KAMBA_COMPROVATIVO_DE_TRANSFERENCIA")
    exigir("a flag de ja paguei", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    toque = "paguei:" + um("/*q:cobranca*/ SELECT c.id FROM platform.payment_charges c JOIN platform.orders_mirror o "
                           "ON o.tenant_id = c.tenant_id AND o.id = c.order_id WHERE o.contact_id = '%s' "
                           "AND c.estado = 'emitida';" % cliente.contacto)
    r = tocar_no_id(cliente, toque)
    exigir("ja paguei", "em fotografia ou em PDF" in r["texto"] and do_cliente(cliente)[0][2][-1][1] == "pendente_confirmacao",
           "nao registou a declaracao, ou nao pediu o comprovativo", reply_id=r["id"])
    r = imagem(cliente, "o ficheiro do comprovativo")
    exigir("o ficheiro nao prova", "comprovativo" in r["texto"] and "pago" not in r["texto"] and
           do_cliente(cliente)[0][2][-1][1] == "pendente_confirmacao", "o ficheiro mudou o pagamento, ou diz que esta pago",
           reply_id=r["id"])
    return toque


def medir_o_meio():
    lista = flag_do_pod("com", "COM_MEIOS_DE_PAGAMENTO") or ""
    no_agr = flags_dos_pods("KAMBA_MEIOS_DE_PAGAMENTO")
    exigir("as flags", "numerario_loja" in lista.split(",") and bool(no_agr) and set(no_agr) == {"ligada"},
           "falta uma flag", com=lista, agr=no_agr)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(False)
        numero = comprar_e_mudar(cliente)
        gravar_numerario(False)
        r = tocar_no_id(cliente, "forma:numerario_loja:" + numero)
        ficou = do_cliente(cliente)
        exigir("o meio desligado", ficou[0][1] == "transferencia" and len(ficou[0][2]) == 2 and
               "n\u00e3o tem outra forma de pagamento" in r["texto"], "mudou para um meio desligado, ou nao o disse", reply_id=r["id"],
               encomendas=ficou)

        ja_paguei = dizer_que_pagou(cliente)
        desde = um("/*q:relogio*/ SELECT clock_timestamp();")
        confirmar_como_o_dono(cliente)
        pagos = saida_com(cliente, "Valor recebido:", desde)
        total = um("/*q:total*/ SELECT total_minor FROM platform.orders_mirror WHERE contact_id = '%s';" % cliente.contacto)
        exigir("o aviso de pago", len(pagos) == 1 and numero in pagos[0] and kz(int(total)) in pagos[0] and
               "est\u00e1 pago" in pagos[0], "o aviso nao traz o pedido, o valor e o estado", avisos=len(pagos))
        r = tocar_no_id(cliente, ja_paguei)
        exigir("o botao velho", "j\u00e1 est\u00e1 pago" in r["texto"], "nao diz que o pedido ja esta pago", reply_id=r["id"])
        r = imagem(cliente, "uma imagem depois de pago")
        exigir("a imagem depois de pago", "j\u00e1 est\u00e1 pago" in r["texto"] and
               set(r["opcoes"].values()) == {"img:procurar", "falar_com_humano"}, "nao diz que esta pago, ou nao tem saida",
               reply_id=r["id"], opcoes=len(r["opcoes"]))
        o_comprovativo(cliente, numero, pagos[0], int(total))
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
        raise aplicar.Recusado("pagamento: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_meio()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
