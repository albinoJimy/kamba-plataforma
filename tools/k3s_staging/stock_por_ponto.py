"""O stock por loja ou armazem na conversa, em `staging` (KAM-391): o levantamento so da as lojas com o artigo.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as mensagens da `consulta`, os pontos da `levantamento` e o meio
unico da `pagamento`. Pede a loja de ensaio com um so ponto de levantamento, que a `levantamento` deixa.

1. a flag esta ligada no COM e no painel, e a dos pontos em cada Pod do AGR;
2. o dono declara outra loja, um ponto de stock para cada uma, e reparte o `stg-carregador`: **uma** unidade livre na de
   sempre e o resto na nova. O total fica como estava;
3. dois clientes compram: recebem as duas lojas e escolhem os dois a de sempre;
4. o primeiro confirma, e a reserva sai do ponto dela;
5. o segundo confirma a mesma unidade: nao ha encomenda, ouve que ali nao ha tudo, e a lista traz so a outra loja;
6. escolhe-a, e o resumo volta com o «Confirmar»;
7. um terceiro compra: so ha uma loja com o artigo, e ja nao se pergunta;
8. no fim o artigo volta a um so total, e os pontos da medicao ficam desligados.

**O que muda em `staging`.** Fica **uma encomenda sintetica** do `stg-carregador`, com uma unidade presa, e o contacto dela,
como na `pontos-na-conversa`. Os dois pontos de stock e o de levantamento da medicao ficam desligados. **Se a reposicao
falhar**, o artigo fica repartido, e a reposicao do stock entre medicoes (`reposicao.py`) recusa-o: junta-se no painel, em
«Voltar a um so total». Nao corras isto durante uma instalacao.

**Limite.** A pagina do painel nao se abre: as chamadas sao as que ela faz ao COM. As duas confirmacoes sao seguidas e nao
simultaneas; a corrida mede-a o `db/tests_entrada/test_stock_por_ponto.py`, contra uma base real.

`python -m k3s_staging --root .. stock-por-ponto --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, levantamento, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-391"
NORTE = "Medicao 397 norte"
REPARTIDO = "stg-carregador"
STOCKS = ("Medicao 391 loja", "Medicao 391 norte")


def pontos_de_stock():
    return no_com("/internal/stock-points", sku=REPARTIDO)


def os_de_stock():
    return {p["nome"]: p for p in pontos_de_stock()["pontos"] if p["nome"] in STOCKS}


def gravar_de_stock(p, **muda):
    corpo = {"id": p["id"], "versao": p["versao"], "nome": p["nome"], "activo": p.get("activo"),
             "levantamento_ponto_id": p.get("levantamentoPontoId")}
    corpo.update(muda)
    return no_com("/internal/save-stock-point", **corpo)


def repartir(*partes):
    """Le a versao e grava, como o painel. Sem partes, volta a um so total."""
    r = no_com("/internal/split-stock", sku=REPARTIDO, versao=pontos_de_stock()["artigo"]["versao"],
               pontos=[{"id": i, "quantidade": q} for i, q in partes])
    if r["desfecho"] != "gravada":
        raise Falhou("a reparticao nao se gravou: " + r["desfecho"])
    return r["artigo"]


def juntar_e_desligar():
    """O artigo num so total, e os pontos da medicao desligados, mesmo quando ela falha a meio."""
    try:
        if pontos_de_stock()["artigo"]["pontos"]:
            repartir()
        for p in os_de_stock().values():
            if p["activo"]:
                gravar_de_stock(p, activo=False)
    finally:
        ficou = pontos_de_stock()
        ligados = sorted(p["nome"] for p in ficou["pontos"] if p["activo"] and p["nome"] in STOCKS)
        limpo = not ligados and not ficou["artigo"]["pontos"]
        emitir("o stock num so total", limpo, ligados=ligados, pontos=len(ficou["artigo"]["pontos"]))
        if not limpo:
            POR_REPOR.append("stock por ponto")
            raise Falhou("o artigo ficou repartido, ou um ponto de stock ligado")


def declarar_e_repartir(loja):
    p = os_nossos().get(NORTE, {"id": None, "versao": 0, "nome": NORTE})
    gravar_ponto(dict(p, endereco=ENDERECOS[NORTE], horario=HORARIO, activo=True))
    norte = os_nossos()[NORTE]
    velhos = os_de_stock()
    aqui, la = [gravar_de_stock(velhos.get(nome, {"id": None, "versao": 0, "nome": nome}), activo=True,
                                levantamento_ponto_id=onde["id"]) for nome, onde in zip(STOCKS, (loja, norte))]
    antes = pontos_de_stock()["artigo"]
    livres = (antes["quantidade"] or 0) - antes["reservada"]
    exigir("ha stock para repartir", livres >= 3 and not antes["pontos"], "o artigo ja esta repartido, ou tem menos de tres",
           livres=livres)
    # As reservas das encomendas de ensaio de antes ganham ponto na primeira vez, com espaco para todas: so depois se sabe
    # com quanto fica cada um para sobrar uma unidade na loja de sempre.
    presas = {n["id"]: n["reservada"] for n in repartir((aqui["id"], antes["quantidade"]), (la["id"], antes["reservada"]))["pontos"]}
    depois = repartir((aqui["id"], presas[aqui["id"]] + 1), (la["id"], presas[la["id"]] + livres - 1))
    exigir("o total e a soma", (depois["quantidade"], depois["reservada"]) == (antes["quantidade"], antes["reservada"]) and
           {n["id"]: n["quantidade"] - n["reservada"] for n in depois["pontos"]} == {aqui["id"]: 1, la["id"]: livres - 1},
           "o total mudou, ou os pontos nao tem o que se disse", quantidade=depois["quantidade"],
           reservada=depois["reservada"])
    return norte, aqui


def escolher(rotulo, cliente, loja, norte):
    r = pedir_o_carregador(cliente)
    exigir(rotulo, set(ids_de(r, "ponto:")) == {"ponto:" + loja["id"], "ponto:" + norte["id"]} and
           not ids_de(r, "confirm:"), "nao deu as duas lojas a escolher", reply_id=r["id"])
    r = tocar_no_id(cliente, "ponto:" + loja["id"], "list_reply")
    exigir(rotulo + ", o resumo", "Levantar em: " + loja["nome"] in r["texto"] and len(ids_de(r, "confirm:")) == 1,
           "o resumo nao leva a loja escolhida", reply_id=r["id"])
    return ids_de(r, "confirm:")[0]


def disputar(primeiro, segundo, terceiro, loja, norte, aqui):
    um_botao = escolher("o primeiro escolhe", primeiro, loja, norte)
    outro_botao = escolher("o segundo escolhe", segundo, loja, norte)
    tocar_no_id(primeiro, um_botao)
    esperar(lambda: encomendas(primeiro) == 1, 60)
    de_onde = [l[0] for l in sql(
        "/*q:de_onde*/ SELECT r.ponto_id FROM platform.stock_reservations r JOIN platform.orders_mirror o "
        "ON o.tenant_id = r.tenant_id AND o.id = r.order_id WHERE o.contact_id = '%s' AND r.estado = 'ativa';"
        % primeiro.contacto)]
    exigir("a reserva sai da loja", de_onde == [aqui["id"]], "a reserva nao saiu do ponto dessa loja", pontos=de_onde)

    r = tocar_no_id(segundo, outro_botao)
    exigir("a ultima unidade dali", "Nesse ponto n\u00e3o h\u00e1 tudo" in r["texto"] and encomendas(segundo) == 0 and
           ids_de(r, "ponto:") == ["ponto:" + norte["id"]], "encomendou, ou nao deu so a loja que tem o artigo",
           reply_id=r["id"], encomendas=encomendas(segundo))
    r = tocar_no_id(segundo, "ponto:" + norte["id"], "list_reply")
    exigir("a loja que o tem", "Levantar em: " + norte["nome"] in r["texto"] and len(ids_de(r, "confirm:")) == 1,
           "o resumo nao voltou com a outra loja", reply_id=r["id"])

    r = pedir_o_carregador(terceiro)
    exigir("uma so loja nao se pergunta", "Levantar em: " + norte["nome"] in r["texto"] and not ids_de(r, "ponto:") and
           len(ids_de(r, "confirm:")) == 1, "perguntou, ou deu a loja sem o artigo", reply_id=r["id"])


def medir_o_stock_por_ponto():
    flags = {s: flag_do_pod(s, "COM_PONTOS_DE_STOCK") for s in ("com", "onboarding-web")}
    do_agr = flags_dos_pods("KAMBA_PONTOS_DE_LEVANTAMENTO")
    exigir("as flags", set(flags.values()) == {"1"} and bool(do_agr) and set(do_agr) == {"ligada"},
           "falta uma flag", flags=flags, agr=do_agr)
    activos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a loja tem um ponto", len(activos) == 1, "a medicao pede um so ponto activo: corra antes a `levantamento`",
           activos=len(activos))
    numerario = definicoes_de_pagamento()[NUMERARIO]
    todos = [Cliente() for _ in range(3)]
    try:
        gravar_numerario(False)
        norte, aqui = declarar_e_repartir(activos[0])
        for c in todos:
            c.consentir("ola")
        disputar(todos[0], todos[1], todos[2], activos[0], norte, aqui)
    finally:
        with a_repor():
            try:
                juntar_e_desligar()
            finally:
                try:
                    desligar_os_pontos()
                finally:
                    try:
                        repor_o_numerario(numerario)
                    finally:
                        with a_repor():
                            # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza dos outros.
                            for c in [c for c in todos if c.contacto and encomendas(c)]:
                                clientes.remove(c)
                                emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''

#: O que a medicao usa das outras, pela ordem em que se definem. O `ACTOR` que fica e o daqui.
PECAS = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + levantamento.MEDICAO + MEDICAO


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("stock-por-ponto: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_stock_por_ponto()\n")
    return texto.replace(conversa.ANCORA, PECAS + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
