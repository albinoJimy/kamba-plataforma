"""A consulta das encomendas em `staging` (KAM-409): «a minha encomenda?», retomar o pagamento e o «paguei».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `carrinho`.

1. a flag da consulta esta ligada em cada Pod do AGR;
2. um cliente sem encomendas ouve que nao tem nenhuma, com o botao do colega;
3. outro encomenda o carregador e pergunta: ve a dele, com o «Ver como pagar», e o toque repete as instrucoes sem
   nascer outra cobranca;
4. encomenda outra vez e pergunta: sai a lista com as duas, e o toque mostra a escolhida;
5. diz «ja paguei»: escolhe na lista, e so essa fica declarada;
6. o primeiro cliente toca nos tres ids com o numero do outro: nao o ve, nao o paga e nao o declara.

**«O segundo» escrito nao se mede aqui**, pela razao da medicao do KAM-458: a Meta recusa os envios ao destino sintetico.

**O que muda em `staging`.** Ficam **duas encomendas sinteticas** do `stg-carregador`, com uma unidade presa cada, uma
delas com o pagamento declarado, e o contacto delas: a base nao deixa apaga-las, e a cobranca manual nao expira ate ao
KAM-403. O dono da loja de ensaio pode receber o aviso da declaracao. O outro contacto limpa-se. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. consulta --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
PERGUNTA = "a minha encomenda?"


def ids_de(dada, prefixo):
    return [i for i in dada["opcoes"].values() if i.startswith(prefixo)]


def tocar_no_id(cliente, ident, tipo="button_reply"):
    """Um toque por id, tambem num que a resposta nao trouxe: e assim que se mede o de outra pessoa."""
    return dizer(cliente, ident.split(":")[0], {"type": "interactive", "interactive": {
        "type": tipo, tipo: {"id": ident, "title": "x"}}})


def flags_dos_pods(flag="KAMBA_CONSULTA_DA_ENCOMENDA"):
    vistas = []
    for pod in pods_de("agr"):
        feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "agr", "--",
                        *(ESPEC["lancador"] + ["/bin/sh", "-c", 'printf %s "$' + flag + '"']),
                        entrada="", tempo=60)
        vistas.append(feito.stdout.strip() if feito.returncode == 0 else None)
    return vistas


def cobrancas(cliente):
    """`{numero publico: (cobrancas, declaracoes)}` das encomendas do cliente que esperam pagamento."""
    return {n: (int(c), int(d)) for n, c, d in sql(
        "/*q:cobrancas*/ SELECT o.numero_publico, count(DISTINCT c.id), count(DISTINCT m.id) "
        "FROM platform.orders_mirror o "
        "JOIN platform.payment_charges c ON c.tenant_id = o.tenant_id AND c.order_id = o.id "
        "LEFT JOIN platform.manual_confirmations m ON m.tenant_id = c.tenant_id AND m.charge_id = c.id "
        "AND m.fase = 'declaracao_cliente' "
        "WHERE o.contact_id = '%s' GROUP BY o.numero_publico;" % cliente.contacto)}


def pedir_o_carregador(cliente):
    """Uma unidade do carregador. KAM-388: com a flag, a quantidade pode vir so depois do "Comprar"."""
    r = escrever(cliente, "quero comprar carregador")
    if ids_de(r, "art:comprar:"):
        r = tocar_no_id(cliente, ids_de(r, "art:comprar:")[0])
    if ids_de(r, "qty:"):
        r = tocar_no_id(cliente, ids_de(r, "qty:")[0], "list_reply")
    return r


def encomendar(cliente, quantas):
    """Uma unidade do carregador, ate a cobranca nascer e as instrucoes sairem. Devolve os numeros de todas."""
    r = pedir_o_carregador(cliente)
    exigir("o resumo da encomenda %d" % quantas, len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar",
           reply_id=r["id"])
    tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    esperar(lambda: len(cobrancas(cliente)) == quantas, 60)
    vistas = cobrancas(cliente)
    exigir("a encomenda %d" % quantas, len(vistas) == quantas and encomendas(cliente) == quantas,
           "a encomenda nao nasceu com a cobranca dela", encomendas=encomendas(cliente), cobrancas=len(vistas))
    time.sleep(5)  # as instrucoes de pagamento saem por evento, e podiam passar pela resposta seguinte
    return set(vistas)


def com_encomendas(cliente, outro):
    um_so = encomendar(cliente, 1)
    numero = list(um_so)[0]
    r = escrever(cliente, PERGUNTA)
    exigir("uma encomenda", "Pedido " + numero in r["texto"] and "Total: " in r["texto"] and
           ids_de(r, "pagar:") == ["pagar:" + numero], "nao mostrou a encomenda com o Ver como pagar", reply_id=r["id"])
    antes = cobrancas(cliente)
    r = tocar_no_id(cliente, "pagar:" + numero)
    exigir("retomar o pagamento", numero in r["texto"] and "Kz" in r["texto"] and
           # Com o KAM-402 trazem o "Ja paguei", e nenhum outro botao.
           len(ids_de(r, "paguei:")) == len(r["opcoes"]) and
           cobrancas(cliente) == antes, "nao repetiu as instrucoes, ou nasceu outra cobranca", reply_id=r["id"])

    numeros = encomendar(cliente, 2)
    r = escrever(cliente, PERGUNTA)
    exigir("a lista das encomendas", set(ids_de(r, "enc:")) == {"enc:" + n for n in numeros},
           "a lista nao traz as duas", reply_id=r["id"], linhas=len(ids_de(r, "enc:")))
    segunda = ids_de(r, "enc:")[1].split(":")[1]
    r = tocar_no_id(cliente, "enc:" + segunda, "list_reply")
    exigir("a escolhida na lista", "Pedido " + segunda in r["texto"], "nao mostrou a que se tocou", reply_id=r["id"])

    r = escrever(cliente, "ja paguei")
    exigir("qual pagou", set(ids_de(r, "pago:")) == {"pago:" + n for n in numeros} and
           not any(d for _, d in cobrancas(cliente).values()), "nao perguntou qual, ou declarou sem perguntar",
           reply_id=r["id"], linhas=len(ids_de(r, "pago:")))

    # Antes de declarar, para uma declaracao do outro cliente se ver.
    for prefixo in ("enc:", "pagar:", "pago:"):
        r = tocar_no_id(outro, prefixo + segunda, "button_reply" if prefixo == "pagar:" else "list_reply")
        exigir("o de outra pessoa (%s)" % prefixo[:-1], "nenhum pedido seu com esse" in r["texto"] and
               segunda not in r["texto"] and not any(d for _, d in cobrancas(cliente).values()),
               "o numero de outro cliente serviu", reply_id=r["id"])

    tocar_no_id(cliente, "pago:" + segunda, "list_reply")
    declaradas = {n for n, (_, d) in cobrancas(cliente).items() if d}
    exigir("o pagamento declarado", declaradas == {segunda}, "nao ficou declarada so a escolhida",
           declaradas=len(declaradas))


def medir_a_consulta():
    flags = flags_dos_pods()
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "a consulta nao esta ligada em todos",
           flags=flags)
    outro = Cliente()
    outro.consentir("ola")
    r = escrever(outro, PERGUNTA)
    exigir("sem encomendas", "nenhum pedido por concluir" in r["texto"] and "falar_com_humano" in r["opcoes"].values(),
           "nao disse que nao ha nenhuma", reply_id=r["id"])
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        com_encomendas(cliente, outro)
    finally:
        with a_repor():
            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("consulta: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_consulta()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
