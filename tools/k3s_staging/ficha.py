"""A ficha do produto na conversa, em `staging` (KAM-388): os tres botoes, os detalhes e a quantidade depois do «Comprar».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. Escreve no carregador da loja de
ensaio uma ficha de medicao, como o painel a escreve, e no fim repoe a que la estava.

1. a flag esta ligada em cada Pod do AGR, no `com` e no `onboarding-web`;
2. o dono grava a ficha, e um texto com um preco e recusado;
3. um cliente pergunta pelo artigo: «Comprar», «Ver detalhes» e «Outro produto», sem perguntar ainda a quantidade;
4. «Ver detalhes» mostra a descricao, as caracteristicas e a garantia, sem o codigo do produto nem o stock;
5. «Comprar» pergunta a quantidade, e a quantidade tocada chega ao resumo;
6. «Outro produto» pergunta o que procura, sem falar mais do artigo;
7. o dono apaga a ficha: outro cliente so ve dois botoes, e um «Ver detalhes» antigo diz que ja nao ha.

**Nao fica encomenda nenhuma**, e os contactos limpam-se no fim. Ficam duas a quatro linhas no `audit_log`, e a ficha com o
dono como autor: uma importacao do Catalogo AI ja nao a preenche. Nao corras isto durante uma instalacao.

**Precisa de um ponto de levantamento activo** na loja de ensaio (o `levantamento` deixa-o ligado): com a flag dos pontos e
sem nenhum, a loja nao regista encomendas e o passo 5 para no resumo.

`python -m k3s_staging --root .. ficha --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

#: O que o dono escreve. O G1 (`db/tests_jornadas/pilha_da_loja.py`) aprova este texto, porque la nao ha classificador.
SKU = "stg-carregador"
DETALHES = {
    "descricao": "Carregador de parede com cabo de um metro.",
    "caracteristicas": [{"nome": "Cor", "valor": "branco"}, {"nome": "Material", "valor": "pl\u00e1stico"}],
    "garantia": "6 meses",
}

MEDICAO = r'''
PERGUNTA = "quanto custa o carregador de parede?"
LINHAS = [DETALHES["descricao"], "Cor: branco", "Material: pl\u00e1stico", "Garantia: 6 meses"]
VAZIA = {"descricao": None, "caracteristicas": [], "garantia": None}


def ficha():
    return no_com("/internal/product-details", sku=SKU)


def gravar_ficha(textos):
    """Como o painel: le a versao e grava os tres textos."""
    corpo = {c: textos[c] for c in VAZIA}
    return no_com("/internal/save-product-details", sku=SKU, versao=ficha()["versao"], **corpo)


def textos_de(lida):
    return {c: lida[c] for c in VAZIA}


def repor_a_ficha(antes):
    """So desfaz a nossa: se outra mao gravou a meio, a escolha dela fica."""
    agora = textos_de(ficha())
    if agora in (DETALHES, VAZIA) and agora != antes:
        gravar_ficha(antes)
        agora = textos_de(ficha())
    emitir("reposicao", agora == antes, sku=SKU)
    if agora != antes:
        raise Falhou("a ficha do %s nao voltou a de antes" % SKU)


def botoes(r):
    return sorted(i for i in r["opcoes"].values() if i.startswith("art:"))


def com_ficha(cliente):
    comprar, detalhes = "art:comprar:" + SKU, "art:detalhes:" + SKU
    r = escrever(cliente, PERGUNTA)
    exigir("os tres botoes", botoes(r) == sorted([comprar, detalhes, "art:outro"]) and len(r["opcoes"]) == 3 and
           not ids_de(r, "qty:"), "nao deu os tres, ou perguntou ja a quantidade", reply_id=r["id"], opcoes=botoes(r))
    r = tocar_no_id(cliente, detalhes)
    exigir("os detalhes", all(l in r["texto"] for l in LINHAS), "nao mostrou a ficha inteira", reply_id=r["id"],
           linhas=sum(l in r["texto"] for l in LINHAS))
    exigir("sem codigo nem stock", SKU not in r["texto"] and "unidade" not in r["texto"].lower(),
           "os detalhes levam o codigo do produto ou o stock", reply_id=r["id"])
    exigir("os botoes dos detalhes", botoes(r) == sorted([comprar, "art:outro"]), "nao deixou comprar a seguir",
           reply_id=r["id"], opcoes=botoes(r))
    r = tocar_no_id(cliente, comprar)
    lidos = ids_de(r, "qty:")
    exigir("a quantidade depois do Comprar", bool(lidos) and not botoes(r), "nao perguntou a quantidade", reply_id=r["id"])
    r = tocar_no_id(cliente, lidos[0], "list_reply")
    exigir("o resumo", len(ids_de(r, "confirm:")) == 1 and "Total: " in r["texto"], "nao chegou ao resumo com o Confirmar",
           reply_id=r["id"])


def outro_produto(cliente):
    escrever(cliente, PERGUNTA)
    r = tocar_no_id(cliente, "art:outro")
    exigir("outro produto", "o que procura" in r["texto"] and "Carregador" not in r["texto"] and not botoes(r),
           "nao perguntou o que procura", reply_id=r["id"])


def sem_ficha(cliente):
    r = escrever(cliente, PERGUNTA)
    exigir("dois botoes sem ficha", botoes(r) == sorted(["art:comprar:" + SKU, "art:outro"]),
           "ofereceu detalhes que nao ha, ou nao deixou comprar", reply_id=r["id"], opcoes=botoes(r))
    r = tocar_no_id(cliente, "art:detalhes:" + SKU)
    exigir("um toque antigo nos detalhes", "detalhes deste produto n\u00e3o est\u00e3o" in r["texto"] and bool(botoes(r)),
           "nao disse que ja nao ha detalhes, ou deixou o cliente sem saida", reply_id=r["id"])


def medir_a_ficha():
    flags = flags_dos_pods("KAMBA_FICHA_DO_PRODUTO")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "a ficha nao esta ligada em todos", flags=flags)
    outras = {s: flag_do_pod(s, "COM_FICHA_DO_PRODUTO") for s in ("com", "onboarding-web")}
    exigir("a flag no com e no painel", set(outras.values()) == {"1"}, "falta a flag", flags=outras)
    antes = textos_de(ficha())
    primeiro, segundo, terceiro = Cliente(), Cliente(), Cliente()
    try:
        feito = gravar_ficha(dict(DETALHES, garantia="6 meses, por 500 Kz"))
        exigir("um preco nao entra", feito["desfecho"] == "invalida" and textos_de(ficha()) == antes,
               "o COM aceitou um preco na ficha", desfecho=feito["desfecho"])
        feito = gravar_ficha(DETALHES)
        exigir("o dono grava", feito["desfecho"] == "gravada" and textos_de(ficha()) == DETALHES,
               "a ficha nao ficou como o dono a escreveu", desfecho=feito["desfecho"])
        primeiro.consentir("ola")
        com_ficha(primeiro)
        segundo.consentir("ola")
        outro_produto(segundo)
        exigir("o dono apaga", gravar_ficha(VAZIA)["desfecho"] == "gravada", "a ficha nao se apagou")
        terceiro.consentir("ola")
        sem_ficha(terceiro)
    finally:
        with a_repor():
            repor_a_ficha(antes)
    feitas = sum(encomendas(c) for c in (primeiro, segundo, terceiro))
    exigir("nenhuma encomenda", feitas == 0, "a medicao deixou uma encomenda", encomendas=feitas)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("ficha: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_ficha()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + f"SKU = {SKU!r}\nDETALHES = {ascii(DETALHES)}\n" + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
