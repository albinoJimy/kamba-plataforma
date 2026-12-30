"""O «ja paguei» com um pedido fechado por prazo ao lado de um por pagar, em `staging` (KAM-584): pergunta-se qual.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. o mesmo cliente encomenda duas vezes em numerario, a segunda antes de a primeira fechar;
2. o prazo da primeira empurra-se para tras, na base: o PAY expira-a e o COM fecha a encomenda. A segunda fica por pagar;
3. «ja paguei» traz a lista com as duas, e nada se declara: nem na cobranca, nem ao dono;
4. escolhida a que fechou, le-se que o prazo passou, e nada se declara; escolhida a outra, declara-se so essa, com o numero.

**As datas.** So se pergunta se a segunda nasceu com a primeira ainda aberta. Com o prazo empurrado para antes de agora, a
segunda parecia nascer depois: por isso o nascimento das duas cobrancas recua uma hora, e so nelas.

**O que muda em `staging`.** A definicao do numerario volta ao que era, e os avisos ao dono vao para um contacto ficticio.
Ficam **duas encomendas sinteticas** do `stg-carregador`, uma expirada e uma por pagar, que a loja recusa no fim e que
expira no prazo dela: a base nao deixa apaga-las. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. paguei-qual --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-584"


def declaracoes(vistas):
    """`[declaracoes do cliente, perguntas ao dono, estado da cobranca]` de cada encomenda, pela ordem dada."""
    lidas = {o: resto for o, *resto in sql(
        "/*q:declaracoes*/ SELECT c.order_id, (SELECT count(*) FROM platform.manual_confirmations m WHERE m.tenant_id = c.tenant_id "
        "AND m.charge_id = c.id AND m.fase = 'declaracao_cliente'), (SELECT count(*) FROM platform.owner_actions a "
        "WHERE a.tenant_id = c.tenant_id AND a.ref = c.id::text AND a.tipo = 'confirmar_pagamento'), c.estado "
        "FROM platform.payment_charges c WHERE c.tenant_id = '%s' AND c.id IN (%s);"
        % (TENANT, ", ".join("'%s'" % v[3] for v in vistas)))}
    return [lidas.get(v[0]) for v in vistas]


def a_primeira_fecha(cliente):
    fechada, _ = encomendar_em_numerario(cliente, 1)
    aberta, _ = encomendar_em_numerario(cliente, 2)
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges SET criado_at = criado_at - interval '1 hour', "
        "valid_until = CASE WHEN id = '%s' THEN now() - interval '20 minutes' ELSE valid_until END "
        "WHERE tenant_id = '%s' AND id IN ('%s', '%s') AND estado = 'emitida';"
        % (fechada[3], TENANT, fechada[3], aberta[3]))
    certo = esperar(lambda: um("/*q:fechou*/ SELECT o.estado || ':' || c.estado FROM platform.orders_mirror o "
                               "JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
                               "WHERE o.tenant_id = '%s' AND o.id = '%s';" % (TENANT, fechada[0])) == "expirada:expirada",
                    ESPERA_DO_EVENTO_S)
    # O estado da encomenda fica de fora: a aberta le-se ainda em `criada`, e o evento dela muda-a a seguir.
    ultima = a_ultima(cliente)
    igual = [ultima[i] == aberta[i] for i in (0, 1, 3, 4, 5)]
    exigir("so a primeira fecha", bool(certo) and all(igual) and ultima[2] in ("criada", "aguarda_pagamento"), "a primeira nao fechou, ou a segunda mudou",
           fechada=fechada[1], aberta=ultima)
    return fechada, aberta


def perguntar_qual(cliente, rotulo, fechada, aberta):
    """O "ja paguei", e a linha de cada pedido na lista, pela ordem dada."""
    r = escrever(cliente, "ja paguei")
    ids = ids_de(r, "pago:")
    linhas = [[i for i in ids if i.split(":", 1)[1] in (v[0], v[1])] for v in (fechada, aberta)]
    exigir(rotulo, len(ids) == 2 and all(len(l) == 1 for l in linhas) and "Qual deles pagou" in r["texto"],
           "nao perguntou qual, ou a lista nao traz os dois", reply_id=r["id"], linhas=len(ids))
    nada = [["0", "0", "expirada"], ["0", "0", "emitida"]]
    exigir(rotulo + ": nada se declara", declaracoes([fechada, aberta]) == nada, "declarou um pagamento sem saber de qual",
           declaracoes=declaracoes([fechada, aberta]))
    return [l[0] for l in linhas]


def medir_o_paguei_qual():
    flags = {"pay": flag_do_pod("pay", "KAMBA_NUMERARIO")}
    for nome in ("KAMBA_NUMERARIO", "KAMBA_CONSULTA_DA_ENCOMENDA"):
        flags[nome] = ",".join(sorted(set(str(f) for f in flags_dos_pods(nome)))) or None
    exigir("as flags", set(flags.values()) == {"ligada"}, "falta uma flag", **flags)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        gravar_numerario(True)
        fechada, aberta = a_primeira_fecha(cliente)

        da_fechada, _ = perguntar_qual(cliente, "ja paguei", fechada, aberta)
        r = tocar_no_id(cliente, da_fechada, "list_reply")
        exigir("a que fechou", fechada[1] in r["texto"] and "prazo" in r["texto"] and "falar_com_humano" in r["opcoes"].values(),
               "nao disse que o prazo passou, ou nao tem saida", reply_id=r["id"])
        exigir("a que fechou: nada se declara", declaracoes([fechada, aberta]) == [["0", "0", "expirada"], ["0", "0", "emitida"]],
               "declarou um pagamento", declaracoes=declaracoes([fechada, aberta]))

        _, da_aberta = perguntar_qual(cliente, "ja paguei outra vez", fechada, aberta)
        r = tocar_no_id(cliente, da_aberta, "list_reply")
        exigir("a que esta por pagar", aberta[1] in r["texto"] and fechada[1] not in r["texto"], "nao disse o numero do pedido",
               reply_id=r["id"])
        exigir("so essa se declara", declaracoes([fechada, aberta]) == [["0", "0", "expirada"], ["1", "1", "pendente_confirmacao"]],
               "nao declarou, ou declarou a outra", declaracoes=declaracoes([fechada, aberta]))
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
        raise aplicar.Recusado("paguei-qual: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_paguei_qual()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
