"""As encomendas de ensaio que ficaram `paga` antes do KAM-528, entregues como a loja as entrega no painel.

Antes disso recusa os pagamentos de ensaio que ficaram a espera da loja, pelo dono ficticio.

Ferramenta de `staging`, com o guiao do G2, para correr uma vez: desde o KAM-528 cada medicao entrega o que paga. Sem isto,
ao fim de sete dias cada uma dava um sinal `nao_entrega`, e a escada de risco limitava a loja de ensaio.

**So toca em quem se prova ficticio**: um contacto a quem a Graph so respondeu que o destinatario nao existe, e nunca
aceitou uma mensagem. Assim nenhum aviso destas entregas chega a um telefone, porque tambem ele e recusado. As outras ficam como estao, e contam-se: sao
de quem escreveu de um telefone verdadeiro, ou de quem ja nao se sabe.

**Nao levanta uma limitacao**, nem apaga os sinais que ja nasceram.

`python -m k3s_staging --root .. encomendas-de-ensaio --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, fecho, jornada, valores

#: Cada encomenda sao quatro ou cinco passos, de segundos. Mais do que isto passava do prazo da reserva; o que faltar fica para outra corrida.
TEMPO_S = 2400

MEDICAO = r'''
#: O que a Graph responde a um BSUID inventado (`bsuid_sintetico`). As outras recusas tambem as da a um telefone verdadeiro:
#: um que esta fora da lista de teste (131030) pode entrar nela amanha, e ouvia os avisos.
RECUSA_DO_FICTICIO = 100


def com_ficticia(rotulo, quais):
    """`[encomenda, e ficticia]` de cada uma que cumpre `quais`. A ficha que encomendou e as que a receberam numa fusao, que
    sao quem ouve os avisos, tem de ser todas ficticias: so recusas do BSUID que a Meta nunca atribui, e mais nada."""
    return [[l[0], l[1] in ("t", True)] for l in sql(
        "/*q:%s*/ WITH RECURSIVE fichas AS (SELECT o.id AS encomenda, o.criado_at, o.contact_id FROM platform.orders_mirror o "
        "WHERE o.tenant_id = '%s' AND o.deleted_at IS NULL AND %s "
        "UNION SELECT f.encomenda, f.criado_at, k.merged_into FROM fichas f JOIN platform.contacts k "
        "ON k.contact_id = f.contact_id WHERE k.merged_into IS NOT NULL) "
        "SELECT f.encomenda, bool_and(coalesce((SELECT bool_or(m.error_code = %d) "
        "AND NOT bool_or(m.state IN (%s) OR m.error_code <> %d) FROM platform.outbound_messages m "
        "WHERE m.contact_id = f.contact_id), false)) FROM fichas f GROUP BY f.encomenda ORDER BY min(f.criado_at);"
        % (rotulo, TENANT, quais, RECUSA_DO_FICTICIO, ", ".join("'%s'" % a for a in ESPEC["aceites"]), RECUSA_DO_FICTICIO))]


def antigas():
    return com_ficticia("antigas", "o.estado = 'paga' AND o.entregue_at IS NULL")


#: O que espera so pela loja. O que a KAMBA reteve fica: decide-o uma pessoa, pela consola dela.
POR_CONFIRMAR = ("c.provider = 'manual' AND c.estado = 'pendente_confirmacao' AND (SELECT m.decisao FROM "
                 "platform.manual_confirmations m WHERE m.charge_id = c.id ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) "
                 "IS DISTINCT FROM 'retem'")


def por_confirmar():
    return com_ficticia("por_confirmar", "EXISTS (SELECT 1 FROM platform.payment_charges c WHERE c.tenant_id = o.tenant_id "
                        "AND c.order_id = o.id AND %s)" % POR_CONFIRMAR)


def recusar_as_antigas():
    """Um pagamento ficticio por confirmar chega ao dono verdadeiro quando ele escreve, e muda a resposta que a
    `resposta-no-painel` espera. Recusa-o o dono ficticio, como o `recusar_o_que_espera` faz ao de cada medicao."""
    vistas = por_confirmar()
    feitas = {}
    for encomenda in [v[0] for v in vistas if v[1]]:
        feitas[encomenda] = [l[0] for l in sql(
            "/*q:recusar_a_antiga*/ SET app.tenant_id = '%s'; SELECT n.recusada FROM platform.payment_charges c "
            "JOIN platform.payment_confirmers p ON p.tenant_id = c.tenant_id AND p.papel = 'dono' AND p.ativo "
            "CROSS JOIN LATERAL platform.pagamento_manual_recusar(c.id, p.contact_id, 'medicao-528-' || c.id) n "
            "WHERE c.tenant_id = '%s' AND c.order_id = '%s' AND %s;" % (TENANT, TENANT, encomenda, POR_CONFIRMAR))]
    certas = [e for e, r in feitas.items() if r and all(x in ("t", True) for x in r)]
    emitir("as antigas por confirmar recusadas", len(certas) == len(feitas), recusadas=len(certas),
           ficam_de_fora=len([v for v in vistas if not v[1]]))
    if len(certas) != len(feitas):
        raise Falhou("%d pagamento(s) de ensaio por recusar" % (len(feitas) - len(certas)))


def fechar_as_antigas():
    vistas = antigas()
    recusas, entregues = {}, 0
    for encomenda, ficticia in vistas:
        if not ficticia:
            continue
        porque = entregar(encomenda)
        if porque:
            recusas[encomenda] = porque
        entregues += not porque
    emitir("as antigas entregues", not recusas, entregues=entregues, recusas=recusas,
           ficam_de_fora=len([v for v in vistas if not v[1]]))
    if recusas:
        raise Falhou("%d encomenda(s) de ensaio por entregar" % len(recusas))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("encomendas-de-ensaio: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        recusar_as_antigas()\n        fechar_as_antigas()\n")
    return texto.replace(conversa.ANCORA, fecho.ENTREGA + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
