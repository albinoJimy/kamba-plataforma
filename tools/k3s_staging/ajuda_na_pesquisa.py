"""O que o cliente recebe em `staging` quando a pesquisa falha (KAM-387): categorias, alternativas e a referencia.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. **Poe a zero o stock de um artigo da
loja de ensaio enquanto corre** (cerca de um minuto), e repoe-o no fim.

1. as flags da ajuda e dos filtros estao ligadas em cada Pod do AGR;
2. um cliente pede o que a loja nao tem: le as categorias dela numa lista, com o colega no fim e sem botoes;
3. toca na categoria: ve artigos, com a frase que os apresenta;
4. escreve a referencia de um artigo: ve so esse;
5. a opcao «Procurar um produto» diz que se pode escrever a referencia;
6. o dono poe um artigo a zero, e outro cliente pergunta por ele: ouve que nao ha, e le ate tres alternativas com o
   preco, com o colega no fim e sem quantas ha;
7. quer compra-lo: a mesma lista, sem «Confirmar»;
8. toca numa alternativa: ve essa.

**Nao fica encomenda nenhuma**, e os contactos limpam-se no fim. O toque no colega nao se faz aqui, porque abre uma
passagem: mede-o o G2. Nao corras isto ao mesmo tempo que a `stock`, nem durante uma instalacao.

`python -m k3s_staging --root .. ajuda-na-pesquisa --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
#: Um artigo de nome que nenhum outro tem: a pesquisa por ele nao traz outros com stock.
ARTIGOS = (("stg-auriculares", "auriculares com fio", "Auriculares com fio"),
           ("stg-carregador", "carregador de parede", "Carregador de parede"),
           ("stg-cabo", "cabo USB tipo C", "Cabo USB tipo C"))
COLEGA = "falar_com_humano"


def ids(r):
    return list(r["opcoes"].values())


def sem_resultados(cliente):
    r = escrever(cliente, "tem alguma bicicleta?")
    vistas = ids(r)
    exigir("as categorias da loja", 2 <= len(vistas) <= 4 and vistas[-1] == COLEGA and
           all(i.startswith("cat:") for i in vistas[:-1]) and "categoria da lista" in r["texto"],
           "nao deu as categorias, ou o colega nao vem no fim", reply_id=r["id"], opcoes=vistas)
    r = tocar_no_id(cliente, vistas[0], "list_reply")
    exigir("os artigos da categoria", len(ids_de(r, "opt:")) >= 2 and "Encontrei estes produtos" in r["texto"],
           "o toque nao mostrou os artigos", reply_id=r["id"], artigos=len(ids_de(r, "opt:")))
    r = escrever(cliente, "ref. stg-cabo")
    exigir("a referencia", "Cabo USB" in r["texto"] and not ids_de(r, "opt:"), "nao mostrou so esse artigo",
           reply_id=r["id"], artigos=len(ids_de(r, "opt:")))
    r = tocar_no_id(cliente, "menu:procurar", "list_reply")
    exigir("a dica da pesquisa", "refer\u00eancia" in r["texto"], "nao diz o que se pode escrever", reply_id=r["id"])


def alternativas(cliente, rotulo, texto, sku, nome):
    r = escrever(cliente, texto)
    vistas = ids(r)
    outros = vistas[:-1]
    exigir(rotulo, 1 <= len(outros) <= 3 and vistas[-1] == COLEGA and
           all(i.startswith("opt:") and i != "opt:" + sku for i in outros), "nao deu ate tres alternativas e o colega",
           reply_id=r["id"], opcoes=vistas)
    antes, _, depois = r["texto"].partition("Da mesma categoria")
    falta = "sem stock" in antes or "unidades suficientes" in antes
    exigir(rotulo + ": o texto", nome in antes and falta and "Kz" in depois and
           "unidade" not in depois.lower(), "nao diz que nao ha, ou nao da o preco das alternativas", reply_id=r["id"])
    return outros


def medir_a_ajuda():
    for flag in ("KAMBA_AJUDA_NA_PESQUISA", "KAMBA_FILTROS_DA_PESQUISA"):
        vistas = flags_dos_pods(flag)
        exigir("a " + flag, bool(vistas) and set(vistas) == {"ligada"}, "nao esta ligada em cada Pod", flags=vistas)
    primeiro, segundo = Cliente(), Cliente()
    primeiro.consentir("ola")
    sem_resultados(primeiro)
    for sku, pedido, nome in ARTIGOS:
        lida = oferta(sku)
        # O COM recusa um stock abaixo do reservado, e um por declarar nao se repoe.
        if lida["stockQuantidade"] and lida["stockReservada"] in (0, "0"):
            break
    else:
        raise Falhou("inconclusivo: nenhum artigo tem stock declarado e livre de reservas")
    antes, posto = {sku: lida["stockQuantidade"]}, {sku: 0}
    try:
        exigir("o dono poe a zero", gravar_stock(sku, 0)["stockQuantidade"] == 0, "o stock nao ficou a zero", sku=sku)
        segundo.consentir("ola")
        alternativas(segundo, "as alternativas", "quanto custa " + pedido + "?", sku, nome)
        outros = alternativas(segundo, "as alternativas numa compra", "quero comprar " + pedido, sku, nome)
        r = tocar_no_id(segundo, outros[0], "list_reply")
        exigir("a alternativa tocada", "Kz" in r["texto"] and nome not in r["texto"] and COLEGA not in ids(r),
               "nao mostrou a alternativa", reply_id=r["id"])
    finally:
        with a_repor():
            repor(antes, posto)
    exigir("nenhuma encomenda", encomendas(primeiro) + encomendas(segundo) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("ajuda-na-pesquisa: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_ajuda()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
