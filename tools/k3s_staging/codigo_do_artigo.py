"""O codigo de barras e a referencia em `staging` (KAM-385): o dono escreve o codigo, e o cliente encontra o artigo.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. **Escreve um codigo de barras no
`stg-cabo` enquanto corre** (cerca de um minuto), e repoe no fim o que la estava.

1. as flags do codigo e da ajuda estao ligadas em cada Pod do AGR, e a do COM nele e no painel;
2. o dono escreve o codigo pela chamada que o painel faz, e o COM recusa-o noutro artigo;
3. um cliente escreve o codigo: ve so esse artigo, sem o codigo nem a referencia na resposta;
4. escreve a referencia em maiusculas e sem o hifen: ve o mesmo;
5. escreve um codigo que nenhum artigo tem: tem resposta, sem esse artigo;
6. com outro artigo a vista, escreve «quero 2 do <codigo>»: o resumo traz duas unidades e o total delas.

**Nao fica encomenda nenhuma**, e o contacto limpa-se no fim. Os codigos comecam por 2, a gama que o GS1 deixa para
uso interno das lojas. Nao corras isto ao mesmo tempo que a `carrinho`, nem durante uma instalacao.

`python -m k3s_staging --root .. codigo-do-artigo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-385"
CODIGO = "2000000003856"
SEM_ARTIGO = "2000000003863"
OUTRO = "stg-carregador"


def gravar_codigo(sku, codigo):
    return no_com("/internal/update-offer", sku=sku, versao=oferta(sku)["versao"], codigo_barras=codigo)


def repor_os_codigos(antes):
    """So desfaz o nosso: se outra mao gravou a meio, a escolha dela fica. Escreve tudo antes de imprimir."""
    ficou = {}
    for sku in antes:
        try:
            ficou[sku] = oferta(sku)["codigoBarras"]
            if ficou[sku] == CODIGO:
                ficou[sku] = gravar_codigo(sku, antes[sku])["codigoBarras"]
        except Falhou:
            ficou[sku] = "por ler"
    for sku in antes:
        emitir("reposicao", ficou[sku] == antes[sku], sku=sku)
    if ficou != antes:
        raise Falhou("um codigo nao voltou ao de antes")


def so_o_cabo(cliente, rotulo, texto):
    r = escrever(cliente, texto)
    exigir(rotulo, "Cabo USB" in r["texto"] and not ids_de(r, "opt:"), "nao mostrou so esse artigo",
           reply_id=r["id"], artigos=len(ids_de(r, "opt:")))
    exigir(rotulo + ": o texto", CODIGO not in r["texto"] and CABO not in r["texto"].lower(),
           "a resposta mostra o codigo ou a referencia", reply_id=r["id"])


def medir_o_codigo():
    for flag in ("KAMBA_CODIGO_DO_ARTIGO", "KAMBA_AJUDA_NA_PESQUISA"):
        vistas = flags_dos_pods(flag)
        exigir("a " + flag, bool(vistas) and set(vistas) == {"ligada"}, "nao esta ligada em cada Pod", flags=vistas)
    for servico in ("com", "onboarding-web"):
        exigir("a flag no " + servico, flag_do_pod(servico, "COM_CODIGO_DE_BARRAS") == "1", "nao esta ligada")
    actual = oferta(CABO)
    if actual["precoTipo"] != "fixo":
        raise Falhou("inconclusivo: o %s nao tem preco fixo" % CABO)
    # Uma medicao que morreu a meio deixa o nosso: esse nao e o de antes.
    antes = {sku: None if posto == CODIGO else posto for sku, posto in
             ((CABO, actual["codigoBarras"]), (OUTRO, oferta(OUTRO)["codigoBarras"]))}
    cliente = Cliente()
    try:
        exigir("o dono escreve o codigo", gravar_codigo(CABO, CODIGO)["codigoBarras"] == CODIGO, "nao ficou gravado")
        try:
            gravar_codigo(OUTRO, CODIGO)
            recusa = "nenhuma"
        except Falhou as erro:
            recusa = str(erro)
        exigir("um codigo, um artigo", "HTTP 400" in recusa, "o COM nao o recusou noutro artigo", recusa=recusa)
        cliente.consentir("ola")
        so_o_cabo(cliente, "o codigo de barras", CODIGO)
        so_o_cabo(cliente, "a referencia sem o hifen", "ref. " + CABO.replace("-", "").upper())
        r = escrever(cliente, SEM_ARTIGO)
        exigir("um codigo que ninguem tem", bool(r["texto"]) and "Cabo USB" not in r["texto"], "mostrou o artigo",
               reply_id=r["id"])
        # Com outro artigo a vista: a compra e do codigo, e nao dele.
        escrever(cliente, "quanto custa o carregador de parede?")
        r = escrever(cliente, "quero 2 do " + CODIGO)
        exigir("comprar pelo codigo", len(ids_de(r, "confirm:")) == 1 and kz(2 * int(actual["precoMinor"])) in r["texto"],
               "o resumo nao traz duas unidades", reply_id=r["id"])
    finally:
        with a_repor():
            repor_os_codigos(antes)
    exigir("nenhuma encomenda", encomendas(cliente) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("codigo-do-artigo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_codigo()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
