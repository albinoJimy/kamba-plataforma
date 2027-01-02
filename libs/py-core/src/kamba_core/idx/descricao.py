"""A pesquisa de quem descreve o que quer, ou lhe chama outro nome (KAM-415).

Corre **depois** da pesquisa por palavras (`pesquisa.procurar`) e so lhe mexe quando a lista do
`usos_dados` percebe o pedido. Faz duas coisas:

* **acha**: junta os artigos da loja do tipo que o cliente pediu («geleira», «algo para passar a roupa»);
* **trava**: um artigo que so partilha uma palavra com a descricao deixa de sair como certo. «Para
  segurar as calças» mostrava calças.

O que sai daqui vai sempre como parecido (`so_parecidos`): mostra-se, e nunca entra sozinho no carrinho.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Final

from kamba_core.tenant_guard import tx

from . import usos
from .ajuda import _ACTIVA, _DO_TENANT
from .filtros import _DE_CONVERSA, PREFIXO_DO_TIPO, _raiz, tsquery
from .normalizacao import passo_1
from .pesquisa import LIMITE_DA_RESPOSTA, SQL_TECTO, Procura, _linha, _todas

#: Quantos artigos se leem para escolher os do tipo pedido. *Proposta*.
#: shortcut: numa loja com mais de 500 artigos a dizer a mesma palavra no nome («cabo»), um do tipo pedido
#: pode ficar de fora. Reve-se quando uma loja passar os 2 000 produtos, como o `CANDIDATOS_COM_FILTROS`.
MAXIMO_DE_ARTIGOS: Final = 500

#: Os publicados com um dos nomes procurados no nome. Primeiro os que se podem comprar e os que cumprem o
#: preco e a marca pedidos, depois os que tem mais palavras da mensagem.
SQL_DO_TIPO: Final = f"""
  SELECT v.sku, v.product_ref, v.nome, v.preco_minor, v.preco_tipo, v.lido_em, 0::real AS o_score,
         v.stock_nivel, v.media_ref,
         COALESCE(v.preco_minor <= p.maximo, p.maximo IS NULL)
           AND COALESCE(v.preco_minor >= p.minimo, p.minimo IS NULL) AS no_preco,
         COALESCE(d.fts @@ to_tsquery('idx.kamba_pt', p.pedido), true) AS com_o_pedido,
         (SELECT substr(t.tipo, length('{PREFIXO_DO_TIPO}') + 1) FROM unnest(d.caracteristicas_canon) AS t(tipo)
           WHERE starts_with(t.tipo, '{PREFIXO_DO_TIPO}') LIMIT 1) AS tipo
    FROM (SELECT %s::text AS nomes, %s::bigint AS maximo, %s::bigint AS minimo, %s::text AS pedido,
                 %s::text AS ditas) p
   CROSS JOIN idx.search_doc d
    JOIN platform.v_oferta_viva v ON v.tenant_id = d.tenant_id AND v.product_ref = d.product_ref
   WHERE d.tenant_id = {_DO_TENANT} AND d.visivel AND v.publicado AND {_ACTIVA}
     AND d.fts @@ to_tsquery('idx.kamba_pt', p.nomes)
   ORDER BY (v.stock_nivel = 'esgotado'), no_preco DESC, com_o_pedido DESC,
            COALESCE(ts_rank(d.fts, to_tsquery('idx.kamba_pt', p.ditas)), 0) DESC,
            v.preco_minor ASC NULLS LAST, v.sku
   LIMIT {MAXIMO_DE_ARTIGOS}
