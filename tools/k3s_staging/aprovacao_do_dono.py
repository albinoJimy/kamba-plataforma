"""A loja aceita ou recusa um pedido antes de se cobrar, em `staging` (KAM-432).

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `pagamento`, as leituras da `preparacao` e o dono ficticio
da `jornada`. Pede um ponto de levantamento activo, que a `levantamento` deixa.

1. a flag esta no `com` e no `onboarding-web`, e a loja passa a aceitar cada pedido, com o prazo mais curto;
2. um cliente compra: ouve que falta a loja, nao ha cobranca nem reserva, e a consulta diz o mesmo;
3. o dono recebe o pedido no WhatsApp, sem o valor, e aceita-o pelo botao: nasce uma so cobranca, o stock fica reservado e o
   cliente recebe como pagar; o segundo toque diz que ja estava aceite, e nao nasce outra;
4. outro compra e a loja recusa pela chamada do painel: o cliente ouve a razao, e nada se cobra;
5. o terceiro compra e ninguem responde: passado o prazo, a tarefa cancela o pedido e o cliente ouve-o.

**Limites.** O dono e ficticio, e a pagina do painel nao se abre: chama-se a rota do COM, como ela. O prazo do passo 5 nao se
espera: recua-se na base, e espera-se so pela tarefa `prazo-do-dono`. O stock que falta ao aceitar e as respostas ao mesmo
tempo estao em `db/tests_entrada/test_aprovacao.py`.

**O que muda em `staging`.** As tres definicoes voltam ao que eram, em versoes novas. Ficam **tres encomendas sinteticas** do
`stg-carregador`, uma por pagar e duas canceladas, com os contactos delas: a base nao deixa apaga-las. Enquanto corre, um
cliente verdadeiro da loja de ensaio tambem espera pela loja. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. aprovacao-do-dono --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, preparacao, stock, valores

TEMPO_S = 1800

MEDICAO = r'''
ACTOR = "medicao-KAM-432"
# So um meio: o Confirmar cria logo o pedido, sem outra pergunta pelo meio.
DEFINICOES = {"encomendas.aprovar": True, "encomendas.aprovacao_prazo_min": 15, "pagamento.numerario_loja": False}
# A tarefa corre de cinco em cinco minutos, e um Pod dela pode levar um minuto a arrancar.
ESPERA_DA_TAREFA_S = 420


def reservas_vivas(encomenda):
    return int(um("/*q:reservas*/ SELECT count(*) FROM platform.stock_reservations WHERE order_id = '%s' "
                  "AND estado <> 'libertada';" % encomenda))


def resposta_da_loja(encomenda):
    """`[estado da encomenda, resposta da loja]`."""
    return sql("/*q:resposta*/ SELECT estado, confirmacao_dono FROM platform.orders_mirror WHERE id = '%s';" % encomenda)[0]


def pedir(rotulo, dono, cliente):
    """A compra ate ao pedido ficar a espera da loja, e o aviso ao dono. Devolve o id e o numero."""
    desde = agora()
    r = ate_ao_resumo(cliente)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    feitas = sql("/*q:encomenda*/ SELECT id, numero_publico FROM platform.orders_mirror WHERE contact_id = '%s';"
                 % cliente.contacto)
    exigir(rotulo + ": o pedido", len(feitas) == 1 and feitas[0][1] in r["texto"] and
           "Falta a loja aceit" in r["texto"] and "Resposta da loja at" in r["texto"],
           "o pedido nao nasceu, ou o cliente nao soube que falta a loja", reply_id=r["id"], encomendas=len(feitas))
    encomenda, numero = feitas[0]
    exigir(rotulo + ": nada se cobra", do_cliente(cliente)[0][2] == [] and reservas_vivas(encomenda) == 0 and
           resposta_da_loja(encomenda) == ["criada", "pendente"], "ja ha cobranca ou reserva, ou nao espera pela loja",
           cobrancas=do_cliente(cliente)[0][2], resposta=resposta_da_loja(encomenda))
    avisos = saida_com(dono, "Novo pedido por aceitar: " + numero, desde)
    exigir(rotulo + ": o dono sabe", len(avisos) == 1 and "Kz" not in avisos[0],
           "o dono nao recebeu um so pedido, ou o aviso diz o valor", avisos=len(avisos))
    return encomenda, numero


def aceite_no_whatsapp(dono, cliente):
    encomenda, numero = pedir("a aceitar", dono, cliente)
    r = escrever(cliente, PERGUNTA)
    exigir("a consulta enquanto espera", "loja ainda" in r["texto"] and not ids_de(r, "pagar:"),
           "nao disse que falta a loja, ou ofereceu pagar", reply_id=r["id"])
    desde = agora()
    r = tocar_no_id(dono, "aprov:sim:" + encomenda)
    exigir("o dono aceita", numero + " aceite" in r["texto"] and resposta_da_loja(encomenda)[1] == "confirmada",
           "a resposta nao entrou", reply_id=r["id"], resposta=resposta_da_loja(encomenda))
    nasceu = esperar(lambda: [e for _m, e in do_cliente(cliente)[0][2]] == ["emitida"], 90)
    exigir("a cobranca nasce", bool(nasceu) and reservas_vivas(encomenda) == 1, "nao ha uma cobranca e uma reserva",
           cobrancas=do_cliente(cliente)[0][2], reservas=reservas_vivas(encomenda))
    avisado("o cliente recebe como pagar", cliente, desde, "A loja aceitou o seu pedido.", numero, "Kz")
    r = tocar_no_id(dono, "aprov:sim:" + encomenda)
    exigir("o segundo toque", "tinha sido aceite" in r["texto"] and len(do_cliente(cliente)[0][2]) == 1,
           "nasceu outra cobranca, ou nao disse que ja estava aceite", reply_id=r["id"], cobrancas=do_cliente(cliente)[0][2])


def recusado_no_painel(dono, cliente):
    encomenda, _numero = pedir("a recusar", dono, cliente)
    desde = agora()
    r = no_com("/internal/decide-order", order_id=encomenda, aceite=False, motivo="loja_fechada")
    exigir("a loja recusa", r["desfecho"] == "recusada" and resposta_da_loja(encomenda) == ["cancelada", "recusada"],
           "a recusa nao entrou", desfecho=r["desfecho"], resposta=resposta_da_loja(encomenda))
    avisado("o cliente ouve a razao", cliente, desde, "A loja est\u00e1 fechada", "N\u00e3o tem nada a pagar")
    r = tocar_no_id(dono, "aprov:sim:" + encomenda)
    exigir("o botao do WhatsApp depois do painel", "tinha sido recusado" in r["texto"] and do_cliente(cliente)[0][2] == [],
           "aceitou um pedido recusado, ou nao disse como ficou", reply_id=r["id"], cobrancas=do_cliente(cliente)[0][2])


def sem_resposta(dono, cliente):
    encomenda, _numero = pedir("sem resposta", dono, cliente)
    desde = agora()
    sql("/*q:passa-o-prazo*/ UPDATE platform.orders_mirror SET confirmacao_dono_ate = now() - interval '1 minute' "
        "WHERE tenant_id = '%s' AND id = '%s' AND confirmacao_dono = 'pendente';" % (TENANT, encomenda))
    acabou = esperar(lambda: resposta_da_loja(encomenda) == ["cancelada", "expirada"], ESPERA_DA_TAREFA_S)
    exigir("o prazo acaba", bool(acabou), "a tarefa nao cancelou o pedido", resposta=resposta_da_loja(encomenda))
    vistos = saida_com(cliente, "n\u00e3o confirmou o seu pedido", desde)
    exigir("o cliente ouve que acabou", len(vistos) == 1 and do_cliente(cliente)[0][2] == [],
           "o cliente nao recebeu um so aviso, ou ha uma cobranca", avisos=len(vistos))


def medir_a_aprovacao():
    flags = {s: flag_do_pod(s, "COM_APROVACAO_DO_DONO") for s in ("com", "onboarding-web")}
    pontos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a flag e o ponto", set(flags.values()) == {"1"} and len(pontos) == 1,
           "falta uma flag, ou a loja nao tem um so ponto activo", flags=flags, pontos=len(pontos))
    antes = definicoes()
    compras = [(c, Cliente()) for c in (aceite_no_whatsapp, recusado_no_painel, sem_resposta)]
    with dono_desviado() as desvio:
        try:
            escrever(desvio.ficticio, "ola")
            for chave, valor in DEFINICOES.items():
                no_com("/internal/update-store-setting", chave=chave, valor=valor, versao=definicoes()[chave]["versao"])
            for medir, cliente in compras:
                cliente.consentir("ola")
                medir(desvio.ficticio, cliente)
        finally:
            with a_repor():
                # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
                repor_as_definicoes(antes)
                # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza dos outros.
                for c in [c for _m, c in compras if c.contacto and encomendas(c)]:
                    clientes.remove(c)
                    emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("aprovacao-do-dono: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_aprovacao()\n")
    # O ACTOR e as DEFINICOES daqui ficam por cima dos da `preparacao`.
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + preparacao.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
