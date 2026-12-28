"""O motivo de uma passagem que so abre mais tarde, em `staging` (KAM-476).

Ferramenta de medicao, nao gate: reusa o guiao do G2, a encomenda da `preparacao` e a paragem do Chatwoot da
`passagem-falhada`. **Para o Chatwoot de `staging` uns minutos** e repoe-no no fim, mesmo quando falha: nao se corre com
ninguem na loja, nem durante uma instalacao.

1. duas encomendas em numerario, em conferencia, numa loja que nao oferece saidas para um artigo em falta;
2. com o Chatwoot em baixo falta um artigo em cada uma: as passagens ficam `degraded`, com o texto guardado na base;
3. a loja encontra o artigo da segunda, e o Chatwoot volta: cada cliente recebe uma so mensagem, o texto larga-se da base,
   e so o da segunda e recusado por ja nao ser verdade.

**Limites.** O texto que sai pelo HND nao fica escrito em lado nenhum: ve-se que estava guardado, que saiu uma mensagem e que
o HND nao o trocou pelo generico. As palavras lem-se no ensaio. Ficam **duas encomendas sinteticas** do `stg-carregador`, por
pagar, com os contactos delas e com uma pessoa.

`python -m k3s_staging --root .. passagem-com-motivo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, passagem_falhada, preparacao, stock, valores

MEDICAO = r'''
DEFINICOES = {"pagamento.numerario_loja": True, "encomendas.conferencia": True,
              "encomendas.falta_seguir": False, "encomendas.falta_reembolso": False}


def avisos_da_passagem(cliente):
    """As mensagens da passagem que chegaram a Graph. A Meta recusa o cliente sintetico e nunca lhe da `wamid`: conta-se o desfecho."""
    return len([l for l in sql(
        "/*q:avisos_da_passagem*/ SELECT o.id, o.state, coalesce(o.error_code::text, '') FROM platform.outbound_messages o "
        "JOIN platform.handoffs h ON o.idempotency_key = 'hnd:' || h.handoff_id || ':msg' "
        "JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s' AND o.contact_id = c.contact_id;" % cliente.contacto) if de(l) in FINAIS])


def passagem_de(cliente):
    """`(estado, tem conversa la fora, tem o texto e o evento guardados, mensagens ao cliente)`."""
    linhas = sql(
        "/*q:com_motivo*/ SELECT h.status, h.external_id IS NOT NULL, h.mensagem IS NOT NULL AND h.event_id IS NOT NULL "
        "FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s';" % cliente.contacto)
    avisos = avisos_da_passagem(cliente)
    return [(l[0], l[1] == "t", l[2] == "t", avisos) for l in linhas]


def no_registo_do_hnd(desde, *desfechos):
    vistos = dict.fromkeys(desfechos, 0)
    for pod in pods_de("worker-canal-hnd"):
        feito = kubectl("-n", ESPACO, "logs", pod, "--since-time=" + desde, tempo=60)
        if feito.returncode != 0:
            raise Falhou("inconclusivo: o registo do HND nao se leu")
        for d in desfechos:
            vistos[d] += feito.stdout.count(d)
    return vistos


def com_artigo_em_falta(cliente, encomenda):
    r = no_com("/internal/report-missing-item", order_id=encomenda, linhas=[{"sku": ARTIGO, "qty": 1}])
    exigir("o artigo em falta", r["feito"], "a loja nao o conseguiu registar", recusa=r.get("motivo"))
    esperada = [("degraded", False, True, 0)]
    esperar(lambda: passagem_de(cliente) == esperada, 180)
    exigir("o texto espera na base", passagem_de(cliente) == esperada, "a passagem nao ficou com o texto guardado",
           passagem=passagem_de(cliente))
    return r["faltaId"]


def medir_o_motivo():
    antes = definicoes()
    clientes_da_medicao = [Cliente(), Cliente()]
    if prontas() != "1|1|1":
        raise Falhou("inconclusivo: o Chatwoot nao estava pronto, com uma replica, antes de comecar")
    try:
        for chave, valor in DEFINICOES.items():
            no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
        encomendadas = []
        for cliente in clientes_da_medicao:
            cliente.consentir("ola")
            encomenda, _ = encomenda_de(cliente, "numerario_loja")
            dar("em preparacao", encomenda, "em_preparacao")
            dar("em conferencia", encomenda, "em_conferencia")
            encomendadas.append(encomenda)
        try:
            replicas(0)
            if not esperar(lambda: prontas() == "0||", 120):
                raise Falhou("inconclusivo: o Chatwoot nao parou")
            desde = hora()
            faltas = [com_artigo_em_falta(c, e) for c, e in zip(clientes_da_medicao, encomendadas)]
            r = no_com("/internal/resolve-missing-item", falta_id=faltas[1])
            exigir("a loja encontrou o segundo artigo", r["feito"], "a falta nao fechou", recusa=r.get("motivo"))
        finally:
            with a_repor():
                replicas(1)
                voltou = bool(esperar(lambda: prontas() == "1|1|1", 300))
                emitir("reposicao do Chatwoot", voltou)
                if not voltou:
                    raise Falhou("o Chatwoot nao voltou em 300 s")
        fim = [("degraded", True, False, 1)]
        esperar(lambda: all(passagem_de(c) == fim for c in clientes_da_medicao), ESPEC_REABERTURA)
        for nome, cliente in zip(("com o motivo", "com a falta resolvida"), clientes_da_medicao):
            exigir("a passagem abre-se " + nome, passagem_de(cliente) == fim, "nao saiu uma so mensagem, ou o texto ficou na base",
                   passagem=passagem_de(cliente))
        registo = no_registo_do_hnd(desde, "texto_da_passagem_ja_nao_vale", "texto_da_passagem_por_confirmar")
        exigir("so o texto que deixou de ser verdade nao sai", list(registo.values()) == [1, 0],
               "o HND trocou textos a mais ou a menos", registo=registo)
    finally:
        with a_repor():
            repor_as_definicoes(antes)
            for c in [c for c in clientes_da_medicao if c.contacto and encomendas(c)]:
                clientes.remove(c)
                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("passagem-com-motivo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_motivo()\n")
    # As pecas da `preparacao` e da `passagem-falhada`; as DEFINICOES daqui ficam por cima.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO
    medicao = (passagem_falhada.MEDICAO + MEDICAO).replace("ESPEC_REABERTURA", str(passagem_falhada.ESPERA_DA_REABERTURA_S))
    return texto.replace(conversa.ANCORA, pecas + medicao + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(
        transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=2400, em_directo=True
    )
