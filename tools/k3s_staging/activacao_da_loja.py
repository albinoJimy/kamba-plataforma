"""A loja de ensaio volta a ser uma loja por activar, faz o teste do dono e activa-se sozinha, em `staging` (KAM-547).

Ferramenta de medicao, nao gate: reusa o guiao do G2. A loja recua a `aguarda_teste`, com o canal `pendente` e os gates
`consentimento`, `dpa` e `e2e` por escrever, como uma loja nova. Depois:

1. sem teste aberto, um cliente escreve e nao recebe nada;
2. com o teste aberto, quem escreve «teste» recebe o aviso e, depois do «Continuar», a resposta do assistente; outro
   contacto, ao mesmo tempo, nada;
3. o `onboarding-lote` instalado ve o teste, escreve os gates, activa a loja e liga o canal, sem ninguem lhe tocar;
4. um cliente que nunca escreveu tem o aviso e a resposta.

**O que e simulado.** A confirmacao de entrega da Meta, porque ela recusa o destino ficticio; e a confirmacao do dono em
cinco artigos, porque os da loja de ensaio nasceram por outra porta. Um numero novo e uma aplicacao aprovada pela Meta
ficam por provar (KAM-102).

**O que muda em `staging`.** Durante cerca de tres minutos a loja de ensaio nao responde a mais ninguem. No fim volta ao
que era, passe ou falhe a medicao. Fica uma linha na historia dos estados da loja. Se a maquina cair a meio, a
loja fica por activar e muda: corre-se a medicao outra vez, que comeca por a repor.

`python -m k3s_staging --root .. activacao-da-loja --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
import signal

#: A entrada guarda o estado de um canal durante 60 s (`chr/contrato.ts`, `TTL_MS`).
ESPERA_DA_ENTRADA = 65
#: Quanto se espera para dizer que uma mensagem ficou sem resposta.
SILENCIO = 20
#: O lote passa de minuto a minuto; quatro voltas (*proposta*).
ESPERA_DO_LOTE = 240
MARCA = "medicao-547"
SILENCIADOS = ("consentimento", "dpa", "e2e")


def parar(sinal, _):
    """Uma ordem de parar, ou a ligacao que cai, passa pelo `finally` como outra falha."""
    raise Falhou("interrompida pelo sinal %d" % sinal)


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def estado_da_loja():
    linhas = sql("/*q:estado_da_loja*/ SELECT c.id, c.fase, t.estado, k.estado FROM platform.onboarding_case c "
                 "JOIN platform.tenants t ON t.id = c.tenant_id JOIN platform.tenant_channels k ON k.tenant_id = t.id "
                 "WHERE c.tenant_id = '%s' AND k.phone_number_id = '%s';" % (TENANT, TELEFONE_ID))
    if len(linhas) != 1:
        raise Falhou("inconclusivo: a loja de ensaio tem %d casos com este canal" % len(linhas))
    return linhas[0][0], linhas[0][1:]


def por_a_loja(caso, fase, loja, canal):
    """Pela base, porque a maquina de estados nao anda para tras: e o que so esta medicao faz."""
    sql("/*q:por_a_loja*/ BEGIN; UPDATE platform.onboarding_case SET fase = '%s' WHERE id = '%s'; "
        "UPDATE platform.tenants SET estado = '%s' WHERE id = '%s'; "
        "UPDATE platform.tenant_channels SET estado = '%s' WHERE tenant_id = '%s' AND phone_number_id = '%s'; COMMIT;"
        % (fase, caso, loja, TENANT, canal, TENANT, TELEFONE_ID))


def insistir(fazer):
    """A base que recusa uma ligacao, ou desempata duas transaccoes contra o lote, aceita segundos depois."""
    for falta in range(TENTATIVAS_DE_REPOR - 1, -1, -1):
        try:
            return fazer()
        except Falhou:
            if falta == 0:
                raise
            time.sleep(5)


def repor_a_loja(caso):
    """A loja volta a activa, e so depois sai o que a medicao juntou: sem isto a loja so ficava suja, e nao muda."""
    parada = insistir(estado_da_loja)[1] != ["activo", "ativo", "ativo"]
    if parada:
        insistir(lambda: por_a_loja(caso, "activo", "ativo", "ativo"))
    # A tentativa primeiro, que e a ordem em que o lote as tranca.
    insistir(lambda: sql(
        "/*q:repor_a_loja*/ BEGIN; DELETE FROM platform.onboarding_smoke WHERE onboarding_id = '%s'; "
        "UPDATE platform.onboarding_gate SET ok = true WHERE onboarding_id = '%s'; "
        "DELETE FROM platform.catalog_ingestions WHERE tenant_id = '%s' AND confirmado_por = '%s'; COMMIT;"
        % (caso, caso, TENANT, MARCA)))
    if parada:
        time.sleep(ESPERA_DA_ENTRADA)
    exigir("a loja reposta", estado_da_loja()[1] == ["activo", "ativo", "ativo"], "a loja de ensaio ficou por activar")


def confirmar_artigos():
    """A confirmacao do dono em cinco artigos que a loja ja tem a venda."""
    sql("/*q:confirmar_artigos*/ BEGIN; INSERT INTO platform.catalog_ingestions (tenant_id, media_ref, estado, extraido, sku) "
        "SELECT tenant_id, 't/' || tenant_id || '/catalogo/2026/12/' || gen_random_uuid(), 'rascunho', "
        "jsonb_build_object('categoria', jsonb_build_object('valor', coalesce(nullif(categoria, ''), 'geral'))), sku "
        "FROM platform.offer_terms WHERE tenant_id = '%s' AND estado = 'publicado' AND deleted_at IS NULL "
        "AND variante_de IS NULL ORDER BY sku LIMIT 12; "
        "UPDATE platform.catalog_ingestions SET estado = 'publicada', confirmado_at = now(), confirmado_por = '%s' "
        "WHERE tenant_id = '%s' AND estado = 'rascunho' AND media_ref LIKE 't/%%/catalogo/2026/12/%%' AND sku IS NOT NULL "
        "AND criado_at >= now() - interval '1 minute'; COMMIT;" % (TENANT, MARCA, TENANT))


def calado(rotulo, cliente, texto):
    cliente.escrever(texto)
    time.sleep(SILENCIO)
    saiu = cliente.saida_desde(cliente.escritas[0])
    exigir(rotulo, not saiu, "a loja por activar respondeu", saidas=len(saiu))


def medir_a_activacao():
    caso, _ = estado_da_loja()
    repor_a_loja(caso)
    for sinal in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sinal, parar)
    try:
        confirmar_artigos()
        por_a_loja(caso, "aguarda_teste", "onboarding", "pendente")
        sql("/*q:apagar_gates*/ UPDATE platform.onboarding_gate SET ok = false WHERE onboarding_id = '%s' AND gate IN (%s);"
            % (caso, ", ".join("'%s'" % g for g in SILENCIADOS)))
        time.sleep(ESPERA_DA_ENTRADA)
        calado("sem teste aberto, ninguem tem resposta", Cliente(), "Bom dia, que produtos tem?")
        sql("/*q:abrir_o_teste*/ INSERT INTO platform.onboarding_smoke (onboarding_id, tenant_id, iniciada_em, expira_em) "
            "VALUES ('%s', '%s', now(), now() + interval '5 minutes');" % (caso, TENANT))
        dono = Cliente()
        dono.consentir("teste")
        calado("durante o teste, outro contacto nao tem resposta", Cliente(), "Boa tarde")
        exigir("sem a entrega confirmada, a loja nao se activa", estado_da_loja()[1][0] == "aguarda_teste", "activou-se cedo")
        sql("/*q:entregue*/ UPDATE platform.outbound_messages SET state = 'delivered', error_code = NULL, delivered_at = now() "
            "WHERE contact_id = '%s' AND delivered_at IS NULL;" % dono.contacto)
        esperar(lambda: estado_da_loja()[1] == ["activo", "ativo", "ativo"], ESPERA_DO_LOTE)
        gates = dict(sql("/*q:gates*/ SELECT gate, coalesce(evidencia_ref, '') || ':' || ok FROM platform.onboarding_gate "
                         "WHERE onboarding_id = '%s' ORDER BY gate;" % caso))
        exigir("a loja activou-se e o canal ligou-se", estado_da_loja()[1] == ["activo", "ativo", "ativo"],
               "ficou em %s" % " ".join(estado_da_loja()[1]), gates=gates)
        Cliente().consentir("Bom dia, que produtos tem?")
    finally:
        with a_repor():
            repor_a_loja(caso)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("activacao-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_activacao()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
