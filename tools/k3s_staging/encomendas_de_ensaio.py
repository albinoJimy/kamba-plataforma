"""As encomendas de ensaio que ficaram `paga` antes do KAM-528, entregues como a loja as entrega no painel.

Ferramenta de `staging`, com o guiao do G2, para correr uma vez: desde o KAM-528 cada medicao entrega o que paga. Sem isto,
ao fim de sete dias cada uma dava um sinal `nao_entrega`, e a escada de risco limitava a loja de ensaio.

**So toca em quem se prova ficticio**: um contacto a quem a Graph recusou o destinatario e nunca aceitou uma mensagem. Assim
nenhum aviso destas entregas chega a um telefone, porque tambem ele e recusado. As outras ficam como estao, e contam-se: sao
de quem escreveu de um telefone verdadeiro, ou de quem ja nao se sabe.

**Nao levanta uma limitacao**, nem apaga os sinais que ja nasceram.

`python -m k3s_staging --root .. encomendas-de-ensaio --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, fecho, jornada, valores

#: Cada encomenda sao ate cinco passos, de poucos segundos cada um.
TEMPO_S = 3600

MEDICAO = r'''
def antigas():
    """`[encomenda, e de um contacto ficticio]` de cada uma paga e por entregar. Uma ficha fundida conta pela ficha que ficou,
    que e quem recebe os avisos, e as duas tem de ser ficticias."""
    recusas = ", ".join("'%s'" % c for c in ESPEC["recusas"])
    aceites = ", ".join("'%s'" % c for c in ESPEC["aceites"])
    return sql("/*q:antigas*/ WITH RECURSIVE fichas AS (SELECT o.id AS encomenda, o.criado_at, o.contact_id FROM platform.orders_mirror o "
               "WHERE o.tenant_id = '%s' AND o.estado = 'paga' AND o.entregue_at IS NULL AND o.deleted_at IS NULL "
               "UNION SELECT f.encomenda, f.criado_at, k.merged_into FROM fichas f JOIN platform.contacts k "
               "ON k.contact_id = f.contact_id WHERE k.merged_into IS NOT NULL) "
               "SELECT f.encomenda, coalesce(bool_or(m.state = 'failed' AND m.error_code::text IN (%s)) "
               "AND NOT bool_or(m.state IN (%s)), false) FROM fichas f LEFT JOIN platform.outbound_messages m "
               "ON m.contact_id = f.contact_id GROUP BY f.encomenda ORDER BY min(f.criado_at);" % (TENANT, recusas, aceites))


def fechar_as_antigas():
    vistas = antigas()
    recusas, entregues = {}, 0
    for encomenda, ficticia in vistas:
        if ficticia != "t":
            continue
        porque = entregar(encomenda)
        if porque:
            recusas[encomenda] = porque
        entregues += not porque
    emitir("as antigas entregues", not recusas, entregues=entregues, recusas=recusas,
           ficam_de_fora=len([v for v in vistas if v[1] != "t"]))
    if recusas:
        raise Falhou("%d encomenda(s) de ensaio por entregar" % len(recusas))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("encomendas-de-ensaio: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        fechar_as_antigas()\n")
    return texto.replace(conversa.ANCORA, fecho.ENTREGA + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