"""


#: So nesta transaccao. Numa loja acabada de importar, ainda sem estatisticas, o PostgreSQL cruzava as duas tabelas
#: linha a linha, e a leitura passava sempre do tecto.
SQL_SEM_CICLOS: Final = "SELECT set_config('enable_nestloop', 'off', true)"


def _nomes(tipos: Sequence[str]) -> str:
    """Os nomes destes tipos, com os plurais, na sintaxe do `to_tsquery` e presos ao nome do artigo."""
    return " | ".join(
        "(" + " & ".join("(" + " | ".join(f"'{f}':A" for f in formas) + ")" for formas in nome) + ")"
        for nome in usos.nomes_a_procurar(tipos)
    )


def _do_tipo(conexao: Any, tenant: object, leitura: usos.Leitura, procura: Procura, tecto_ms: int) -> list[Any]:
    filtros = procura.filtros
    # Numa descricao, «azul» ou «quente» pode ser da frase e nao do artigo: so a marca e que filtra.
    caracteristicas = () if leitura.descreve or filtros is None else filtros.caracteristicas
    pedido = None
    if filtros is not None:
        pedido = _todas(
            tsquery(filtros.marcas, "A"),
            *(tsquery(g, "AC") for g in caracteristicas),
            recusa=tsquery((*filtros.sem_marcas, *filtros.sem_caracteristicas), "AC"),
        )
    ditas = procura.normalizacao.q_norm.split() if procura.normalizacao else ()
    with tx(conexao, tenant) as cursor:
        cursor.execute(SQL_TECTO, (str(max(1, int(tecto_ms))),))
        cursor.execute(SQL_SEM_CICLOS)
        cursor.execute(
            SQL_DO_TIPO,
            (
                _nomes(leitura.tipos),
                filtros.max_preco_minor if filtros else None,
                filtros.min_preco_minor if filtros else None,
                pedido,
                tsquery(ditas),
            ),
        )
        lidas = list(cursor.fetchall())
    pedidos = set(leitura.tipos)
    nomes = [_linha(linha)["nome"] for linha in lidas]
    return [
        linha for linha, nome in zip(lidas, nomes, strict=True)
        if pedidos & set(_tipos_da_linha(linha)) and usos.serve(leitura, nome)
    ]


def _campo(linha: Any, nome: str, posicao: int) -> Any:
    return linha[nome] if hasattr(linha, "keys") else linha[posicao]


def _tipos_da_linha(linha: Any) -> tuple[str, ...]:
    """Pelo nome do artigo e, se a lista nao o conhecer, pelo tipo que a loja escreveu (KAM-668)."""
    return usos.tipos_do_artigo(_linha(linha)["nome"]) or usos.tipos_do_artigo(_campo(linha, "tipo", 11) or "")


def _um_de_cada(linhas: Sequence[Any], tipos: Sequence[str]) -> list[Any]:
    """A vez, um artigo de cada tipo: «algo para o calor» mostra ventoinhas e ar condicionado."""
    vistos = dict.fromkeys(tipos, 0)
    ordem = []
    for i, linha in enumerate(linhas):
        tipo = next(t for t in _tipos_da_linha(linha) if t in vistos)
        ordem.append((_campo(linha, "stock_nivel", 7) == "esgotado", vistos[tipo], i, linha))
        vistos[tipo] += 1
    return [o[3] for o in sorted(ordem, key=lambda o: o[:3])]


def _sem_c(palavra: str) -> str:
    """Pela raiz, e com as duas grafias iguais: «electrica» e «eletrica»."""
    return _raiz(palavra).replace("ct", "t")


def _falta_o_qual(leitura: usos.Leitura, procura: Procura, nomes: Sequence[str]) -> bool:
    """Se o cliente disse qual e nenhum destes artigos o traz no nome. Um filtro que se cumpriu ja o disse."""
    if leitura.qual is None:
        return False
    qual = _sem_c(leitura.qual)
    ditos = list(nomes)
    if procura.filtros is not None:
        ditos += [*procura.filtros.marcas, *(f for g in procura.filtros.caracteristicas for f in g)]
    return not any(_sem_c(p) == qual for nome in ditos for p in passo_1(nome))


def _com_cuidado(leitura: usos.Leitura, procura: Procura) -> Procura:
    """A pesquisa pelas palavras de quem falou de uma alergia ou de um acidente: nada vai como certo, e o que ele nao pode sai."""
    ficam = [i for i, (linha, _) in enumerate(procura.linhas) if usos.serve(leitura, linha["nome"])]
    return _so_estas(procura, ficam)


def _so_com_cuidado(leitura: usos.Leitura) -> bool:
    """Se nada se junta ao que a pesquisa por palavras achou, e dali so fica o que nao faz mal."""
    return leitura.cuidado or (bool(leitura.acidente) and not leitura.tipos)


def _sem_remedio_pelo_sintoma(texto: str, leitura: usos.Leitura, procura: Procura) -> Procura:
    """KAM-623. «O bebé está com tosse» achava o xarope pela palavra, e como certo. Pelo nome continua a achar-se."""
    pelo_sintoma = [usos.so_o_sintoma(texto, linha["nome"]) for linha, _ in procura.linhas]
    if not any(pelo_sintoma):
        return procura
    if leitura.crianca_doente:
        ficam = [i for i, sim in enumerate(pelo_sintoma) if not sim]
        return _so_estas(procura, ficam)
    return replace(procura, so_parecidos=True) if pelo_sintoma[0] else procura


def _so_as_que_servem(leitura: usos.Leitura, procura: Procura) -> Procura:
    ficam = [i for i, (linha, _) in enumerate(procura.linhas) if usos.serve(leitura, linha["nome"])]
    if len(ficam) == len(procura.linhas):
        return procura
    # Saiu a primeira: a que fica a frente era a segunda escolha, e nao vai como certa.
    return replace(_so_estas(procura, ficam), so_parecidos=bool(ficam) and (procura.so_parecidos or ficam[0] != 0))


def _so_estas(procura: Procura, ficam: Sequence[int]) -> Procura:
    return replace(
        procura,
        linhas=tuple(procura.linhas[i] for i in ficam),
        no_fim=tuple(procura.no_fim[i] for i in ficam) if procura.no_fim else (),
        so_parecidos=bool(ficam),
    )


def sem_leitura(texto: str, procura: Procura) -> Procura:
    """A `procura` quando a leitura da base nao chegou a tempo: a trava nao precisa dela.

    «Para segurar as calças» continua a nao dar calças como certas.
    """
    leitura = usos.ler(texto)
    procura = _sem_remedio_pelo_sintoma(texto, leitura, procura)
    if _so_com_cuidado(leitura) or leitura.acidente:
        return _com_cuidado(leitura, procura)
    if leitura.boca:
        procura = _so_as_que_servem(leitura, procura)
    return replace(procura, so_parecidos=True) if procura.linhas and leitura.descreve else procura


def _acrescentar(escolhidas: Sequence[Any], procura: Procura, tipos_achados: Sequence[set[str]], leitura: usos.Leitura) -> tuple:
    """Os do tipo, com os que a pesquisa por palavras achou e a lista nao conhece.

    Vai a frente um que traz no nome duas palavras do pedido («Vela de aniversario»); os outros vao atras, ate dois.
    """
    ja = {_linha(l)["sku"] for l in escolhidas}
    ditas = {_sem_c(p) for p in procura.normalizacao.q_norm.split()} if procura.normalizacao else set()
    frente, atras = [], []
    for (linha, _), tipos in zip(procura.linhas, tipos_achados, strict=True):
        if linha["sku"] in ja or tipos - set(leitura.tipos) or not usos.serve(leitura, linha["nome"]):
            continue
        em_comum = ditas & {_sem_c(p) for p in passo_1(linha["nome"]) if len(p) > 2}
        (frente if len(em_comum) > 1 else atras).append(linha)
    return (*frente, *(_linha(l) for l in escolhidas), *atras[:2])


def _e_o_nome(procura: Procura) -> bool:
    """O pedido e o nome inteiro do primeiro artigo, e nada mais.

    «Mala para portátil» le-se como para que serve uma coisa, e e como a loja lhe chama.
    """
    def ditas(texto: str) -> set[str]:
        return {_raiz(p) for p in passo_1(texto) if p not in _DE_CONVERSA}

    pedidas = ditas(procura.normalizacao.q_norm) if procura.normalizacao else set()
    return len(pedidas) > 1 and pedidas == ditas(procura.linhas[0][0]["nome"])


def completar(
    conexao: Any,
    tenant: object,
    texto: str,
    procura: Procura,
    *,
    tecto_ms: int,
    limite: int = LIMITE_DA_RESPOSTA,
) -> Procura:
    """A `procura` do mesmo `texto`, com o que a descricao acha e sem o que ela desmente."""
    leitura = usos.ler(texto)
    procura = _sem_remedio_pelo_sintoma(texto, leitura, procura)
    if _so_com_cuidado(leitura):
        return _com_cuidado(leitura, procura)
    if leitura.acidente or leitura.boca:
        procura = _so_as_que_servem(leitura, procura)
    if not leitura.tipos and not leitura.descreve:
        return procura
    tipos_achados = [set(usos.tipos_do_artigo(linha["nome"])) for linha, _ in procura.linhas]
    pedidos = set(leitura.tipos)
    certa = bool(procura.linhas) and not procura.so_parecidos
    if certa and procura.do_tipo:
        return procura  # a palavra e da propria loja: a nossa lista nao a desmente
    if certa and _e_o_nome(procura):
        return procura
    # «Oleo de dendem»: um artigo que a lista nao conhece nao e o certo se a loja tiver um que ela conhece.
    do_nome = not leitura.descreve and (
        bool(tipos_achados and tipos_achados[0] & pedidos) or not any(t & pedidos for t in tipos_achados)
    )
    if certa and do_nome and (not tipos_achados[0] or tipos_achados[0] & pedidos):
        # O cliente disse o nome, e a loja chama-lhe o mesmo. Falta ver se e **aquele**: «feijao preto»
        # numa loja que so tem catarino mostra-se, e nao vai ao carrinho.
        do_tipo = [l["nome"] for (l, _), t in zip(procura.linhas, tipos_achados, strict=True) if t & pedidos]
        if tipos_achados[0] and _falta_o_qual(leitura, procura, do_tipo):
            return replace(procura, so_parecidos=True, largados=("produto",))
        return procura
    lidas = _do_tipo(conexao, tenant, leitura, procura, tecto_ms) if pedidos else []
    if lidas:
        cumprem = [l for l in lidas if _campo(l, "no_preco", 9) and _campo(l, "com_o_pedido", 10)]
        largados: tuple[str, ...] = ()
        if not cumprem:
            largados = ("preco",) if any(_campo(l, "com_o_pedido", 10) for l in lidas) else ("marca",)
        if not largados and _falta_o_qual(leitura, procura, [_linha(l)["nome"] for l in lidas]):
            largados = ("produto",)
        # shortcut: so uma pagina, sem «ver mais». Reve-se se as lojas tiverem muitos artigos do mesmo tipo.
        escolhidas = _um_de_cada(cumprem or lidas, leitura.tipos)
        mostradas = _acrescentar(escolhidas, procura, tipos_achados, leitura)[:limite] if leitura.descreve or len(pedidos) > 1 else tuple(
            map(_linha, escolhidas[:limite]))
        return replace(
            procura,
            linhas=tuple((l, 0.0) for l in mostradas),
            no_fim=(False,) * len(mostradas),
            ha_mais=False,
            proximo_cursor=None,
            largados=largados,
            casam=True,
            so_parecidos=True,
            descrito=True,
        )
    if not procura.linhas:
        return procura
    if pedidos:
        # Sabe-se o que ele quer, e que a loja nao o tem. Um artigo que a lista nao conhece pode ser, e um
        # que traz o nome pedido («manteiga» e «Manteiga de amendoim») e parecido. O resto e outra coisa.
        ficam = [
            i for i, (linha, _) in enumerate(procura.linhas)
            if usos.serve(leitura, linha["nome"])
            and not (leitura.descreve and usos.so_um_verbo(texto, linha["nome"]))
            and (not tipos_achados[i] or (not leitura.descreve and usos.diz_o_nome(leitura.tipos, linha["nome"])))
        ]
        if len(ficam) < len(tipos_achados):
            ficam = ficam[:limite]
            procura = replace(
                procura,
                linhas=tuple(procura.linhas[i] for i in ficam),
                no_fim=tuple(procura.no_fim[i] for i in ficam) if procura.no_fim else (),
                ha_mais=False,
                proximo_cursor=None,
            )
    return replace(
        procura, so_parecidos=True, largados=tuple(dict.fromkeys((*procura.largados, "produto")))
    )


__all__ = ["completar"]
