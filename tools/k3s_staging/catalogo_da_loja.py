"""O catalogo que uma loja nova carrega por ficheiro conta para ela se activar, em `staging` (KAM-549).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Nasce uma loja ficticia em
`aguarda_catalogo`, e depois:

1. o dono carrega um ficheiro com cinco produtos, e mais um sem categoria, sem os por a venda: o COM diz o que falta a cada um;
2. o `onboarding-lote` instalado conta zero, e a loja nao avanca;
3. o dono carrega o mesmo ficheiro e manda po-los a venda: sem os nomes aprovados nenhum fica publicado. Aprovados, manda outra
   vez, e ficam os cinco; o sem categoria nao;
4. o lote conta `elegiveis:5/5`, sem nenhuma fotografia, e a loja passa a `aguarda_teste`.

**O que e simulado.** A aprovacao dos nomes, escrita na base com o conteudo que o COM pediu para ler. Uma loja sem destino
autorizado nao manda nada a nenhum modelo, e dar-lhe um para medir era abrir uma excepcao de seguranca. A leitura pelo modelo mede-se
na loja de ensaio (`releitura`, `variantes`).

**Limites.** O ficheiro entra pela chamada que a pagina do painel faz ao COM: a pagina nao se abre, e as palavras que ela mostra
estao em `painel_stock.test.ts`. O registo nasce pela base, sem documentos nem numero, e por isso nada se manda ao dono.

**O que muda em `staging`.** Cada corrida deixa uma loja `Medicao KAM-549` com o registo `cancelado` e os seis produtos
arquivados: a auditoria e as decisoes sobre os nomes nao se apagam. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. catalogo-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, fecho, jornada, valores

MEDICAO = r'''
import base64

LOJA_549 = "Medicao KAM-549"
CORES = ("azul", "verde", "preta", "branca", "cinzenta")
#: O lote passa de minuto a minuto; quatro voltas (*proposta*).
ESPERA_DO_LOTE = 240
ESPERA_DO_FICHEIRO = 120


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def nascer():
    """O registo no passo do catalogo, com a loja por abrir e a categoria aprovada. `(registo, loja)`."""
    marca = "medicao-549-" + TRACO
    return sql("""/*q:nascer*/ WITH c AS (
        INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('aguarda_catalogo', 'convite', '%(l)s', 'moda', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'),
                sha256('t%(m)s')) RETURNING id, tenant_id),
      t AS (INSERT INTO platform.tenants (id, tipo, nome, estado) SELECT tenant_id, 'pme', '%(l)s', 'onboarding' FROM c RETURNING id),
      d AS (INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
            SELECT id, 'categoria', 'moda', 'permitida', '{}', '1.0.0+m.2', 'regra', sha256('moda') FROM t RETURNING tenant_id)
      SELECT c.id, d.tenant_id FROM c, d;""" % {"l": LOJA_549, "m": marca})[0]


def no_com_da_loja(loja, rota, **corpo):
    corpo.update(actor={"kind": "dono", "id": "medicao-KAM-549"}, trace_id="medicao-" + TRACO)
    feito = no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": loja, "corpo": corpo}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)
    if r["http"] != 200:
        raise Falhou("o COM recusou %s (HTTP %s)" % (rota, r["http"]))
    return r["corpo"].get("valor")


def carregar(loja, publicar):
    """O ficheiro, como a pagina o manda. Devolve o relatorio dele, ja acabado."""
    linhas = ["sku;nome;categoria;preco_tipo;preco_kz;stock"]
    linhas += ["MED-%d;Camisola de malha %s;moda;fixo;9000;4" % (i, cor) for i, cor in enumerate(CORES, 1)]
    linhas.append("MED-6;Camisola de malha amarela;;fixo;9000;4")
    aceite = no_com_da_loja(loja, "/internal/import-catalog", publicar=publicar, confirmar_variacao=False, repetir=publicar,
                            preco_maximo_minor="10000000000", conteudo_base64=base64.b64encode("\n".join(linhas).encode()).decode())
    exigir("o ficheiro entra", aceite["resultado"] == "aceite", "o COM nao o aceitou", resultado=aceite["resultado"])
    esperar(lambda: no_com_da_loja(loja, "/internal/get-import")["estado"] == "concluida", ESPERA_DO_FICHEIRO)
    r = no_com_da_loja(loja, "/internal/get-import")
    exigir("o ficheiro acaba", r["estado"] == "concluida" and not r["recusadas"], "ficou a meio, ou recusou linhas",
           estado=r["estado"], recusadas=r["recusadas"])
    return r


def aprovar_os_nomes(loja):
    """O que a leitura dos nomes escreveria, sobre o mesmo conteudo. Devolve quantos."""
    return int(um("/*q:aprovar_os_nomes*/ WITH d AS (INSERT INTO platform.screening_decision (tenant_id, sujeito_tipo, sujeito_ref, decisao, "
                  "regras, versao_politica, origem, conteudo_sha256) SELECT DISTINCT tenant_id, sujeito_tipo, sujeito_ref, 'permitida', "
                  "'{medicao-549}'::text[], versao_politica, 'humano', conteudo_sha256 FROM platform.screening_decision "
                  "WHERE tenant_id = '%s' AND sujeito_tipo = 'produto' RETURNING 1) SELECT count(*) FROM d;" % loja))


def o_que_falta(loja):
    """`{sku: [estado, o que falta para vender]}`, como a lista do painel o le."""
    return {o["sku"]: [o["estado"], o.get("faltaParaVender")] for o in no_com_da_loja(loja, "/internal/list-offers")["itens"]}


def no_registo(caso):
    """`[fase, evidencia do gate, ok]`."""
    return sql("/*q:no_registo*/ SELECT c.fase, coalesce(g.evidencia_ref, ''), coalesce(g.ok::text, '') FROM platform.onboarding_case c "
               "LEFT JOIN platform.onboarding_gate g ON g.onboarding_id = c.id AND g.gate = 'catalogo_minimo' WHERE c.id = '%s';" % caso)[0]


def arrumar():
    """As lojas desta medicao, tambem as de uma corrida morta, ficam sem nada a venda e fora das voltas do lote."""
    sql("/*q:arrumar*/ BEGIN; UPDATE platform.offer_terms SET estado = 'arquivado' WHERE estado <> 'arquivado' AND tenant_id IN "
        "(SELECT id FROM platform.tenants WHERE nome = '%s'); UPDATE platform.onboarding_case SET fase = 'cancelado' "
        "WHERE nome_negocio = '%s' AND fase <> 'cancelado'; COMMIT;" % (LOJA_549, LOJA_549))


def medir_o_catalogo():
    arrumar()
    try:
        caso, loja = nascer()
        cinco = ["MED-%d" % i for i in range(1, len(CORES) + 1)]
        carregar(loja, publicar=False)
        visto = o_que_falta(loja)
        esperado = dict({s: ["rascunho", "por_publicar"] for s in cinco}, **{"MED-6": ["rascunho", "sem_categoria"]})
        exigir("antes de vender, diz-se o que falta a cada um", visto == esperado, "a lista diz outra coisa", visto=visto)
        esperar(lambda: no_registo(caso)[1] != "", ESPERA_DO_LOTE)
        visto = no_registo(caso)
        exigir("por por a venda nao contam", visto == ["aguarda_catalogo", "elegiveis:0/5", "false"], "o lote contou outra coisa", visto=visto)

        carregar(loja, publicar=True)
        visto = o_que_falta(loja)
        exigir("sem o nome aprovado nao se vende", {v[0] for v in visto.values()} == {"rascunho"}, "publicou-se um nome por ler", visto=visto)
        lidos = aprovar_os_nomes(loja)
        exigir("os nomes ficam aprovados", lidos == len(visto), "o COM nao pediu a leitura de todos", lidos=lidos)
        carregar(loja, publicar=True)
        visto = o_que_falta(loja)
        exigir("os cinco ficam a venda", all(visto[s][0] == "publicado" for s in cinco) and visto["MED-6"] == ["rascunho", "sem_categoria"],
               "com o nome aprovado, nao se publicaram", visto=visto)
        esperar(lambda: no_registo(caso)[0] == "aguarda_teste", ESPERA_DO_LOTE)
        visto = no_registo(caso)
        fotografias = um("/*q:fotografias*/ SELECT count(*) FROM platform.catalog_ingestions WHERE tenant_id = '%s';" % loja)
        exigir("a loja passa ao teste do dono", visto == ["aguarda_teste", "elegiveis:5/5", "true"] and fotografias == "0",
               "a volta instalada nao a passou", visto=visto, fotografias=fotografias)
    finally:
        with a_repor():
            arrumar()
    ficou = sql("/*q:ficou*/ SELECT (SELECT count(*) FROM platform.offer_terms o JOIN platform.tenants t ON t.id = o.tenant_id "
                "WHERE t.nome = '%s' AND o.estado <> 'arquivado'), (SELECT count(*) FROM platform.onboarding_case "
                "WHERE nome_negocio = '%s' AND fase <> 'cancelado');" % (LOJA_549, LOJA_549))[0]
    exigir("nada fica a venda", ficou == ["0", "0"], "ficou uma loja ficticia por arrumar", ficou=ficou)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("catalogo-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_catalogo()\n")
    return texto.replace(conversa.ANCORA, fecho.ENTREGA + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
