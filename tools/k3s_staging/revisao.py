"""A revisao da encomenda em `staging` (KAM-398): as condicoes, o «Alterar», o prazo da loja e o «Refazer pedido».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `pagamento`.

1. a flag esta no COM e em cada Pod do AGR, e a do numerario no PAY, que e quem expira uma transferencia (KAM-401);
2. a loja da 45 minutos para pagar por transferencia: o resumo di-lo, com o que acontece a quem desiste e os tres botoes;
3. «Alterar» abre a lista; o nome, o ponto e o carrinho voltam ao resumo com o mesmo artigo e o mesmo total, sem
   encomenda; do nome, na base das respostas so ha a marca;
4. o «Confirmar» cria uma encomenda, uma reserva e uma cobranca com os 45 minutos; mudar depois a definicao nao lhes toca;
5. o prazo da cobranca empurra-se para tras, so nessa: a encomenda expira, e o aviso traz «Refazer pedido»;
6. o toque, e a frase escrita, trazem o mesmo carrinho com o preco e o prazo de agora, sem criar outra encomenda;
7. outro cliente toca no botao deste: nao ve o pedido.

**Limites.** O nome so entra no texto a saida para a Meta, e mede-se em `packages/core-ts/tests_bd/resposta.bd.test.ts`. O aviso de pedido expirado so se ve ser escrito, porque a Meta recusa o numero ficticio. Das 20:00 as 08:00 de Luanda ele espera (KAM-477): ve-se guardado, e o «Refazer pedido» toca-se pelo id. O que se responde por
escrito com a lista do «Alterar» aberta nao se mede aqui: um texto so se liga a uma pergunta entregue.

**O que muda em `staging`.** As definicoes do prazo e do numerario voltam ao que eram, numa versao nova. Fica **uma
encomenda sintetica** expirada do `stg-carregador`, com o contacto dela: a base nao deixa apaga-la. Nao corras isto durante
uma instalacao.

`python -m k3s_staging --root .. revisao --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, pagamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
import re

ACTOR = "medicao-KAM-398"
PRAZO_DA_LOJA = "reserva.prazo_transferencia_min"
MINUTOS, OUTROS = 45, 60


def o_prazo():
    return {i["chave"]: i for i in no_com("/internal/store-settings")["itens"]}[PRAZO_DA_LOJA]


def gravar_o_prazo(valor):
    """`None` volta a omissao da plataforma."""
    no_com("/internal/update-store-setting", chave=PRAZO_DA_LOJA, valor=valor, versao=o_prazo()["versao"])


def repor_o_prazo(antes):
    gravar_o_prazo(antes["valor"] if antes["daLoja"] else None)
    ficou = o_prazo()
    igual = [ficou[k] for k in ("valor", "daLoja")] == [antes[k] for k in ("valor", "daLoja")]
    emitir("reposicao do prazo", igual, valor=ficou["valor"], da_loja=ficou["daLoja"])
    if not igual:
        raise Falhou("a definicao do prazo nao voltou ao de antes")


def exigir_o_resumo(rotulo, r, prazo, total=None):
    """O resumo final, inteiro. `total` e a linha que ja se viu, e devolve-se a desta vez."""
    achado = re.search(r"Total: [\d ]+(?:,\d+)? Kz", r["texto"])
    exigir(rotulo, "Carregador" in r["texto"] and achado is not None and total in (None, achado.group(0)) and
           "Prazo para pagar: " + prazo in r["texto"] and "Se desistir" in r["texto"] and
           list(r["opcoes"]) == ["Confirmar", "Alterar", "Cancelar"],
           "o resumo nao traz o artigo, o total, as condicoes e os tres botoes", reply_id=r["id"],
           opcoes=list(r["opcoes"]), prazo="Prazo para pagar: " + prazo in r["texto"], total=bool(achado))
    return achado.group(0)


def na_base(cliente):
    """`[numero, estado, prazo gravado, minutos da reserva, minutos da cobranca, estado dela, id dela]`."""
    linhas = sql("/*q:prazos*/ SELECT o.numero_publico, o.estado, coalesce(o.prazo_reserva_min::text, ''), "
                 "coalesce((SELECT round(extract(epoch FROM r.expira_at - r.criado_at) / 60) FROM platform.stock_reservations r "
                 "WHERE r.tenant_id = o.tenant_id AND r.order_id = o.id LIMIT 1)::text, ''), "
                 "round(extract(epoch FROM c.valid_until - o.criado_at) / 60), c.estado, c.id FROM platform.orders_mirror o "
                 "JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
                 "WHERE o.contact_id = '%s';" % cliente.contacto)
    return linhas[0] if len(linhas) == 1 else None


def mudado_em(cliente):
    return sql("/*q:nome*/ SELECT mudado_at FROM platform.contact_details WHERE contact_id = '%s' AND campo = 'nome';"
               % cliente.contacto)


def mudar_o_nome(cliente, lista, total):
    antes = mudado_em(cliente)
    r = tocar(cliente, lista, "Nome", "list_reply")
    exigir("a pergunta do nome", list(r["opcoes"]) == ["Ver o carrinho"], "nao perguntou o nome", reply_id=r["id"],
           opcoes=list(r["opcoes"]))
    r = escrever(cliente, "Domingos Mudado")
    exigir_o_resumo("mudar o nome volta ao resumo", r, "45 minutos", total)
    vistas = sql("/*q:sem-nome*/ SELECT count(*) FROM platform.agent_replies WHERE contact_id = '%s' "
                 "AND texto LIKE '%%Mudado%%';" % cliente.contacto)
    exigir("o nome guardou-se e nao ficou nas respostas", bool(antes) and mudado_em(cliente) != antes and
           "Nome: [nome do cliente]" in r["texto"] and int(vistas[0][0]) == 0 and encomendas(cliente) == 0,
           "o nome nao mudou, ou ficou escrito numa resposta", reply_id=r["id"], respostas_com_o_nome=vistas[0][0])
    return tocar(cliente, r, "Alterar")


def alterar(cliente, resumo, total):
    com_nome = flag_do_pod("com", "KAMBA_IDENTIFICACAO_DO_CLIENTE") == "ligada"
    r = tocar(cliente, resumo, "Alterar")
    exigir("a lista do Alterar", list(r["opcoes"]) == ["Nome"] * com_nome + ["Ponto de levantamento", "Carrinho", "Falar com um colega"],
           "a lista nao traz o que se altera", reply_id=r["id"], opcoes=list(r["opcoes"]))
    lista = mudar_o_nome(cliente, r, total) if com_nome else r
    r = tocar(cliente, lista, "Ponto de levantamento", "list_reply")
    pontos = ids_de(r, "ponto:")
    if pontos:
        r = tocar_no_id(cliente, pontos[0], "list_reply")
    exigir_o_resumo("mudar o ponto volta ao resumo", r, "45 minutos", total)
    r = tocar(cliente, tocar(cliente, r, "Alterar"), "Carrinho", "list_reply")
    exigir("o carrinho abre o que ja abria", "Tirar um artigo" in r["opcoes"] and encomendas(cliente) == 0,
           "nao abriu a lista do carrinho", reply_id=r["id"], opcoes=list(r["opcoes"]))
    r = escrever(cliente, "ver carrinho")
    exigir_o_resumo("nada se perdeu", r, "45 minutos", total)
    return r


def botao_do_aviso(cliente, numero):
    """O botao do aviso de pedido expirado, que sai por evento."""
    return esperar(lambda: sql(
        "/*q:aviso*/ SELECT reply_id FROM platform.agent_replies WHERE contact_id = '%s' "
        "AND botoes @> '[{\"id\": \"refazer:%s\", \"titulo\": \"Refazer pedido\"}]'::jsonb;" % (cliente.contacto, numero)),
        ESPERA_DO_EVENTO_S)


def o_aviso_da_noite(cobranca):
    """`[estado, motivo, hora de sair]` do aviso guardado das 20:00 as 08:00 (KAM-477). Cala-o, para nao sair as oito."""
    da_encomenda = ("tipo = 'order.expired' AND destinatario = 'cliente' AND order_id = "
                    "(SELECT order_id FROM platform.payment_charges WHERE tenant_id = '%s' AND id = '%s')" % (TENANT, cobranca))
    linhas = esperar(lambda: sql(
        "/*q:guardado*/ SELECT estado, motivo, coalesce(to_char(sai_apos AT TIME ZONE 'Africa/Luanda', 'HH24:MI'), '') "
        "FROM platform.held_notices WHERE %s;" % da_encomenda), ESPERA_DO_EVENTO_S)
    sql("/*q:calar*/ UPDATE platform.held_notices SET estado = 'calado', motivo = 'ja_nao_e_verdade' "
        "WHERE estado = 'guardado' AND %s;" % da_encomenda)
    return linhas and linhas[0]


def comprar_expirar_e_refazer(cliente, outro):
    r = ate_ao_resumo(cliente)
    total = exigir_o_resumo("as condicoes no resumo", r, "45 minutos")
    r = alterar(cliente, r, total)
    tocar(cliente, r, "Confirmar")
    esperar(lambda: na_base(cliente) is not None, 60)
    vista = na_base(cliente)
    # A cobranca nasce uns segundos depois da encomenda, e conta da criacao dela. A reserva leva mais 15 de folga.
    exigir("o prazo da loja na encomenda", vista is not None and vista[2] == "45" and vista[3] == "60" and
           abs(int(vista[4]) - 45) <= 1 and encomendas(cliente) == 1,
           "a encomenda, a reserva ou a cobranca nao levam os 45 minutos", encomenda=vista)
    gravar_o_prazo(OUTROS)
    exigir("mudar a definicao nao mexe na que ja existe", na_base(cliente)[:5] == vista[:5], "o prazo da encomenda mudou",
           encomenda=na_base(cliente))

    de_noite = um("/*q:hora*/ SELECT extract(hour FROM now() AT TIME ZONE 'Africa/Luanda') NOT BETWEEN 8 AND 19;") == "t"
    # O tempo empurra-se na base, so nesta cobranca: a folga da expiracao sao 15 minutos.
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges SET valid_until = now() - interval '20 minutes' "
        "WHERE tenant_id = '%s' AND id = '%s' AND estado = 'emitida';" % (TENANT, vista[6]))
    esperar(lambda: na_base(cliente)[1] == "expirada", ESPERA_DO_EVENTO_S)
    numero = vista[0]
    exigir("expira", na_base(cliente)[1] == "expirada", "a encomenda ficou de pe", encomenda=na_base(cliente))
    if de_noite:
        aviso = o_aviso_da_noite(vista[6])
        exigir("de noite o aviso espera", aviso == ["guardado", "horas_de_silencio", "08:00"],
               "o aviso saiu de noite, ou nao ficou para as oito", aviso=aviso)
    else:
        exigir("o aviso traz o Refazer pedido", bool(botao_do_aviso(cliente, numero)), "o aviso saiu sem o botao, ou nao saiu")

    r = tocar_no_id(outro, "refazer:" + numero)
    exigir("o de outra pessoa", numero not in r["texto"] and "Confirmar" not in r["opcoes"],
           "o botao de um cliente serviu a outro", reply_id=r["id"])
    for rotulo, pedir in (("refazer com um toque", lambda: tocar_no_id(cliente, "refazer:" + numero)),
                          ("refazer por escrito", lambda: escrever(cliente, "refazer pedido"))):
        r = pedir()
        if ids_de(r, "ponto:"):
            r = tocar_no_id(cliente, ids_de(r, "ponto:")[0], "list_reply")
        exigir_o_resumo(rotulo, r, "1 hora", total)
        exigir(rotulo + " nao encomenda", encomendas(cliente) == 1, "nasceu outra encomenda", encomendas=encomendas(cliente))
        tocar(cliente, r, "Cancelar")


def medir_a_revisao():
    no_com_, no_pay, no_agr = (flag_do_pod("com", "KAMBA_REVISAO_DA_ENCOMENDA"), flag_do_pod("pay", "KAMBA_NUMERARIO"),
                               flags_dos_pods("KAMBA_REVISAO_DA_ENCOMENDA"))
    exigir("as flags", no_com_ == "ligada" and no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"},
           "falta uma flag", com=no_com_, pay=no_pay, agr=no_agr)
    prazo, numerario = o_prazo(), definicoes_de_pagamento()[NUMERARIO]
    cliente, outro = Cliente(), Cliente()
    cliente.consentir("ola")
    outro.consentir("ola")
    try:
        # So com a transferencia, o resumo diz um prazo e o Confirmar encomenda sem perguntar o meio.
        gravar_numerario(False)
        gravar_o_prazo(MINUTOS)
        comprar_expirar_e_refazer(cliente, outro)
    finally:
        with a_repor():
            # Primeiro repoe a loja, e uma definicao que nao volte nao impede a outra. O resto le a base, e pode levantar.
            try:
                repor_o_prazo(prazo)
            finally:
                with a_repor():
                    repor_o_numerario(numerario)
            # Um contacto com encomenda nao se apaga (chaves estrangeiras).
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("revisao: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_revisao()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
