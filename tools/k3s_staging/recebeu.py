"""O cliente que diz que nao recebeu, em `staging` (KAM-675).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e a compra da `saida-e-entrega`, que mede o «Sim, recebi».

1. a flag da pergunta esta no `com`;
2. uma encomenda em numerario na entrega sai e a loja marca-a entregue: o cliente ouve que foi a loja que a marcou, e a
   pergunta; enquanto nao responde, nada fica escrito;
3. o cliente toca em «Nao recebi»: fica escrito, a encomenda nao muda de estado, e a conversa passa a uma pessoa com o motivo
   `reclamacao_grave`;
4. a loja corrige para «nao entregue»: a resposta, que era de outra entrega, deixa de valer e fica no registo.

**Limites.** A nota que a pessoa le no Chatwoot nao se abre: escreve-a o ensaio `test_recebeu_o_pedido` do AGR. O texto que sai
pela passagem nao fica escrito em lado nenhum. A encomenda **nunca se paga**, de proposito: duas reclamacoes de quem pagou, em 30
dias, sao um sinal contra a loja, e a loja e a de ensaio.

**O que muda em `staging`.** As definicoes voltam ao que eram, e as zonas desligam-se. Fica **uma encomenda sintetica** do
`stg-carregador` por pagar, que expira sozinha tres dias depois da falha, com o contacto dela e a conversa com uma pessoa. Nao
corras isto durante uma instalacao.

`python -m k3s_staging --root .. recebeu --ambiente staging --ssh <destino> --chave <chave>`.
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
    saida_e_entrega,
    stock,
    valores,
)

TEMPO_S = 900

MEDICAO = r'''
ACTOR = "medicao-KAM-675"
DEFINICOES = {"pagamento.numerario_loja": True, "pagamento.numerario_entrega": True, "encomendas.conferencia": True}


def passagens_de(cliente):
    return [l[0] for l in sql(
        "/*q:passagem*/ SELECT h.motivo FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s';" % cliente.contacto)]


def desfeita_de(encomenda):
    return sql("/*q:desfeita*/ SELECT coalesce(recebeu::text, '') FROM platform.order_delivery_log "
               "WHERE order_id = '%s' ORDER BY version DESC LIMIT 1;" % encomenda)[0][0]


def nao_recebeu(cliente, norte):
    encomenda, numero = encomendar_para_entregar(cliente, norte)[:2]
    ate_pronta(encomenda)
    marcada("sai por pagar", encomenda, "em_transito", "aguarda_pagamento")
    desde = agora()
    marcada("a loja marca-a entregue", encomenda, "entregue", "aguarda_pagamento", recebido_por="cliente")
    avisado("o aviso com a pergunta", cliente, desde, "marcou o seu pedido como entregue", numero, "Recebeu o seu pedido?")
    exigir("sem resposta nada fica escrito", resposta_de(encomenda) == ("", ""), "ja conta como respondido")

    antes = entrega_de(encomenda)
    cliente.enviar({"type": "interactive", "interactive": {
        "type": "button_reply", "button_reply": {"id": "recebi:nao:" + numero, "title": "x"}}})
    esperar(lambda: passagens_de(cliente), 90)
    exigir("nao recebeu, e passa a uma pessoa", passagens_de(cliente) == ["reclamacao_grave"],
           "a conversa nao passou, ou passou com outro motivo", motivos=passagens_de(cliente))
    exigir("nao recebeu, e fica escrito", resposta_de(encomenda)[0] == "false", "a resposta nao ficou na base",
           resposta=resposta_de(encomenda)[0])
    exigir("a encomenda nao muda", entrega_de(encomenda) == antes, "a resposta mexeu no estado", estados=entrega_de(encomenda)[:3])
    cliente.exigir_saida("nao recebi")
    cliente.exigir_modo("nao recebi", "humano")

    marcada("a loja corrige", encomenda, "falhada", "aguarda_pagamento", motivo="outro")
    exigir("a resposta era da outra entrega", resposta_de(encomenda) == ("", ""), "ficou escrita numa entrega que falhou")
    exigir("o que o cliente disse nao se apaga", desfeita_de(encomenda) == "false", "a correccao da loja apagou o nao recebi",
           registo=desfeita_de(encomenda))


def medir_o_recebeu():
    flags = {f: flag_do_pod("com", f) for f in ("COM_PERGUNTA_SE_RECEBEU", "COM_SAIDA_E_ENTREGA", "COM_DELIVERY_ENABLED")}
    exigir("as flags", set(flags.values()) == {"1"}, "falta uma flag no com", flags=flags)
    antes = definicoes()
    cliente = Cliente()
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        nome, (bairro, preco) = list(ZONAS.items())[0]
        z = as_nossas().get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
        gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
        cliente.consentir("ola")
        nao_recebeu(cliente, as_nossas()[nome])
    finally:
        with a_repor():
            desligar()
            repor_as_definicoes(antes)
            if cliente.contacto and encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("recebeu: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_recebeu()\n")
    # As pecas da `saida-e-entrega`, pela ordem dela; o ACTOR e as DEFINICOES daqui ficam por cima.
    partes = (stock, carrinho, consulta, pagamento, dados_do_cliente, entregas, numerario, preparacao, entrega_ao_domicilio,
              saida_e_entrega)
    return texto.replace(conversa.ANCORA, "".join(p.MEDICAO for p in partes) + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
