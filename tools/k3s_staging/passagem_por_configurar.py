"""Uma pessoa pedida a uma loja sem o atendimento configurado, em `staging` (KAM-447).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. **Tira ao anfitriao do HND um
dos segredos do Chatwoot da loja, uns minutos**: apaga do molde (`ConfigMap/worker-canal-hnd-segredos`, que nao tem valor
nenhum) as linhas que o leem, e troca os Pods. O `Secret` nao se toca. No fim repoe o molde e troca-os outra vez, mesmo
quando falha; se a sessao cair a meio, o `aplicar` repoe-no. Nao se corre com ninguem na loja, nem durante uma instalacao.

1. sem o segredo, o pedido de uma pessoa fica `degraded`, a conversa em `pausada`, e o cliente e avisado;
2. o dono, que e um ficticio, fica com um aviso;
3. o segredo volta, a passagem abre-se sozinha, uma vez, e o cliente recebe um so aviso de colega a caminho.

`python -m k3s_staging --root .. passagem-por-configurar --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: A fila tenta de cinco em cinco minutos (`RECUO_POR_CONFIGURAR_MS`): cabem duas voltas. *Proposta*.
ESPERA_DA_ABERTURA_S = 660

MEDICAO = r'''
MOLDE = "worker-canal-hnd-segredos"
FALTA = "KAMBA_SECRET_CHATWOOT_USER_TOKEN__" + TENANT.replace("-", "_").upper()


def exigir(passo, ok, porque, **campos):
    emitir(passo, bool(ok), **campos)
    if not ok:
        raise Falhou(porque)


def molde():
    feito = kubectl("-n", ESPACO, "get", "configmap", MOLDE, "-o", "json", tempo=30)
    if feito.returncode != 0:
        raise Falhou("inconclusivo: o molde do anfitriao do HND nao se leu")
    return json.loads(feito.stdout)["data"]["segredos.env"]


def trocar_o_molde(texto):
    for args in (("patch", "configmap", MOLDE, "--type", "merge", "-p", json.dumps({"data": {"segredos.env": texto}})),
                 ("rollout", "restart", "deployment/worker-canal-hnd"),
                 ("rollout", "status", "deployment/worker-canal-hnd", "--timeout=300s")):
        if kubectl("-n", ESPACO, *args, tempo=320).returncode != 0:
            raise Falhou("o anfitriao do HND nao trocou de Pods (%s)" % args[0])


def passagens(cliente):
    """`[(estado, tem conversa la fora, avisos de colega a caminho)]`, da mais antiga para a mais nova."""
    return [(l[0], l[1] == "t", int(l[2])) for l in sql(
        "/*q:por_configurar*/ SELECT h.status, h.external_id IS NOT NULL, (SELECT count(*) FROM "
        "platform.outbound_messages o WHERE o.contact_id = c.contact_id AND o.idempotency_key = 'hnd:' || h.handoff_id || ':msg') "
        "FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s' ORDER BY h.opened_at;" % cliente.contacto)]


def aviso_ao_dono(cliente):
    return [l[0] for l in sql(
        "/*q:aviso_ao_dono*/ SELECT n.estado FROM platform.held_notices n JOIN platform.events_outbox e "
        "ON e.event_id = n.event_id AND e.tenant_id = n.tenant_id JOIN platform.conversations c ON c.id::text = e.agregado_id "
        "WHERE n.tenant_id = '%s' AND n.destinatario = 'dono' AND n.tipo = 'conversation.handoff_blocked' "
        "AND c.contact_id = '%s';" % (TENANT, cliente.contacto))]


def medir_a_passagem_por_configurar():
    inteiro = molde()
    sem = "".join(l for l in inteiro.splitlines(True) if FALTA not in l)
    if sem == inteiro:
        raise Falhou("inconclusivo: o segredo ja faltava antes de comecar")
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        trocar_o_molde(sem)
        cliente.escrever("quero falar com uma pessoa")
        esperar(lambda: passagens(cliente) == [("degraded", False, 0)], 60)
        exigir("a passagem espera", passagens(cliente) == [("degraded", False, 0)],
               "sem o segredo, a passagem nao ficou degradada", passagens=passagens(cliente))
        cliente.exigir_modo("a passagem espera", "pausada")
        cliente.exigir_saida("o aviso ao cliente")
        esperar(lambda: aviso_ao_dono(cliente), 120)
        exigir("o aviso ao dono", len(aviso_ao_dono(cliente)) == 1, "o dono nao ficou com um aviso", avisos=aviso_ao_dono(cliente))
    finally:
        with a_repor():
            trocar_o_molde(inteiro)
            emitir("reposicao", molde() == inteiro, servico="worker-canal-hnd")
    esperar(lambda: cliente.modo() == "humano", ESPEC_ABERTURA)
    time.sleep(30)
    fim = passagens(cliente)
    exigir("abre-se sozinha, uma vez", fim == [("degraded", True, 1)] and cliente.modo() == "humano",
           "a passagem nao se abriu uma so vez depois de o segredo voltar", passagens=fim)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("passagem-por-configurar: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_passagem_por_configurar()\n")
    medicao = MEDICAO.replace("ESPEC_ABERTURA", str(ESPERA_DA_ABERTURA_S))
    return texto.replace(conversa.ANCORA, medicao + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(
        transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=2400, em_directo=True
    )
