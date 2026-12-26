"""A releitura dos conteudos em `staging` (KAM-499): a tarefa le sozinha o que falta, com o classificador verdadeiro.

Ferramenta de medicao, nao gate: reusa o guiao do G2. Escreve na loja de ensaio dois produtos **pausados**, que nenhum
cliente ve nem encomenda, com fichas que nunca ninguem leu, e espera pela volta do `CronJob`.

1. a ficha normal le-se: ha uma decisao `permitida`, e continua a mostrar-se;
2. a que fala de vinho cala-se, pelas regras;
3. o classificador custou alguma coisa: ha uma linha nova do papel `screening`, com custo;
4. o `onboarding-lote` serve as tres metricas dos alertas, com um numero cada uma.

**Demora ate vinte e cinco minutos**, a volta seguinte da tarefa. No fim arquiva os dois
produtos. Ficam as decisoes e a linha de custo, que a base nao deixa apagar.

`python -m k3s_staging --root .. releitura --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import ambiente, aplicar, conversa, jornada, valores

MEDICAO = r'''
# Uma volta de quinze em quinze minutos, os dez que ela pode durar, e o Pod a nascer.
ESPERA_DA_VOLTA = 1500
NORMAL, PROIBIDO = ["stg-releitura-%s-%s" % (TRACO, x) for x in "ab"]
SKUS = "'%s', '%s'" % (NORMAL, PROIBIDO)


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def semear():
    for sku, texto in ((NORMAL, "Camisola de malha azul, corte largo."), (PROIBIDO, "Combina com vinho tinto.")):
        sql("/*q:semear*/ INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, descricao, "
            "ficha_origem) VALUES ('%s', '%s', 'Camisola de ensaio', 'fixo', 100000, 'pausado', '%s', 'dono');" % (TENANT, sku, texto))


def fichas():
    """O que ha decidido: sku -> (decisao, calada)."""
    return {l[0]: (l[1], l[2]) for l in sql(
        "/*q:fichas*/ SELECT o.sku, d.decisao, CASE WHEN o.ficha_recusada_at IS NULL THEN 'nao' ELSE 'sim' END "
        "FROM platform.offer_terms o JOIN platform.screening_decision d ON d.tenant_id = o.tenant_id "
        "AND d.sujeito_tipo = 'produto' AND d.sujeito_ref = o.sku WHERE o.tenant_id = '%s' AND o.sku IN (%s);" % (TENANT, SKUS))}


def metricas():
    """Nome -> valor. Nao se exige zero: ha outras lojas, e a leitura e de cinco em cinco minutos."""
    codigo = ("fetch('http://127.0.0.1:' + (process.env.LOTE_PORT || '3014') + '/metrics').then(r => r.text())"
              ".then(t => console.log((t.match(/^screening_(por_ler_age_seconds|gasto_usd|ilegiveis) .+$/mg) || []).join('\\n')))")
    return {l.split()[0]: float(l.split()[1]) for l in no_pod("onboarding-lote", codigo, "").stdout.splitlines() if l}


def devagar(ler):
    """De dez em dez segundos: cada leitura abre um processo no no."""
    time.sleep(10)
    return ler()


def medir_a_releitura():
    desde = um("/*q:agora*/ SELECT now();")
    try:
        semear()
        inicio = time.monotonic()
        esperar(lambda: len(devagar(fichas)) == 2, ESPERA_DA_VOLTA)
        lidas = fichas()
        exigir("a normal le-se e mostra-se", lidas.get(NORMAL) == ("permitida", "nao"),
               "ninguem a leu, ou calou-se: ve o registo do CronJob reanalise-do-screening", visto=lidas.get(NORMAL),
               espera_s=round(time.monotonic() - inicio))
        exigir("a que fala de vinho cala-se", lidas.get(PROIBIDO, ("", ""))[1] == "sim", "continua a mostrar-se",
               visto=lidas.get(PROIBIDO))
        gasto = sql("/*q:gasto*/ SELECT count(*), coalesce(sum(custo_usd), 0), coalesce(max(tokens_in), 0) FROM dat.llm_call_log "
                    "WHERE tenant_id = '%s' AND papel = 'screening' AND resultado = 'ok' AND ts > '%s';" % (TENANT, desde))[0]
        exigir("o classificador verdadeiro respondeu", int(gasto[0]) >= 1 and float(gasto[1]) > 0,
               "nao ha chamada com custo", chamadas=gasto[0], custo_usd=gasto[1], tokens_in=gasto[2])
        medidas = metricas()
        exigir("as tres metricas dos alertas", len(medidas) == 3, "falta alguma ao onboarding-lote", **medidas)
    finally:
        with a_repor():
            sql("/*q:arquivar*/ UPDATE platform.offer_terms SET estado = 'arquivado', atualizado_at = clock_timestamp() "
                "WHERE tenant_id = '%s' AND sku IN (%s);" % (TENANT, SKUS))
            emitir("reposicao", True, skus=[NORMAL, PROIBIDO])
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("releitura: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_releitura()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    if "staging" in ambiente.RELEITURA_PARADA_EM:
        raise aplicar.Recusado("releitura: a tarefa esta parada em staging (RELEITURA_PARADA_EM), e a medicao esperava em vao")
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO + 1900)
