"""Um produto com variantes em `staging` (KAM-389): o dono escreve as combinacoes, e o cliente escolhe a cor e o tamanho.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. Leva cerca de um minuto. **Usa um
artigo so dela**, o `med-389-camisola`, que cria na primeira vez; no fim volta a ser um produto simples com stock zero.

1. a flag esta ligada em cada Pod do AGR, no `com` e no `onboarding-web`;
2. o dono grava duas cores e dois tamanhos, com uma das quatro combinacoes esgotada;
3. um cliente toca em «Comprar»: pergunta-se a cor, e ainda nao a quantidade;
4. toca no azul: pergunta-se o tamanho, com os dois; escreve «42»: a lista de quantidades e da combinacao;
5. toca numa quantidade: o resumo traz o nome da combinacao e o preco dela, que e outro;
6. toca no preto: o tamanho que resta diz-se, e nao se pergunta; troca para o 42, que em preto se esgotou:
   pergunta-se a cor, e so ha azul;
7. o dono esgota a que o cliente ia levar: um toque antigo na quantidade nao a poe no carrinho, diz porque e oferece a outra;
8. perguntado pelo nome, o produto aparece uma so vez.

**Nao fica encomenda nenhuma**, e o contacto limpa-se no fim. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. variantes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-389"
SKU = "med-389-camisola"
NOME = "Camisola de algodao"
PRECO, PRECO_DO_AZUL_42 = 150000, 180000
EIXOS = [{"nome": "Cor", "valores": ["Azul", "Preto"]}, {"nome": "Tamanho", "valores": ["M", "42"]}]


def o_produto():
    """O produto a venda. Cria-se uma vez, e o classificador da loja le-lhe o nome como a qualquer outro."""
    linhas = sql("/*q:camisola*/ SELECT estado FROM platform.offer_terms WHERE tenant_id = '%s' AND sku = '%s';" % (TENANT, SKU))
    existe = linhas[0][0] if linhas else ""
    if not existe:
        no_com("/internal/upsert-product-draft", sku=SKU, nome=NOME, preco_tipo="fixo", preco_minor=str(PRECO),
               stock_modo="garantido", categoria="electronica")
    if existe != "publicado":
        visto = no_com("/internal/screen", sujeito_tipo="produto", sujeito_ref=SKU, textos=[NOME],
                       finalidade="classificacao_de_catalogo", prazo_ms=20000)
        exigir("o nome do produto", visto["publicavel"], "o classificador nao o deixou publicar", regras=visto["regras"])
        em = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        no_com("/internal/publish-product", sku=SKU, confirmacao={"actor_id": ACTOR, "em": em}, stock=0)


def gravar(eixos, combinacoes):
    """Como o painel: le a versao e grava tudo o que se vende. `combinacoes`: `(cor, tamanho, stock, preco)`."""
    feito = no_com("/internal/save-product-variants", sku=SKU, nome=NOME, eixos=eixos,
                   versao=no_com("/internal/product-variants", sku=SKU)["versao"],
                   combinacoes=[{"valores": [cor, tamanho], "stock": s, "precoMinor": p} for cor, tamanho, s, p in combinacoes])
    return feito["desfecho"]


def com_azul_42(quantas):
    return [("Azul", "M", 3, None), ("Azul", "42", quantas, str(PRECO_DO_AZUL_42)), ("Preto", "M", 2, None),
            ("Preto", "42", 0, None)]


def repor_o_simples():
    desfecho = gravar([], [])
    emitir("reposicao", desfecho == "gravada", sku=SKU, desfecho=desfecho)
    if desfecho != "gravada":
        raise Falhou("o %s ficou com as variantes da medicao" % SKU)


def medir_as_variantes():
    flags = flags_dos_pods("KAMBA_VARIANTES")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    outras = {s: flag_do_pod(s, "COM_VARIANTES") for s in ("com", "onboarding-web")}
    exigir("a flag no com e no painel", set(outras.values()) == {"1"}, "falta a flag", flags=outras)
    o_produto()
    valor = "var:" + SKU + ":%s:%s"
    cliente = Cliente()
    try:
        desfecho = gravar(EIXOS, com_azul_42(2))
        exigir("o dono grava as combinacoes", desfecho == "gravada", "nao gravou", desfecho=desfecho)
        cliente.consentir("ola")
        r = tocar_no_id(cliente, "art:comprar:" + SKU)
        exigir("a cor", ids_de(r, "var:") == [valor % ("cor", "azul"), valor % ("cor", "preto")] and not ids_de(r, "qty:"),
               "nao perguntou so a cor", reply_id=r["id"], opcoes=ids_de(r, "var:"))
        r = tocar_no_id(cliente, valor % ("cor", "azul"))
        exigir("o tamanho", ids_de(r, "var:") == [valor % ("tamanho", "m"), valor % ("tamanho", "42")] and "Cor: Azul" in r["texto"],
               "nao perguntou o tamanho do azul", reply_id=r["id"], opcoes=ids_de(r, "var:"))
        r = escrever(cliente, "42")
        lidos = ids_de(r, "qty:")
        exigir("a quantidade da combinacao", len(lidos) == 2 and "(Azul, 42)" in r["texto"],
               "o tamanho escrito nao chegou a quantidade", reply_id=r["id"], opcoes=lidos)
        r = tocar_no_id(cliente, lidos[0], "list_reply")
        exigir("o resumo", len(ids_de(r, "confirm:")) == 1 and "(Azul, 42)" in r["texto"] and kz(PRECO_DO_AZUL_42) in r["texto"],
               "nao trouxe a combinacao com o preco dela", reply_id=r["id"])
        outro = Cliente()
        outro.consentir("ola")
        r = tocar_no_id(outro, valor % ("cor", "preto"))
        exigir("um so tamanho", bool(ids_de(r, "qty:")) and "(Preto, M)" in r["texto"] and not ids_de(r, "var:"),
               "perguntou o tamanho que so podia ser um", reply_id=r["id"])
        r = tocar_no_id(outro, valor % ("tamanho", "42"))
        exigir("a troca", "Tamanho: 42" in r["texto"] and ids_de(r, "var:") == [valor % ("cor", "azul")] and not ids_de(r, "qty:"),
               "ofereceu a cor que nao ha nesse tamanho, ou escolheu-a pelo cliente", reply_id=r["id"], opcoes=ids_de(r, "var:"))
        desfecho = gravar(EIXOS, com_azul_42(0))
        exigir("o dono esgota uma", desfecho == "gravada", "nao gravou", desfecho=desfecho)
        r = tocar_no_id(outro, lidos[0], "list_reply")
        exigir("esgotou entretanto", not ids_de(r, "confirm:") and "unidades suficientes" in r["texto"]
               and ids_de(r, "var:") == [valor % ("tamanho", "m")],
               "deixou-a no carrinho, ou nao disse porque com a outra", reply_id=r["id"], opcoes=ids_de(r, "var:"))
        r = escrever(outro, "quanto custa a camisola de algodao?")
        exigir("aparece uma vez", r["texto"].count(NOME) == 1 and len(ids_de(r, "opt:")) == 0, "as combinacoes aparecem na pesquisa",
               reply_id=r["id"], vezes=r["texto"].count(NOME))
        exigir("nenhuma encomenda", encomendas(cliente) + encomendas(outro) == 0, "a medicao deixou uma encomenda")
    finally:
        with a_repor():
            repor_o_simples()
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("variantes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_as_variantes()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
