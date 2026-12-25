"""Os filtros da pesquisa em `staging` (KAM-386): a caracteristica, o preco e o aviso de que se largou um deles.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `ficha`. Escreve no carregador da loja de
ensaio a ficha de medicao da `ficha`, espera que ela chegue ao indice, e no fim repoe a que la estava.

1. a flag esta ligada no `idx` e em cada Pod do AGR;
2. o dono grava a ficha, e as caracteristicas chegam ao indice;
3. um cliente pede por uma palavra que so esta na ficha, e ve o artigo;
4. outro pede o artigo com a cor e um preco que ele cumpre: ve so esse, sem aviso;
5. outro pede-o abaixo do preco dele: ouve que nao ha nada nesse preco, e ve-o na mesma;
6. outro pede uma pelicula dessa cor: ouve que nao ha nada com tudo o que pediu, e ve peliculas.

**Nao fica encomenda nenhuma**, e os contactos limpam-se no fim. Ficam duas linhas no `audit_log`. A latencia (criterio 5
do ticket) mede-se com o `db/desempenho_indice.py --bd-existente --filtros`, e nao aqui. Nao corras isto durante uma
instalacao, nem ao mesmo tempo que a `ficha`.

`python -m k3s_staging --root .. filtros --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, ficha, jornada, stock, valores

MEDICAO = r'''
SO_NA_FICHA = "que produtos de pl\u00e1stico tem?"
CABE = "que carregador branco tem at\u00e9 10 mil?"
CARO = "que carregador branco tem at\u00e9 2 mil?"
SEM_COR = "que pel\u00edculas brancas tem at\u00e9 10 mil?"
SEM_PRECO = "nada dentro desse pre\u00e7o"
SEM_TUDO = "nada com tudo o que pediu"


def no_indice():
    """As caracteristicas do artigo como a pesquisa as le."""
    linhas = sql("/*q:indice*/ SELECT array_to_string(caracteristicas_canon, ',') FROM idx.search_doc "
                 "WHERE tenant_id = '%s' AND product_ref = '%s';" % (TENANT, SKU))
    return linhas[0][0].split(",") if linhas else []


def perguntar(texto):
    cliente = Cliente()
    cliente.consentir("ola")
    return cliente, escrever(cliente, texto)


def medir_os_filtros():
    flags = {"agr": flags_dos_pods("KAMBA_FILTROS_DA_PESQUISA"), "idx": [flag_do_pod("idx", "KAMBA_FILTROS_DA_PESQUISA")]}
    exigir("a flag em cada Pod", all(v and set(v) == {"ligada"} for v in flags.values()),
           "os filtros nao estao ligados em todos", flags=flags)
    antes = textos_de(ficha())
    feitas = []
    try:
        feito = gravar_ficha(DETALHES)
        exigir("o dono grava", feito["desfecho"] == "gravada" and textos_de(ficha()) == DETALHES,
               "a ficha nao ficou como o dono a escreveu", desfecho=feito["desfecho"])
        # O evento chega em segundos; a volta da reindexacao, de minuto a minuto, cobre um que se perca.
        exigir("a ficha no indice", bool(esperar(lambda: "cor:branco" in no_indice(), 150)),
               "as caracteristicas nao chegaram ao indice", lidas=no_indice())
        for rotulo, texto, artigo, aviso in (("so na ficha", SO_NA_FICHA, "Carregador", ""), ("cabe no preco", CABE, "Carregador", ""),
                                             ("fora do preco", CARO, "Carregador", SEM_PRECO),
                                             ("sem a cor", SEM_COR, "Pel\u00edcula", SEM_TUDO)):
            cliente, r = perguntar(texto)
            feitas.append(cliente)
            avisos = [a for a in (SEM_PRECO, SEM_TUDO) if a in r["texto"]]
            tem = {a: a in r["texto"] + " ".join(r["opcoes"]) for a in ("Carregador", "Pel\u00edcula", "Cabo", "Auriculares")}
            exigir(rotulo, avisos == [a for a in (aviso,) if a] and [a for a in tem if tem[a]] == [artigo],
                   "o artigo ou o aviso nao e o esperado", reply_id=r["id"], avisos=len(avisos), artigos=sum(tem.values()))
    finally:
        with a_repor():
            repor_a_ficha(antes)
    exigir("nenhuma encomenda", sum(encomendas(c) for c in feitas) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("filtros: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_filtros()\n")
    partes = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + f"SKU = {ficha.SKU!r}\nDETALHES = {ascii(ficha.DETALHES)}\n"
              + ficha.MEDICAO + MEDICAO)
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
