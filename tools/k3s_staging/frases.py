"""As frases que o cliente escreve por palavras dele, em `staging`, com o modelo verdadeiro (KAM-583).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o `escrever` do `carrinho`. Um contacto ficticio, sem pedido
nenhum, escreve cada frase e diz-se que resposta leu: umas decidem-se por regra, as outras so o modelo as percebe.

Com a `KAMBA_ESTADO_DA_CONVERSA` ligada (KAM-587) mede ainda o que uma frase vaga pode mudar: poe um artigo no carrinho,
diz que nao o quer, chama uma pessoa por palavras soltas, e o carrinho tem de la estar no fim, sem passagem nenhuma.

**Nao compra, nao declara pagamentos, nao escreve ao dono e nao chama ninguem da loja**: a oferta do colega le-se, e nao
se aceita. O contacto sai no fim, como no G2. O traco leva a frase, que esta neste ficheiro, e nunca a resposta.

Corre tambem sobre uma versao anterior ao ticket, para dizer o que ela respondia: nesse caso o fim e «falhou».

`python -m k3s_staging --root .. frases --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
# O que cada resposta traz e nenhuma das outras.
RESPOSTAS = {
    "despedida": ("Se precisar de mais alguma coisa",),
    "pos_venda": ("Quem trata disso \u00e9 uma pessoa da loja",),
    "mudar_entrega": ("s\u00f3 a loja pode mudar onde o recebe",),
    "corrigir_dados": ("Quem corrige os seus dados",),
    "taxa_entrega": ("A taxa de entrega depende da zona", "O pedido levanta-se na loja"),
    "pedido": ("nenhum pedido por concluir",),
    "fora_de_ambito": ("S\u00f3 posso ajudar com os produtos",),
}
# (a frase, o que se espera, se as regras a decidem)
FRASES = (
    # Primeiro: antes do KAM-583, um "ok" depois do "obrigado" aceitava o colega e passava a conversa.
    ("ok", "despedida", True),
    ("obrigado", "despedida", True),
    ("quero pagar", "pedido", True),
    ("quero devolver", "pos_venda", True),
    ("quero mudar a morada", "mudar_entrega", True),
    ("quanto custa a entrega?", "taxa_entrega", True),
    ("bue agradecido pela forca, mano", "despedida", False),
    ("a minha cena ja saiu dai?", "pedido", False),
    ("da pra acertar as contas como?", "pedido", False),
    ("a camisa que me deram tem um buraco", "pos_venda", False),
    ("dei mal o sitio onde e pra deixar as coisas", "mudar_entrega", False),
    ("puseram mal o meu apelido", "corrigir_dados", False),
    ("quanto e que cobram pra levar ate ao Kilamba?", "taxa_entrega", False),
)


def qual_resposta(texto):
    vistas = [nome for nome, marcas in RESPOSTAS.items() if any(m in texto for m in marcas)]
    return vistas[0] if len(vistas) == 1 else "outra"


DEMORAS = {True: [], False: []}


def demora(cliente, r, por_regra):
    """Os ms da mensagem do cliente ate a resposta escrita na base, pelo relogio dela. Nao conta a entrega da Meta."""
    ms = int(um("/*q:demora*/ SELECT round(extract(epoch FROM criado_at - '%s'::timestamptz) * 1000) "
                "FROM platform.agent_replies WHERE reply_id = '%s';" % (cliente.escritas[-1], r["id"])))
    DEMORAS[por_regra].append(ms)
    return ms


def resumo_das_demoras():
    return {nome: {"mensagens": len(v), "mediana_ms": sorted(v)[len(v) // 2], "maxima_ms": max(v)}
            for nome, v in (("por_regra", DEMORAS[True]), ("pelo_modelo", DEMORAS[False])) if v}


def a_vista(r):
    """A Meta recusa a entrega ao numero ficticio, e o Assistente so le um "nao" contra uma pergunta entregue."""
    sql("/*q:a-vista*/ UPDATE platform.agent_replies SET entregue_at = clock_timestamp() "
        "WHERE tenant_id = '%s' AND reply_id = '%s' AND entregue_at IS NULL;" % (TENANT, r["id"]))


def medir_o_estado():
    """KAM-587. Sem a flag nao ha o que medir, e diz-se."""
    flag = flag_do_pod("agr", "KAMBA_ESTADO_DA_CONVERSA")
    if flag != "ligada":
        emitir("o estado da conversa por medir", True, flag=flag)
        return True
    # Noutro contacto: o AGR descarta o que passe das 20 mensagens de um contacto num minuto (`RITMO_POR_CONTACTO`).
    cliente = Cliente()
    cliente.consentir("ola")
    certo = "Carregador" in escrever(cliente, "quero comprar carregador")["texto"]
    emitir("um artigo no carrinho", certo)
    # (a frase, o que a resposta pode trazer, se as regras a decidem)
    for frase, marcas, por_regra in (
        ("nao quero esta cor", ("Quer esvaziar o carrinho?",), True),
        ("nao", ("Carregador",), True),
        ("mano, chama ai um kota de carne e osso", ("Prefere falar com um colega", "N\u00e3o percebi"), False),
        ("ver carrinho", ("Carregador",), True),
        # KAM-598: o que a loja nao tem diz-se, em vez de se calar o segundo artigo.
        ("quero comprar um carregador e um submarino", ("Ainda n\u00e3o juntei tudo",), True),
    ):
        r = escrever(cliente, frase)
        a_vista(r)
        bem = any(m in r["texto"] for m in marcas)
        emitir("frase vaga", bem, frase=frase, por_regra=por_regra, reply_id=r["id"],
               demora_ms=demora(cliente, r, por_regra), **({} if bem else {"botoes": sorted(r["opcoes"])}))
        certo = certo and bem
    # KAM-599: uma pergunta sobre a loja, a meio da compra, deixa por onde voltar ao carrinho.
    r = escrever(cliente, "onde fica a loja?")
    volta = [i for i in r["opcoes"].values() if i.startswith("cart:abrir:")]
    emitir("a meio da compra ha por onde voltar", len(volta) == 1, reply_id=r["id"], opcoes=len(r["opcoes"]))
    certo = certo and len(volta) == 1
    if volta:
        r = tocar(cliente, r, "Ver o carrinho")
        emitir("e o carrinho abre-se", "Carregador" in r["texto"], reply_id=r["id"])
        certo = certo and "Carregador" in r["texto"]
    escrever(cliente, "cancelar")
    return certo


def medir_as_frases():
    inicio = um("/*q:relogio*/ SELECT clock_timestamp();")
    cliente = Cliente()
    cliente.consentir("ola")
    erradas = []
    for frase, esperada, por_regra in FRASES:
        r = escrever(cliente, frase)
        vista = qual_resposta(r["texto"])
        if vista != esperada:
            erradas.append(frase)
        emitir("frase", vista == esperada, frase=frase, vista=vista, esperada=esperada, por_regra=por_regra, reply_id=r["id"],
               demora_ms=demora(cliente, r, por_regra))
    estado_certo = medir_o_estado()
    time.sleep(3)
    linhas = sql("/*q:llm*/ SELECT coalesce(no_grafo, '-'), resultado, count(*), coalesce(sum(tokens_in), 0), "
                 "coalesce(sum(tokens_out), 0), coalesce(sum(custo_usd), 0), coalesce(max(latencia_ms), 0) "
                 "FROM dat.llm_call_log WHERE tenant_id = '%s' AND ts > '%s' AND papel = 'router' "
                 "GROUP BY 1, 2 ORDER BY 1, 2;" % (TENANT, inicio))
    emitir("o modelo", bool(linhas), linhas=[
        {"no_grafo": l[0], "resultado": l[1], "chamadas": int(l[2]), "tokens_in": int(l[3]), "tokens_out": int(l[4]),
         "custo_usd": l[5], "latencia_maxima_ms": int(l[6])} for l in linhas])
    emitir("a demora", True, **resumo_das_demoras())
    exigir("as frases todas", not erradas, "%d de %d com outra resposta" % (len(erradas), len(FRASES)))
    exigir("o estado da conversa", estado_certo, "uma frase vaga mudou o carrinho, ou passou a conversa")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("frases: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_as_frases()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
