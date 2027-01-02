"""O menu de entrada e a retoma em `staging` (KAM-383): o que um «ola» responde, com nada a meio e com cada coisa a meio.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `carrinho` e da `consulta`.

1. a flag do menu e a dos pagamentos incompletos estao ligadas em cada Pod do AGR;
2. sem nada a meio, um «ola» da a lista das cinco opcoes, e um produto escrito vai direito a pesquisa;
3. cada opcao responde ao que diz, por toque e por escrito. A do colega nao se toca: abre uma passagem, e mede-a o G2;
4. com um carrinho aberto, o «ola» oferece «Ver o carrinho»; «Ver o menu» mostra as cinco e o carrinho, e nao o apaga;
5. com um pedido por pagar, oferece «Ver como pagar», que repete as instrucoes sem abrir outra cobranca;
6. com o pedido e um carrinho, o pedido vem primeiro e o carrinho a seguir;
7. depois do «ja paguei» e de outra pesquisa, o «ola» ja nao pede que pague.

Fica **uma encomenda sintetica** do `stg-carregador`, com uma unidade presa e o pagamento declarado, e o contacto dela. O
dono da loja de ensaio pode receber o aviso. **Precisa de um ponto de levantamento activo**: o `levantamento` deixa-o ligado.

`python -m k3s_staging --root .. menu --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
DO_MENU = {"menu:comprar", "menu:procurar", "menu:pedido", "menu:loja", "menu:humano"}
# KAM-670: a linha dos produtos so vem com a ajuda na pesquisa e com categorias por vender.
VENDE = {"menu:vende"}


def do_menu(dada):
    return set(dada["opcoes"].values()) - VENDE == DO_MENU


def abertura(cliente, rotulo, esperados):
    """Um "ola", e os botoes da retoma pela ordem em que saem."""
    r = escrever(cliente, "ola")
    vistos = list(r["opcoes"].values())
    exigir(rotulo, len(vistos) == len(esperados) and all(v.startswith(e) for v, e in zip(vistos, esperados)),
           "esperava-se " + ", ".join(esperados), reply_id=r["id"], opcoes=[v.split(":")[0] for v in vistos])
    return r


def a_vista(r):
    """Um numero ficticio recusa a entrega, e o Assistente so le uma escolha escrita se a lista chegou ao cliente."""
    sql("/*q:a-vista*/ UPDATE platform.agent_replies SET entregue_at = clock_timestamp() "
        "WHERE tenant_id = '%s' AND reply_id = '%s' AND entregue_at IS NULL;" % (TENANT, r["id"]))


def sem_nada_a_meio(cliente):
    r = escrever(cliente, "ola")
    exigir("o menu das cinco opcoes", do_menu(r), "nao deu as cinco", reply_id=r["id"], opcoes=sorted(r["opcoes"].values()))
    r = escrever(cliente, "tem carregador?")
    exigir("o produto nao passa pelo menu", "Carregador" in r["texto"] and not DO_MENU & set(r["opcoes"].values()),
           "respondeu o menu, ou nao encontrou o artigo", reply_id=r["id"])
    for ident, diz in (("menu:comprar", "O que quer comprar?"), ("menu:procurar", "Que produto procura?"),
                       ("menu:pedido", "nenhum pedido por concluir")):
        r = tocar_no_id(cliente, ident, "list_reply")
        exigir("a opcao " + ident, diz in r["texto"], "nao respondeu ao que a opcao diz", reply_id=r["id"])
    r = tocar_no_id(cliente, "menu:loja", "list_reply")
    exigir("a opcao menu:loja", bool(r["texto"]) and not do_menu(r), "devolveu o menu", reply_id=r["id"])
    a_vista(escrever(cliente, "ola"))
    r = escrever(cliente, "comprar produtos")
    exigir("a opcao por escrito", "O que quer comprar?" in r["texto"], "escrita, nao vale o mesmo", reply_id=r["id"])


def com_o_que_ficou_a_meio(cliente):
    r = pedir_o_carregador(cliente)
    exigir("o resumo", len(ids_de(r, "confirm:")) == 1, "nao chegou ao Confirmar", reply_id=r["id"])
    r = abertura(cliente, "a retoma do carrinho", ["cart:abrir:", "menu:ver", "falar_com_humano"])
    ver = ids_de(r, "cart:abrir:")[0]
    r = tocar_no_id(cliente, "menu:ver")
    # KAM-599: com um carrinho aberto, o menu traz tambem por onde voltar a ele.
    exigir("ver o menu", set(r["opcoes"].values()) - VENDE == {*DO_MENU, ver}, "nao deu as cinco e o carrinho", reply_id=r["id"])
    r = tocar_no_id(cliente, ver)
    exigir("ver o carrinho", len(ids_de(r, "confirm:")) == 1 and "Carregador" in r["texto"],
           "o menu apagou o carrinho, ou o botao nao o abriu", reply_id=r["id"])
    tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    esperar(lambda: len(cobrancas(cliente)) == 1, 60)
    exigir("a encomenda", len(cobrancas(cliente)) == 1 == encomendas(cliente), "nao nasceu com a cobranca dela")
    numero = list(cobrancas(cliente))[0]
    r = abertura(cliente, "a retoma do pedido", ["pagar:" + numero, "menu:ver", "falar_com_humano"])
    exigir("a referencia do pedido", numero in r["texto"] and "Kz" in r["texto"], "nao diz qual, ou quanto", reply_id=r["id"])
    antes = cobrancas(cliente)
    r = tocar_no_id(cliente, "pagar:" + numero)
    exigir("ver como pagar", numero in r["texto"] and "Kz" in r["texto"] and cobrancas(cliente) == antes,
           "nao repetiu as instrucoes, ou nasceu outra cobranca", reply_id=r["id"])
    pedir_o_carregador(cliente)
    abertura(cliente, "o pedido antes do carrinho", ["pagar:" + numero, "cart:abrir:", "menu:ver"])
    escrever(cliente, "cancelar")  # o carrinho: o pedido so se cancela com a referencia dele
    tocar_no_id(cliente, "pago:" + numero, "list_reply")
    exigir("o pagamento declarado", cobrancas(cliente).get(numero) == (1, 1), "nao ficou declarado")
    # A pesquisa a meio muda o estado da venda (KAM-416), e o pagamento continua declarado.
    escrever(cliente, "tem carregador?")
    r = escrever(cliente, "ola")
    exigir("quem disse que pagou nao le que pague", do_menu(r) and "por pagar" not in r["texto"],
           "pediu o pagamento outra vez", reply_id=r["id"])


def medir_o_menu():
    for flag in ("KAMBA_MENU_DE_ENTRADA", "KAMBA_PAGAMENTOS_INCOMPLETOS"):
        vistas = flags_dos_pods(flag)
        exigir("a " + flag, bool(vistas) and set(vistas) == {"ligada"}, "nao esta ligada em cada Pod", flags=vistas)
    novo = Cliente()
    novo.consentir("ola")
    sem_nada_a_meio(novo)
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        com_o_que_ficou_a_meio(cliente)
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
        raise aplicar.Recusado("menu: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_menu()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
