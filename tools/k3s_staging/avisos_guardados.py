"""O aviso que nasce com a conversa num colega, em `staging` (KAM-475): guardado, anotado ao colega, e dado na volta.

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `pagamento` e os passos da `preparacao`. Pede um ponto
de levantamento activo, que a `levantamento` deixa.

1. o cliente encomenda por transferencia, diz que pagou, e pede uma pessoa: a conversa fica com um colega;
2. o dono confirma o pagamento e a loja leva a preparacao ate «pronta»: **ao cliente nao sai nada**, e os avisos ficam
   guardados;
3. o colega recebe no Chatwoot uma nota privada com o pedido pronto, e o painel mostra o cliente por avisar;
4. o colega resolve a conversa no Chatwoot: sem o cliente escrever, sai **uma so mensagem**, a de pronta com a morada; os
   passos que ela substitui calam-se, com o motivo escrito, e o painel deixa de o mostrar por avisar. Com a
   `KAMBA_COMPROVATIVO_DA_VENDA` (KAM-407), o aviso de pago sai tambem, porque leva o comprovativo.

**Limites.** Quem resolve e o `rails runner` no Pod do Chatwoot, e nao uma pessoa no ecra dele: o aviso ao HND sai pelo
caminho normal do Chatwoot. Nao se mede a volta pelo dono, por `/bot`, pelo «Continuar» nem pelo prazo da pausa, que os
ensaios cobrem, nem o aviso fora da janela de 24 horas.

**O que muda em `staging`.** Fica **uma encomenda sintetica** paga do `stg-carregador`, com o contacto dela: a base nao
deixa apaga-la. A conversa do Chatwoot apaga-se. O dono da loja de ensaio pode receber o aviso da declaracao. Nao corras
isto durante uma instalacao.

`python -m k3s_staging --root .. avisos-guardados --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock, valores

TEMPO_S = 1200

#: Tambem a usa a `resposta-da-pessoa`.
NO_CHATWOOT = r'''
def no_chatwoot(ruby, entrada):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--",
                    *(ESPEC["lancador"] + ["bundle", "exec", "rails", "runner", ruby]),
                    entrada=json.dumps(entrada), tempo=300)
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Chatwoot nao respondeu: codigo %d" % feito.returncode)
'''

MEDICAO = NO_CHATWOOT + r'''
ACTOR = "medicao-KAM-475"
# No Chatwoot, com o ambiente dele. Saida: contagens, e nunca o texto das notas.
AVISOS_NO_CHATWOOT = """
# medicao avisos-guardados
pedido = JSON.parse(STDIN.read)
conversa = Conversation.where("custom_attributes->>'handoffId' = ?", pedido["passagem"]).first
notas = conversa ? conversa.messages.where(private: true).pluck(:content).map(&:to_s) : []
notas = notas.select { |n| n.include?(pedido["numero"]) }
# KAM-509: a da passagem, com o motivo numa frase e o ponto do pedido, sem codigos.
lida = notas.any? { |n| n.include?("O cliente pediu para falar com uma pessoa.") &&
                        n.match?(/^Pedido #{Regexp.escape(pedido["numero"])}: [^=;_]+\\.$/) && !n.match?(/[=;_]/) }
conversa.resolved! if conversa && pedido["resolver"]
puts JSON.generate({ conversa: !conversa.nil?, notas: notas.size, lida: lida,
                     prontas: notas.count { |n| n.include?("pronto para levantar") } })
"""


def guardados(encomenda):
    """`{tipo: (estado, motivo, anotado)}` dos avisos ao cliente desta encomenda; do mesmo tipo, o mais recente."""
    return {t: (e, m, n == "t") for t, e, m, n in sql(
        "/*q:guardados*/ SELECT tipo, estado, motivo, nota_at IS NOT NULL FROM platform.held_notices "
        "WHERE order_id = '%s' AND destinatario = 'cliente' ORDER BY criado_at;" % encomenda)}


def ao_cliente(cliente, desde):
    """`(respostas, envios, travados)` desde ai. Um travado e uma mensagem que ja ia a sair quando o colega entrou: fica a
    linha dela, em `suppressed_by_human`, e o cliente nao a recebe. As repeticoes do aviso de consentimento nao contam: um
    numero ficticio recusa a entrega, elas saem aos 60 s, e nao sao do Assistente."""
    respostas, envios, travados = sql(
        "/*q:ao_cliente*/ SELECT (SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s'), "
        "count(*) FILTER (WHERE state <> 'suppressed_by_human'), count(*) FILTER (WHERE state = 'suppressed_by_human') "
        "FROM platform.outbound_messages WHERE contact_id = '%s' AND created_at > '%s' "
        "AND coalesce(idempotency_key, '') NOT LIKE 'aviso:%%:r%%';"
        % (cliente.contacto, desde, cliente.contacto, desde))[0]
    return int(respostas), int(envios), int(travados)


def por_avisar(encomenda):
    """O que o painel le do COM: se a encomenda esta marcada com o cliente por avisar."""
    return no_com("/internal/get-order", order_id=encomenda).get("clientePorAvisar") is True


def comprar_e_dizer_que_pagou(cliente):
    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    # A loja pode ter mais do que um meio ligado: so entao se pergunta.
    meio = [i for i in ids_de(r, "meio:") if i.split(":")[1] == "transferencia"]
    if meio:
        tocar_no_id(cliente, meio[0])
    certo = esperar(lambda: len(do_cliente(cliente)) == 1 and do_cliente(cliente)[0][2], 60)
    exigir("a encomenda", bool(certo), "nao ficou uma encomenda com a cobranca dela")
    encomenda, numero = sql("/*q:encomenda*/ SELECT id, numero_publico FROM platform.orders_mirror WHERE contact_id = '%s';"
                            % cliente.contacto)[0]
    esperar(lambda: como_esta(encomenda)[0] == "aguarda_pagamento", 90)
    escrever(cliente, "ja paguei")
    return encomenda, numero


def com_o_colega(cliente, encomenda, numero, passagem):
    # KAM-509: antes de a loja mexer no pedido, o colega ja le porque o chamaram e em que ponto ele esta.
    lida = esperar(lambda: no_chatwoot(AVISOS_NO_CHATWOOT, {"passagem": passagem, "numero": numero, "resolver": False})["lida"], 60)
    exigir("a nota da passagem diz o motivo e o pedido", bool(lida), "falta a frase ou o pedido, ou leva um codigo")
    desde = agora()
    confirmar_como_o_dono(cliente)
    comecou = esperar(lambda: como_esta(encomenda)[:2] == ("paga", "em_preparacao"), 90)
    exigir("paga com o colega", bool(comecou), "o pagamento nao comecou a preparacao", order_id=encomenda)
    dar("em conferencia", encomenda, "em_conferencia")
    dar("pronta com o colega", encomenda, "pronta")
    # Dois avisos: o de pago, e o da preparacao. Cada passo dela e um evento, e so contam os que avisam.
    anotados = esperar(lambda: [t for t, (e, _, n) in guardados(encomenda).items() if e == "guardado" and n
                                and t == "order.preparation_changed"], ESPERA_DO_EVENTO_S)
    vistos = guardados(encomenda)
    exigir("guardados e anotados", bool(anotados) and all(e in ("guardado", "calado") for e, _, _ in vistos.values()),
           "um aviso nao ficou guardado, ou o colega nao foi avisado", avisos=vistos)
    nota = no_chatwoot(AVISOS_NO_CHATWOOT, {"passagem": passagem, "numero": numero, "resolver": False})
    exigir("a nota do colega", nota["conversa"] and nota["prontas"] == 1, "o colega nao ve uma nota com o pedido pronto", **nota)
    exigir("por avisar no painel", por_avisar(encomenda), "a encomenda nao o diz", order_id=encomenda)
    saiu = ao_cliente(cliente, desde)
    exigir("nada ao cliente", saiu[:2] == (0, 0) and cliente.modo() == "humano", "o assistente falou por cima do colega",
           respostas=saiu[0], envios=saiu[1], travados=saiu[2], modo=cliente.modo())


def a_volta(cliente, encomenda, numero, passagem, morada):
    desde = agora()
    no_chatwoot(AVISOS_NO_CHATWOOT, {"passagem": passagem, "numero": numero, "resolver": True})
    exigir("a conversa volta", bool(esperar(lambda: cliente.modo() == "bot", 90)), "o resolvido nao a devolveu ao assistente",
           modo=cliente.modo())
    avisado("o aviso na volta", cliente, desde, "pronto para levantar", numero, morada)
    esperar(lambda: "guardado" not in [e for e, _, _ in guardados(encomenda).values()], 60)
    vistos = guardados(encomenda)
    # KAM-407: nenhum outro aviso leva o comprovativo, e por isso o de pago nao se cala com o de pronta.
    saem = {"order.preparation_changed"}
    if set(flags_dos_pods("KAMBA_COMPROVATIVO_DA_VENDA")) == {"ligada"}:
        saem.add("order.paid")
        exigir("o comprovativo na volta", len(saida_com(cliente, "Comprovativo do pedido " + numero, desde)) == 1,
               "o aviso de pago perdeu-se com o de pronta")
    exigir("os outros calam-se", all(e == ("enviado" if t in saem else "calado") for t, (e, _, _) in vistos.items()),
           "um passo antigo ficou por dar, ou saiu tambem", avisos=vistos)
    saiu = ao_cliente(cliente, desde)
    exigir("uma so mensagem", saiu[0] == len(saem), "o cliente recebeu mais do que o estado de agora", respostas=saiu[0])
    exigir("ja avisado no painel", not por_avisar(encomenda), "a encomenda ainda o da por avisar", order_id=encomenda)


def medir_os_avisos_guardados():
    flags = {s: flag_do_pod(s, "COM_PREPARACAO") for s in ("com", "com-pagamentos", "onboarding-web")}
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a flag e o ponto", set(flags.values()) == {"1"} and len(pontos) == 1,
           "falta uma flag, ou a loja nao tem um so ponto activo", flags=flags, pontos=len(pontos))
    cliente, passagem = Cliente(), ""
    try:
        cliente.consentir("ola")
        encomenda, numero = comprar_e_dizer_que_pagou(cliente)
        passagem = pedir_humano(cliente)
        com_o_colega(cliente, encomenda, numero, passagem)
        a_volta(cliente, encomenda, numero, passagem, " ".join(pontos[0]["endereco"].split()))
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras): a conversa do Chatwoot dele apaga-se aqui.
            if cliente.contacto and encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente),
                       chatwoot=no_chatwoot(ESPEC["ruby"], [passagem]) if passagem else None)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("avisos-guardados: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_avisos_guardados()\n")
    # Os passos da loja sao os da `preparacao`; o ACTOR daqui fica por cima.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
