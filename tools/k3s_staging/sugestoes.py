"""O que se sugere em `staging` a quem junta um artigo ao carrinho (KAM-413), e o interruptor da loja.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. **Desliga as sugestoes da loja de
ensaio enquanto corre o primeiro passo** (menos de um minuto), pela rota do COM que o painel chama, e repoe-nas sempre.

1. a flag esta ligada em cada Pod do AGR e no painel;
2. com a definicao da loja em «Nao», quem junta um artigo recebe o «Confirmar» na mesma resposta, sem sugestao;
3. reposta, outro cliente junta um artigo: recebe ate tres produtos em lista, cada um com o preco, e «Não, obrigado» no
   fim, sem o «Confirmar» e sem o artigo que ja tem;
4. toca numa: ve esse produto, volta ao carrinho, e o artigo continua la;
5. junta outro artigo: nenhuma sugestao, e o «Confirmar» com os dois;
6. outro cliente escreve «não quero», que fora daqui larga o carrinho: ve o carrinho dele, com o «Confirmar».

**Limites.** Nao fica encomenda nenhuma, e por isso a loja de ensaio so da sugestoes por categoria: as das compras
conjuntas, e o isolamento, provam-se contra a base em `db/tests_produtos/test_sugestoes.py`.

`python -m k3s_staging --root .. sugestoes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
CHAVE = "carrinho.sugerir"
SEGUIR = "cart:seguir:"


def definicao():
    itens = [i for i in no_com("/internal/store-settings").get("itens", []) if i["chave"] == CHAVE]
    if not itens:
        raise Falhou("o COM nao conhece a definicao " + CHAVE)
    return itens[0]


def gravar_a_definicao(valor, versao):
    return no_com("/internal/update-store-setting", chave=CHAVE, valor=valor, versao=versao)


def repor_a_definicao(antes):
    """So desfaz a nossa: se outra mao gravou a meio, a escolha dela fica."""
    agora = definicao()
    if agora["versao"] == antes["versao"] + 1 and agora["valor"] is False:
        agora = gravar_a_definicao(antes["valor"] if antes["daLoja"] else None, agora["versao"])
    ok = agora["valor"] == antes["valor"] and agora["daLoja"] == antes["daLoja"]
    emitir("reposicao", ok, valor=agora["valor"], versao=agora["versao"])
    if not ok:
        raise Falhou("a definicao das sugestoes nao voltou ao valor de antes")


def linhas_da_lista(r):
    """`[(id, detalhe)]` da lista da resposta. O titulo e o texto nunca se imprimem."""
    cru = um("/*q:lista*/ SELECT encode(convert_to(coalesce(lista, '[]'::jsonb)::text, 'UTF8'), 'hex') "
             "FROM platform.agent_replies WHERE reply_id = '%s';" % r["id"])
    return [(l["id"], l.get("descricao") or "") for l in json.loads(bytes.fromhex(cru).decode())]


def comprador():
    cliente = Cliente()
    cliente.ve_sugestoes = True
    cliente.consentir("ola")
    return cliente


def so_o_resumo(rotulo, r, *nomes):
    exigir(rotulo, len(ids_de(r, "confirm:")) == 1 and not ids_de(r, SEGUIR) and "Total: " in r["texto"]
           and all(n in r["texto"] for n in nomes), "nao deu o carrinho com o Confirmar, ou sugeriu", reply_id=r["id"],
           opcoes=len(r["opcoes"]))


def com_sugestao(rotulo, r):
    lidas = linhas_da_lista(r)
    produtos = lidas[:-1]
    exigir(rotulo, 1 <= len(produtos) <= 3 and lidas[-1][0].startswith(SEGUIR) and not ids_de(r, "confirm:")
           and all(i.startswith("opt:") and i != "opt:stg-carregador" and "Kz" in d for i, d in produtos),
           "nao deu ate tres produtos com o preco e o Nao, obrigado no fim", reply_id=r["id"], opcoes=[i for i, _ in lidas])
    return [i for i, _ in produtos]


def medir_as_sugestoes():
    flags = flags_dos_pods("KAMBA_SUGESTOES")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "nao esta ligada em todos", flags=flags)
    flag = flag_do_pod("onboarding-web", "KAMBA_SUGESTOES")
    exigir("a flag no painel", flag == "ligada", "nao esta ligada", flag=flag)
    antes = definicao()
    exigir("a loja sugere", antes["valor"] is True, "inconclusivo: a loja desligou as sugestoes", versao=antes["versao"])
    calado, primeiro, segundo = comprador(), comprador(), comprador()
    try:
        gravar_a_definicao(False, antes["versao"])
        so_o_resumo("desligada pela loja", escrever(calado, "quero comprar carregador"), "Carregador")
    finally:
        with a_repor():
            repor_a_definicao(antes)
    sugeridos = com_sugestao("a sugestao", escrever(primeiro, "quero comprar carregador"))
    r = tocar_no_id(primeiro, sugeridos[0], "list_reply")
    voltar = ids_de(r, "cart:abrir:")
    exigir("o produto tocado", ids_de(r, "art:comprar:") == ["art:comprar:" + sugeridos[0][4:]] and len(voltar) == 1,
           "nao abriu o produto, ou nao deixa voltar ao carrinho", reply_id=r["id"], opcoes=len(r["opcoes"]))
    so_o_resumo("o carrinho mantem-se", tocar_no_id(primeiro, voltar[0]), "Carregador")
    so_o_resumo("uma por carrinho", escrever(primeiro, "quero 2 cabos USB"), "Carregador", "Cabo USB")
    com_sugestao("a sugestao do outro cliente", escrever(segundo, "quero comprar carregador"))
    so_o_resumo("nao quero", escrever(segundo, "n\u00e3o quero"), "Carregador")
    exigir("nenhuma encomenda", sum(encomendas(c) for c in (calado, primeiro, segundo)) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("sugestoes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_as_sugestoes()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
