"""O carrinho em `staging` (KAM-392): remover pela lista dos artigos, e o preco que muda antes do «Confirmar».

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas do painel da `stock`, e limpa o contacto sintetico
no fim. **Sobe o preco do `stg-cabo` em 100 Kz enquanto corre** (cerca de um minuto) e repoe-no.

1. a flag do carrinho esta ligada no AGR, e o cliente junta duas linhas, a primeira pela legenda de uma imagem (KAM-384);
2. «Alterar» e «Carrinho» (ou «Mudar carrinho», sem a flag do KAM-398), «Tirar um artigo», e a escolha do carregador na lista: fica so o cabo;
3. o cliente manda uma imagem (KAM-481): pede-se que escreva, e os dois cabos nao passam a quatro, que o total do passo 4 diria;
4. o dono muda o preco; o «Confirmar» que o cliente ja tinha nao encomenda: diz o preco novo e da outro botao;
5. o «Confirmar» velho outra vez: recusado, e continua a nao haver encomenda.

**Limites.** O «Confirmar» do preco novo nao se toca, para nao criar uma encomenda: que ele encomenda mede-se na primeira
volta do telefone (`docs/evidencia/KAM-392.md`) e no gate 4. Com o defeito que aqui se procura, o passo 4 criava uma, e
ela ficava na loja de ensaio: a medicao reprova e diz quantas.

`python -m k3s_staging --root .. carrinho --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-392"
CABO = "stg-cabo"
SUBIDA = 10000


def kz(minor):
    """`250000` em `2 500 Kz`, como o renderizador escreve um valor sem centimos."""
    return "{:,}".format(minor // 100).replace(",", " ") + " Kz"


def identificar(cliente):
    """KAM-394: com a flag ligada o "Confirmar" pede antes o nome e o numero. Quem mede outra coisa da-os ja."""
    if getattr(cliente, "identificado", False) or not cliente.contacto:
        return
    cliente.identificado = True
    if flag_do_pod("com", "KAMBA_IDENTIFICACAO_DO_CLIENTE") != "ligada":
        return
    for dado in ({"campo": "nome", "resposta": "dado", "valor": "Cliente de Ensaio"},
                 {"campo": "numero", "resposta": "whatsapp"}):
        no_com("/internal/save-customer-detail", contact_id=cliente.contacto, **dado)


def dizer(cliente, rotulo, mensagem):
    """Uma mensagem do cliente, e a resposta do AGR: `{id, texto, opcoes}`. O texto nunca se imprime.

    O que sai por evento (as instrucoes de pagamento, um aviso) nao responde a mensagem nenhuma e pode chegar a meio: a
    chave diz quem o escreveu, e so conta o que o turno escreveu. Quem quer um aviso procura-o com a `saida_com`."""
    identificar(cliente)
    cliente.enviar(mensagem)
    cliente.exigir_saida(rotulo)
    linhas = esperar(lambda: sql(
        "/*q:carrinho*/ SELECT reply_id, encode(convert_to(texto, 'UTF8'), 'hex'), encode(convert_to("
        "(coalesce(botoes, '[]'::jsonb) || coalesce(lista, '[]'::jsonb))::text, 'UTF8'), 'hex') "
        "FROM platform.agent_replies WHERE contact_id = '%s' AND criado_at > '%s' "
        "AND chave NOT LIKE '%%:notificar_cliente%%' ORDER BY criado_at DESC LIMIT 1;"
        % (cliente.contacto, cliente.escritas[-1])), 60)
    if not linhas:
        raise Falhou("'%s': o AGR nao respondeu" % rotulo)
    ident, texto, opcoes = linhas[0]
    dada = {"id": ident, "texto": " ".join(bytes.fromhex(texto).decode().split()),
            "opcoes": {o["titulo"]: o["id"] for o in json.loads(bytes.fromhex(opcoes).decode())}}
    # KAM-413: a sugestao toma o lugar do "Confirmar" uma vez por carrinho. Quem mede outra coisa passa a frente.
    seguir = [i for i in dada["opcoes"].values() if i.startswith("cart:seguir:")]
    if not seguir or getattr(cliente, "ve_sugestoes", False):
        return dada
    return dizer(cliente, "seguir", {"type": "interactive", "interactive": {
        "type": "list_reply", "list_reply": {"id": seguir[0], "title": "x"}}})


def escrever(cliente, texto):
    return dizer(cliente, texto, {"type": "text", "text": {"body": texto}})


def so_saidas(r):
    """Sem opcoes do passo: nenhuma, ou so as que o envio junta (KAM-599)."""
    return all(i == "falar_com_humano" or i.startswith(("cart:abrir:", "menu:")) for i in r["opcoes"].values())


def tocar(cliente, dada, titulo, tipo="button_reply"):
    if titulo not in dada["opcoes"]:
        raise Falhou("a resposta nao traz a opcao '%s'" % titulo)
    return dizer(cliente, titulo, {"type": "interactive", "interactive": {
        "type": tipo, tipo: {"id": dada["opcoes"][titulo], "title": titulo}}})


def imagem(cliente, rotulo, **legenda):
    """O `id` nao existe na Meta: a imagem nao se guarda, e a legenda le-se na mesma."""
    return dizer(cliente, rotulo, {"type": "image", "image": {"id": "0", "mime_type": "image/jpeg", **legenda}})


def mudar_o_carrinho(cliente, resumo):
    """KAM-398: com a flag, o resumo leva "Alterar", e o carrinho e uma linha da lista dele. Sem ela, "Mudar carrinho"."""
    if flag_do_pod("agr", "KAMBA_REVISAO_DA_ENCOMENDA") != "ligada":
        return tocar(cliente, resumo, "Mudar carrinho")
    return tocar(cliente, tocar(cliente, resumo, "Alterar"), "Carrinho", "list_reply")


def encomendas(cliente):
    return int(um("/*q:encomendas*/ SELECT count(*) FROM platform.orders_mirror WHERE contact_id = '%s';"
                  % cliente.contacto) or 0)


def gravar_preco(minor):
    return no_com("/internal/update-offer", sku=CABO, versao=oferta(CABO)["versao"], preco_tipo="fixo",
                  preco_minor=str(minor))


def repor_o_preco(antes, posto):
    """So desfaz o nosso: se outra mao gravou a meio, a escolha dela fica."""
    ficou = int(oferta(CABO)["precoMinor"])
    if ficou == posto:
        ficou = int(gravar_preco(antes)["precoMinor"])
    emitir("reposicao", ficou == antes, sku=CABO, preco_minor=ficou, antes=antes)
    if ficou != antes:
        raise Falhou("o preco do %s nao voltou ao de antes" % CABO)


def medir_o_carrinho():
    flag = flag_do_pod("agr", "KAMBA_CARRINHO_DE_VARIAS_LINHAS")
    exigir("a flag em staging", flag == "ligada", "a flag do carrinho esta desligada", flag=flag)
    actual = oferta(CABO)
    if actual["precoTipo"] != "fixo":
        raise Falhou("inconclusivo: o %s nao tem preco fixo" % CABO)
    antes = int(actual["precoMinor"])
    posto = antes + SUBIDA
    cliente = Cliente()
    cliente.consentir("ola")
    if flag_do_pod("worker-canal-entrada", "KAMBA_IMAGEM_DO_CLIENTE") == "ligada":
        imagem(cliente, "a legenda", caption="quero comprar carregador")
    else:
        escrever(cliente, "quero comprar carregador")
    r = escrever(cliente, "quero 2 cabos USB")
    exigir("duas linhas no carrinho", "Cabo USB" in r["texto"] and "Carregador" in r["texto"] and
           "Confirmar" in r["opcoes"], "o carrinho nao tem as duas", reply_id=r["id"])
    r = mudar_o_carrinho(cliente, r)
    r = tocar(cliente, r, "Tirar um artigo", "list_reply")
    exigir("a lista dos artigos", len(r["opcoes"]) == 2 and "Carregador de parede" in r["opcoes"],
           "a lista nao traz os dois artigos", reply_id=r["id"], opcoes=len(r["opcoes"]))
    r = tocar(cliente, r, "Carregador de parede", "list_reply")
    exigir("remover pela lista", "Carregador" not in r["texto"] and "Total: " + kz(2 * antes) in r["texto"] and
           "Confirmar" in r["opcoes"], "nao ficou so o cabo", reply_id=r["id"])
    velho = r
    r = imagem(cliente, "uma imagem")
    exigir("a imagem nao compra", "mensagens escritas" in r["texto"] and so_saidas(r),
           "a imagem nao teve o pedido de escrever", reply_id=r["id"], opcoes=len(r["opcoes"]))
    try:
        gravar_preco(posto)
        r = tocar(cliente, velho, "Confirmar")
        feitas = encomendas(cliente)
        exigir("o preco que mudou", feitas == 0 and "mudou" in r["texto"] and "Total: " + kz(2 * posto) in r["texto"] and
               r["opcoes"].get("Confirmar") not in (None, velho["opcoes"]["Confirmar"]),
               "encomendou, ou nao mostrou o preco novo com outro botao", reply_id=r["id"], encomendas=feitas,
               diz_que_mudou="mudou" in r["texto"], total_novo=kz(2 * posto) in r["texto"])
        r = tocar(cliente, velho, "Confirmar")
        feitas = encomendas(cliente)
        exigir("o botao velho", feitas == 0 and "Total: " + kz(2 * posto) in r["texto"] and
               r["opcoes"].get("Confirmar") not in (None, velho["opcoes"]["Confirmar"]),
               "o botao do preco antigo ainda serve", reply_id=r["id"], encomendas=feitas)
    finally:
        with a_repor():
            repor_o_preco(antes, posto)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("carrinho: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_carrinho()\n")
    # A `stock` primeiro: as chamadas do painel ao COM sao as dela, e o ACTOR daqui fica por cima.
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
