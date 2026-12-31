"""O pagamento que nao fecha a primeira, em `staging` (KAM-403): recusado, em parte, sem resposta e expirado.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. a flag esta no PAY e em cada Pod do AGR;
2. o cliente pergunta antes e depois do «paguei»: ouve que o pagamento esta em processamento;
3. a loja diz que nao recebeu: o aviso traz o prazo, «Tentar outra vez» e «Outro meio», e tentar da as instrucoes da mesma
   cobranca. Com um so meio activo, quem pergunta ja nao ve «Outro meio»;
4. a loja diz duas vezes um valor abaixo do total: o cliente ouve o recebido e o em falta, e paga so o que falta. Entre
   uma e outra diz que ja pagou o resto: a consulta diz o recebido e o por confirmar, e o cartao do «Hoje» diz a loja o que ela
   ja confirmou, sem o total nem o que falta (KAM-510);
5. a loja nao responde: o cliente ouve o aviso, e depois o pedido expira com o «Refazer pedido», sem «Tentar outra vez».
   Das 20h as 8h de Luanda esse ultimo aviso nao sai, e mede-se que ficou guardado para as oito (KAM-477).

**Limites.** O que a loja responde e a funcao da base que o WhatsApp do dono chama, com o confirmador da loja de ensaio, e
nao uma mensagem dele: isso prova-se no telefone. As 23 horas do silencio empurram-se na base, so nas linhas desta cobranca.
O aviso ve-se ser escrito, e nao chegar, porque a Meta recusa o numero ficticio.

**O que muda em `staging`.** A definicao do numerario volta ao que era, numa versao nova. Ficam **duas encomendas
sinteticas** do `stg-carregador`, uma paga e uma expirada, com o contacto delas: a base nao deixa apaga-las. Nao corras isto
durante uma instalacao.

`python -m k3s_staging --root .. incompletos --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 2400

MEDICAO = r'''
ACTOR = "medicao-KAM-403"

# No Pod do painel: a pagina do dia como as rotas dele a fazem. Do cartao saem so perguntas respondidas, e nunca o texto.
NODE_HOJE = """
let t = '';
for await (const p of process.stdin) t += p;
const { tenant, actor, numero, contem } = JSON.parse(t);
const { ComercioPorHttp } = await import(process.cwd() + '/services/onboarding-web/src/painel/comercio.ts');
const { paginaDoDia } = await import(process.cwd() + '/services/onboarding-web/src/painel/dia.ts');
const com = new ComercioPorHttp(process.env.ONBOARDING_COM_INTERNO_URL, process.env.KAMBA_SECRET_COM_INTERNAL_TOKEN);
const r = await com.lerODia(tenant, { id: actor, traceId: actor });
if (r.tipo !== 'ok') process.stdout.write(JSON.stringify({ tipo: r.tipo, erro: r.erro }));
else {
  const cartao = paginaDoDia('n', r.valor, true).split('<div class="cartao">').find((c) => c.includes('>' + numero + '</a>'));
  process.stdout.write(JSON.stringify({ tipo: 'ok', cartao: cartao !== undefined, contem: contem.map((x) => (cartao ?? '').replace(/[^\\S ]/g, ' ').includes(x)) }));
}
"""


def cartao_do_dia(numero, contem):
    feito = no_pod("onboarding-web", NODE_HOJE, json.dumps({"tenant": TENANT, "actor": ACTOR, "numero": numero, "contem": contem}))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)


def aviso_com(cliente, trecho, desde):
    """A mensagem que saiu por evento com este trecho: `{texto, opcoes}`, ou `None`. O texto nunca se imprime."""
    def procurar():
        for texto, opcoes in sql(
                "/*q:avisos*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to(("
                "coalesce(botoes, '[]'::jsonb) || coalesce(lista, '[]'::jsonb))::text, 'UTF8'), 'hex') "
                "FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s';" % (cliente.contacto, desde)):
            texto = " ".join(bytes.fromhex(texto).decode().split())
            if trecho in texto:
                return {"texto": texto, "opcoes": {o["titulo"]: o["id"] for o in json.loads(bytes.fromhex(opcoes).decode())}}
        return None
    return esperar(procurar, ESPERA_DO_EVENTO_S)


def agora():
    return um("/*q:relogio*/ SELECT clock_timestamp();")


def recusar(cobranca, vez):
    return sql("/*q:recusado*/ SET app.tenant_id = '%s'; SELECT n.recusada FROM platform.payment_confirmers p "
               "CROSS JOIN LATERAL platform.pagamento_manual_recusar('%s', p.contact_id, 'medicao-403-%s-%s') n "
               "WHERE p.tenant_id = '%s' AND p.ativo AND p.papel = 'dono' LIMIT 1;"
               % (TENANT, cobranca, TRACO, vez, TENANT))


def receber(cobranca, valor, vez):
    return sql("/*q:recebido*/ " + dar_tempo("o.id = (SELECT c.order_id FROM platform.payment_charges c WHERE c.id = '%s')" % cobranca) +
               "SET app.tenant_id = '%s'; SELECT n.estado_novo, n.decisao, coalesce(n.motivo, '') "
               "FROM platform.payment_confirmers p CROSS JOIN LATERAL platform.pagamento_manual_receber("
               "'%s', p.contact_id, 'medicao-403-%s-%s', %d) n WHERE p.tenant_id = '%s' AND p.ativo "
               "AND p.papel = 'dono' LIMIT 1;" % (TENANT, cobranca, TRACO, vez, valor, TENANT))


def envelhecer(cobranca, horas):
    """O tempo empurra-se na base, so nas linhas desta cobranca."""
    sql("/*q:envelhecer*/ UPDATE platform.manual_confirmations SET criado_at = criado_at - interval '%d hours' "
        "WHERE tenant_id = '%s' AND charge_id = '%s';" % (horas, TENANT, cobranca))


def exigir_igual(rotulo, cliente, antes, estado):
    vista = a_ultima(cliente)
    exigir(rotulo, (vista[0], vista[3], vista[4]) == (antes[0], antes[3], estado), "nasceu outra encomenda ou outra "
           "cobranca, ou o estado nao e o esperado", encomenda=vista)
    return vista


def encomendar_por_transferencia(cliente, quantas):
    """So devolve com as instrucoes ja escritas: saem por evento, e podiam passar pela resposta seguinte."""
    r = ate_ao_resumo(cliente)
    desde = agora()
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    toques = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "transferencia"]
    if toques:
        tocar_no_id(cliente, toques[0])
    certa, vista = esperar_pela_ultima(cliente, lambda v: v[4] == "emitida")
    exigir("a encomenda %d" % quantas, certa and encomendas(cliente) == quantas, "nao ficou com a cobranca emitida",
           encomenda=vista)
    exigir("as instrucoes da encomenda %d" % quantas, bool(saida_com(cliente, "Valor a transferir:", desde)),
           "o cliente nao recebeu como pagar", encomenda=vista)
    return vista


def o_que_a_loja_nao_recebeu(cliente):
    """Os dois meios activos. Devolve a encomenda, outra vez por pagar."""
    vista = encomendar_por_transferencia(cliente, 1)
    r = escrever(cliente, PERGUNTA)
    exigir("em processamento", vista[1] in r["texto"] and "em processamento" in r["texto"], "nao o disse a quem perguntou",
           reply_id=r["id"])
    escrever(cliente, "ja paguei")
    r = escrever(cliente, PERGUNTA)
    exigir("por confirmar", "ainda o est\u00e1 a confirmar" in r["texto"], "nao disse que a loja esta a confirmar",
           reply_id=r["id"])

    desde = agora()
    dado = recusar(vista[3], "nao")
    exigir("a recusa", dado == [["t"]], "a loja nao conseguiu recusar", resultado=dado)
    aviso = aviso_com(cliente, "n\u00e3o recebeu o pagamento", desde)
    exigir("o aviso da recusa", bool(aviso) and vista[1] in aviso["texto"] and "pode pagar at\u00e9" in aviso["texto"] and
           [i.split(":")[0] for i in aviso["opcoes"].values()] == ["tentar", "outro", "falar_com_humano"],
           "falta o pedido, o prazo ou um botao", opcoes=sorted(aviso["opcoes"].values()) if aviso else None)
    r = tocar_no_id(cliente, "outro:" + vista[1])
    exigir("outro meio", any(i.startswith("forma:numerario_loja:") for i in r["opcoes"].values()),
           "nao ofereceu o outro meio", reply_id=r["id"])
    r = tocar_no_id(cliente, "tentar:" + vista[1])
    exigir("tentar outra vez", vista[1] in r["texto"] and kz(int(vista[5])) in r["texto"], "nao repetiu as instrucoes",
           reply_id=r["id"])
    vista = exigir_igual("a mesma cobranca", cliente, vista, "emitida")
    gravar_numerario(False)
    r = escrever(cliente, PERGUNTA)
    exigir("um so meio", bool(ids_de(r, "tentar:")) and not ids_de(r, "outro:"),
           "ofereceu outro meio sem haver, ou nao deixou tentar", reply_id=r["id"])
    return vista


def o_que_a_loja_recebeu_em_parte(cliente, vista):
    cobranca, total = vista[3], int(vista[5])
    # Um terco, e nao metade: um valor igual ao da ultima parte pede outra vez confirmacao.
    parte = total // 300 * 100
    falta = total - parte
    dado = receber(cobranca, parte, "parte-1")
    exigir("um valor a menos, uma vez", dado == [["emitida", "rejeita", "valor_nao_bate"]], "nao foi tratado como engano",
           decisao=dado)
    desde = agora()
    dado = receber(cobranca, parte, "parte-2")
    exigir("um valor a menos, duas vezes", dado == [["emitida", "parcial", ""]], "nao ficou em parte", decisao=dado)
    aviso = aviso_com(cliente, "s\u00f3 uma parte", desde)
    exigir("o aviso da parte", bool(aviso) and "Valor recebido: " + kz(parte) in aviso["texto"] and
           "Valor em falta: " + kz(falta) in aviso["texto"] and
           list(aviso["opcoes"].values()) == ["resto:" + vista[1], "falar_com_humano"],
           "faltam os valores ou os botoes", opcoes=sorted(aviso["opcoes"].values()) if aviso else None)
    r = tocar_no_id(cliente, "resto:" + vista[1])
    exigir("pagar o que falta", kz(falta) in r["texto"] and kz(total) not in r["texto"], "as instrucoes nao pedem so o que falta",
           reply_id=r["id"])
    exigir_igual("a cobranca da parte", cliente, vista, "emitida")
    escrever(cliente, "ja paguei")
    r = escrever(cliente, PERGUNTA)
    exigir("o recebido e o por confirmar", all(x in r["texto"] for x in ("Total: " + kz(total), "Valor recebido: " + kz(parte), "Valor por confirmar: " + kz(falta)))
           and "Valor em falta" not in r["texto"], "a consulta nao diz as tres contas", reply_id=r["id"])
    visto = cartao_do_dia(vista[1], ["J\u00e1 confirmou %s desta encomenda. Falta confirmar o resto." % kz(parte), kz(total), kz(falta)])
    exigir("o cartao do Hoje diz so o que a loja confirmou", visto.get("contem") == [True, False, False],
           "falta a frase, ou mostra o total ou o que falta", **visto)
    desde = agora()
    dado = receber(cobranca, falta, "resto")
    exigir("o resto", dado == [["paga", "confirma", ""]], "o que faltava nao pagou a cobranca", decisao=dado)
    certa, ficou = esperar_pela_ultima(cliente, lambda v: v[2] == "paga")
    exigir("a encomenda paga", certa, "o pagamento nao chegou a encomenda", encomenda=ficou)
    exigir("o aviso de pago", bool(aviso_com(cliente, "Valor recebido: " + kz(total), desde)),
           "o cliente nao ouviu que o total esta pago")


def o_que_a_loja_nao_responde(cliente):
    vista = encomendar_por_transferencia(cliente, 2)
    escrever(cliente, "ja paguei")
    exigir_igual("a espera da loja", cliente, vista, "pendente_confirmacao")
    desde = agora()
    envelhecer(vista[3], 24)
    aviso = aviso_com(cliente, "ainda n\u00e3o confirmou", desde)
    exigir("o aviso do silencio", bool(aviso) and
           [i.split(":")[0] for i in aviso["opcoes"].values()] == ["pago", "tentar", "falar_com_humano"],
           "o cliente nao foi avisado, ou falta um botao", opcoes=sorted(aviso["opcoes"].values()) if aviso else None)
    exigir_igual("volta a esperar pelo pagamento", cliente, vista, "emitida")

    desde = agora()
    envelhecer(vista[3], 24)
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges SET valid_until = now() - interval '20 minutes' "
        "WHERE tenant_id = '%s' AND id = '%s' AND estado = 'emitida';" % (TENANT, vista[3]))
    certa, ficou = esperar_pela_ultima(cliente, lambda v: (v[2], v[4], v[6]) == ("expirada", "expirada", "0"))
    exigir("expira e solta o stock", certa, "a cobranca, a encomenda ou a reserva ficaram de pe", encomenda=ficou)
    if um("/*q:hora*/ SELECT extract(hour FROM now() AT TIME ZONE 'Africa/Luanda') NOT BETWEEN 8 AND 19;") == "t":
        # Das 20h as 8h o aviso de expirado espera pela manha (KAM-477), e a medicao nao fica ate la.
        guardado = esperar(lambda: sql(
            "/*q:de-noite*/ SELECT motivo FROM platform.held_notices WHERE tipo = 'order.expired' "
            "AND destinatario = 'cliente' AND estado = 'guardado' AND order_id = '%s';" % vista[0]
        ) == [["horas_de_silencio"]], ESPERA_DO_EVENTO_S)
        sql("/*q:calar*/ UPDATE platform.held_notices SET estado = 'calado', motivo = 'ja_nao_e_verdade' "
            "WHERE estado = 'guardado' AND order_id = '%s';" % vista[0])
        exigir("de noite o aviso fica para as oito", bool(guardado), "o aviso do expirado saiu, ou nao se guardou",
               encomenda=vista[0])
        return
    aviso = aviso_com(cliente, "O prazo para pagar", desde)
    exigir("refazer, e nao tentar", bool(aviso) and "refazer:" + vista[1] in aviso["opcoes"].values() and
           not ids_de(aviso, "tentar:"), "o aviso nao traz so o refazer",
           opcoes=sorted(aviso["opcoes"].values()) if aviso else None)


def medir_os_incompletos():
    no_pay, no_agr = flag_do_pod("pay", "KAMBA_PAGAMENTOS_INCOMPLETOS"), flags_dos_pods("KAMBA_PAGAMENTOS_INCOMPLETOS")
    exigir("as flags", no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag",
           pay=no_pay, agr=no_agr)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(True)
        vista = o_que_a_loja_nao_recebeu(cliente)
        o_que_a_loja_recebeu_em_parte(cliente, vista)
        o_que_a_loja_nao_responde(cliente)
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
        raise aplicar.Recusado("incompletos: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_incompletos()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
