"""A visita de duas pessoas a uma loja, e o nivel que so ela abre, em `staging` (KAM-677).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o pedido ao COM da `stock`. Sem cliente nenhum.

1. sem visita, a vista do painel diz que falta, e a base recusa o nivel 2 a loja;
2. uma pessoa regista-a, e nada muda; a mesma pessoa nao a confirma; outra confirma, e a vista muda;
3. com ela, a base aceita o nivel 2;
4. uma so pessoa nao a anula; com a segunda, **a varredura do `onboarding-lote` que esta instalado** baixa a loja ao nivel 1.

**Limites.** As decisoes sao as funcoes da base que a consola chama, com duas pessoas inventadas, e nao a consola. As 20 vendas nao
se fazem aqui, porque cada uma so conta 14 dias depois: a subida escreve-se como o recalculo a escreve, e a conta das vendas
prova-se em `packages/core-ts/tests_bd/confianca.bd.test.ts`. A pagina do painel nao se abre: le-se a resposta do COM.

**O que muda em `staging`.** A loja de ensaio volta ao nivel, ao tecto e ao limite que tinha. Fica uma visita anulada, ou por
confirmar e desistida se parar a meio, e as linhas do registo. O `desde` do nivel passa a ser o da medicao: as vendas contam-se dai.
**Se o processo morrer sem repor**, a loja pode ficar no nivel 2 com a visita ficticia a valer: corra outra vez, que comeca por a anular,
e reponha o nivel a mao.

`python -m k3s_staging --root .. visita-a-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

TEMPO_S = 600

MEDICAO = r'''
ANA, RUI = "medicao-677-a", "medicao-677-b"
CAMPOS = "nivel, tecto_pedido_minor, por_entregar_max_minor, motivo, actor, versao_config"


def na_consola(chamada):
    """O que a funcao responde."""
    return um("/*q:consola*/ SELECT platform.%s;" % chamada)


def a_visita():
    return no_com("/internal/channel-view")["visita"]


def o_nivel():
    linhas = sql("/*q:nivel*/ SELECT nivel, motivo FROM platform.trust_level WHERE tenant_id = '%s';" % TENANT)
    return linhas[0] if linhas else None


def por_no_nivel(nivel, motivo="historico_independente"):
    """Como o recalculo o escreve. Diz `escreveu` ou `recusou`, que e a resposta da guarda da base."""
    return um("/*q:subir*/ DO $$ BEGIN UPDATE platform.trust_level SET nivel = %d, motivo = '%s' WHERE tenant_id = '%s'; "
              "PERFORM set_config('app.dito', 'escreveu', false); EXCEPTION WHEN check_violation THEN "
              "PERFORM set_config('app.dito', 'recusou', false); END $$; SELECT current_setting('app.dito');" % (nivel, motivo, TENANT))


def a_visita_viva():
    linhas = sql("/*q:viva*/ SELECT visit_id, estado, registada_por FROM platform.store_visit WHERE tenant_id = '%s' "
                 "AND estado IN ('registada', 'confirmada');" % TENANT)
    return linhas[0] if linhas else None


def esperar_pela_varredura():
    """Corre a cada minuto no `onboarding-lote`; aqui ninguem lhe da a volta."""
    esperar(lambda: o_nivel()[0] != "2", 300)


def anular(quem):
    return na_consola("visita_anular('%s', 'medicao do KAM-677', '%s')" % (a_visita_viva()[0], quem))


def duas_pessoas_e_o_nivel():
    exigir("sem visita, o painel di-lo", a_visita() == "falta", "a vista nao diz que falta")
    exigir("a loja no nivel 1", por_no_nivel(1) == "escreveu", "a base recusou o nivel 1")
    exigir("sem visita, a base recusa o nivel 2", por_no_nivel(2) == "recusou", "a loja subiu sem visita")
    dito = na_consola("visita_registar('%s', (now() AT TIME ZONE 'Africa/Luanda')::date, 'Morada ficticia da medicao', "
                      "'loja ficticia, para medir', '%s')" % (TENANT, ANA))
    exigir("uma pessoa regista", dito == "visita_registada", "nao ficou", desfecho=dito)
    visita = a_visita_viva()[0]
    confirmar = "visita_confirmar('%s', 'medicao do KAM-677', '%%s')" % visita
    dito = na_consola(confirmar % ANA)
    exigir("a mesma pessoa nao confirma", dito == "visita_mesma_pessoa", "confirmou", desfecho=dito)
    exigir("por confirmar nao conta", a_visita() == "registada" and por_no_nivel(2) == "recusou", "ja contava", visita=visita)
    dito = na_consola(confirmar % RUI)
    exigir("outra confirma", dito == "visita_confirmada", "nao ficou", desfecho=dito)
    exigir("confirmada, o painel di-lo", a_visita() == "confirmada", "a vista continua a dizer que falta")
    exigir("com a visita, a base aceita o nivel 2", por_no_nivel(2) == "escreveu", "recusou com a visita confirmada")
    dito = anular(ANA)
    exigir("uma pessoa nao a anula", dito == "visita_falta_outra" and a_visita() == "confirmada", "deixou de valer com uma", desfecho=dito)
    dito = anular(RUI)
    exigir("duas anulam-na", dito == "visita_anulada" and a_visita() == "falta", "continua a valer", desfecho=dito)
    desde = time.monotonic()
    esperar_pela_varredura()
    exigir("a varredura baixa a loja ao nivel 1", o_nivel() == ["1", "recalibracao"], "continua no 2, ou desceu por outra razao",
           nivel=o_nivel(), segundos=round(time.monotonic() - desde))


def fechar_a_daqui():
    """Uma que ficou a meio. So as da medicao: a de uma pessoa verdadeira nao se toca."""
    for quem in (ANA, RUI):
        viva = a_visita_viva()
        if viva and viva[2] == ANA:
            anular(quem)
    viva = a_visita_viva()
    if viva and viva[2] == ANA:
        emitir("nenhuma visita daqui a valer", False, visita=viva[0])
        raise Falhou("ficou uma visita ficticia viva: anule-a na consola, com duas pessoas")


def medir_a_visita():
    fechar_a_daqui()
    exigir("a loja nao tem visita", a_visita_viva() is None, "inconclusivo: ha uma visita viva nesta loja, e esta medicao anulava-a")
    antes = sql("/*q:antes*/ SELECT nivel, tecto_pedido_minor, coalesce(por_entregar_max_minor::text, 'NULL'), motivo, actor, versao_config "
                "FROM platform.trust_level WHERE tenant_id = '%s';" % TENANT)
    exigir("a loja tem nivel, e nao e o 2", bool(antes) and antes[0][0] in ("0", "1"), "inconclusivo: sem nivel, ou ja no 2")
    try:
        duas_pessoas_e_o_nivel()
    finally:
        # O que falhar num nao deixa o outro por repor.
        with a_repor():
            try:
                fechar_a_daqui()
            finally:
                with a_repor():
                    sql("/*q:repor*/ UPDATE platform.trust_level SET (%s) = (%s, %s, %s, '%s', '%s', '%s') WHERE tenant_id = '%s';"
                        % ((CAMPOS,) + tuple(antes[0]) + (TENANT,)))
                    exigir("o nivel de antes", o_nivel() == [antes[0][0], antes[0][3]], "a loja nao voltou ao nivel que tinha", nivel=o_nivel())
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("visita-a-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_visita()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
