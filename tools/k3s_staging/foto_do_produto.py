"""A fotografia do produto na conversa, em `staging` (KAM-362): sai com os botoes do artigo, e uma vez so.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa os contactos sinteticos no fim. Nao cria encomendas.

1. a flag esta ligada em cada Pod do AGR;
2. o carregador da loja de ensaio fica com uma fotografia, se ainda nao a tem: um **desenho** gravado pelo `onboarding-lote`, e a
   chave dele dita ao COM, como o AGR a diz ao publicar;
3. um cliente pergunta pelo artigo: a resposta leva os botoes e a chave da fotografia;
4. pergunta outra vez pelo mesmo artigo: a resposta ja nao a leva.

**A imagem e sintetica (KAM-049), e fica no produto**, para se ver num telefone verdadeiro: os contactos desta medicao nao existem
no WhatsApp, e por isso ela **nao prova que a Meta mostra a imagem**. Isso ve-se a perguntar pelo carregador num telefone. A copia
que o AGR faz da foto do dono tambem fica por medir aqui: prova-se em `test_foto_do_produto` e `test_catalogo`.

`python -m k3s_staging --root .. foto-do-produto --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

SKU = "stg-carregador"

#: Um carregador desenhado, com «IMAGEM DE ENSAIO KAMBA» por cima: 640 por 480, quatro KB.
DESENHO = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDABQODxIPDRQSEBIXFRQYHjIhHhwcHj0sLiQySUBMS0dARkVQWnNiUFVtVkVGZIhlbXd7gYKBTmCNl4x9lnN+"
    "gXz/2wBDARUXFx4aHjshITt8U0ZTfHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHx8fHz/wAARCAHgAoADASIAAhEB"
    "AxEB/8QAGwABAQEBAQEBAQAAAAAAAAAAAAYFBwQDAQL/xAA+EAEAAgECAQYLBgUDBQAAAAAAAQIDBBEGBRIhNYKyFiIxNEFRU3OSsdETYXFygZEUFVKh"
    "wTIz8CNCVGKT/8QAFwEBAQEBAAAAAAAAAAAAAAAAAAIBA//EABoRAQADAQEBAAAAAAAAAAAAAAABAjESEVH/2gAMAwEAAhEDEQA/AK0BgAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAPlGpxTelIv415tFY2npmvRL6s"
    "62mzRal603tjnLaI3jp3yRMR+sbkqrETr1/xWH7PJfn+LitzbztPRPq/uX1OLHO1reiJ3iJmIifJvPoeXFpMsROO29Ytki9rxt07Ur6//aP7P4jBqsWn"
    "zYqUm1rf6Lb19Ec2Inf1xET+voZ7K+a/XujPjnLOOOdNqztO1J2idt/Ltt6YfzGrwWxY8sZPEy2itJ2npmeh86Uy01ea22XmXvExtzebMc2I6d+n0PLi"
    "0eeuLDjmni4/s7bbx0TvXnfttb9z2WRWv1oZNTixXml5tvERadqzMRHT0zMR0eSSNRjtknHWbTaJ2nakzEdG/l228kw+V4y01OS9MM3i+OtYneIjeJt5"
    "en74fLS4MunyTSftZpvXaY5vNnalY3nfp9B6cx49UZ8c5ZxxzptWdp2pO0Ttv5dtvTD8x6nDlpjvjvvXJO1Z2npnaZ/xL5Uplpq81tsvMveJjbm82Y5s"
    "R079PofHBpc2K2kiK+LEROSN48W0Umv994/Y9k5r5r111OK0WmLdEV528xMbx649cfg/f4nDza25+0WpN4mY26I23+cPHGnzTX7OtLY8do5tom0WivTG"
    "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"
)

#: No Pod do `onboarding-lote`, o processo que escreve em qualquer classe. Entrada: `{"tenant": t, "jpeg": base64, "tiradas": n}`.
NODE = r"""
const raiz = process.cwd();
const { armazenamentoDoLote } = await import(raiz + '/services/onboarding-web/src/lote/processo.ts');
let entrada = '';
for await (const p of process.stdin) entrada += p;
const o = JSON.parse(entrada);
const ctx = { tenantId: o.tenant };
const sto = armazenamentoDoLote({ ambiente: 'staging', env: process.env });
// Repetir escreve por cima, e nao deixa ficheiros soltos. Uma que o dono tirou nunca volta (KAM-606): a seguinte tem outro numero.
const chave = `t/${o.tenant}/produto/2026/12/00000000-0000-4000-8000-${String(o.tiradas * 1000 + 362).padStart(12, '0')}`;
await sto.put(ctx, chave, Buffer.from(o.jpeg, 'base64'), { contentType: 'image/jpeg', classe: 'produto', retainUntil: new Date(Date.now() + 3650 * 86400000) });
process.stdout.write('\n' + JSON.stringify({ chave }) + '\n');
"""

MEDICAO = r'''
PERGUNTA = "quanto custa o carregador de parede?"


def foto_do_produto():
    return um("/*q:foto*/ SELECT coalesce(max(foto_ref), '') FROM platform.offer_terms WHERE tenant_id = '%s' AND sku = '%s';"
              % (TENANT, SKU)).strip()


def fotos_tiradas():
    return int(um("/*q:tiradas*/ SELECT coalesce(max(cardinality(fotos_retiradas)), 0) FROM platform.offer_terms "
                  "WHERE tenant_id = '%s' AND sku = '%s';" % (TENANT, SKU)))


def por_a_foto():
    """So se faltar: nao se toma o lugar de uma que o dono da loja de ensaio la tenha posto."""
    if foto_do_produto():
        return False
    feito = no_pod("onboarding-lote", NODE_DA_FOTO, json.dumps({"tenant": TENANT, "jpeg": DESENHO, "tiradas": fotos_tiradas()}))
    try:
        chave = json.loads(feito.stdout.strip().splitlines()[-1])["chave"]
    except (IndexError, ValueError, KeyError):
        raise Falhou("o armazem nao respondeu (codigo %d)" % feito.returncode)
    agora = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    no_com("/internal/publish-product", sku=SKU, confirmacao={"actor_id": ACTOR, "em": agora}, foto_ref=chave)
    exigir("a fotografia gravada", foto_do_produto() == chave, "o COM nao gravou a chave")
    return True


def foto_da_resposta(r):
    return um("/*q:enviada*/ SELECT coalesce(media_ref, '') FROM platform.agent_replies WHERE reply_id = '%s';" % r["id"]).strip()


def medir_a_foto():
    flags = flags_dos_pods("KAMBA_FOTO_DO_PRODUTO")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "a fotografia nao esta ligada em todos", flags=flags)
    emitir("fotografia", True, posta_agora=por_a_foto())
    cliente = Cliente()
    cliente.consentir("ola")
    r = escrever(cliente, PERGUNTA)
    exigir("com os botoes", bool(ids_de(r, "art:")), "nao mostrou o artigo com os botoes", reply_id=r["id"])
    exigir("a primeira leva a fotografia", foto_da_resposta(r) == foto_do_produto(), "saiu sem ela, ou com outra", reply_id=r["id"])
    r = escrever(cliente, PERGUNTA)
    exigir("a segunda ja nao", bool(ids_de(r, "art:")) and foto_da_resposta(r) == "", "repetiu a fotografia", reply_id=r["id"])
    exigir("nenhuma encomenda", encomendas(cliente) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("foto-do-produto: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_foto()\n")
    nossos = f"import datetime\nSKU = {SKU!r}\nDESENHO = {DESENHO!r}\nNODE_DA_FOTO = {NODE!r}\n"
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + nossos + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
