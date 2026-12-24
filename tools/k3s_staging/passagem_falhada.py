"""A passagem que falhou, quando o cliente volta ao assistente, em `staging` (KAM-459).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. **Para o Chatwoot de `staging`
uns minutos** (poe o Deployment a zero replicas e repoe-o no fim, mesmo quando falha): nao se corre com ninguem na loja,
nem durante uma instalacao.

1. com o Chatwoot em baixo, o pedido de uma pessoa abre uma passagem que falha, e a conversa pausa;
2. o «Continuar» devolve o cliente ao assistente e fecha essa passagem;
3. um segundo pedido falha tambem; o Chatwoot volta, e so a segunda passagem se reabre, com um so aviso ao cliente.

`python -m k3s_staging --root .. passagem-falhada --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: A fila reabre com recuo (30 s, 1, 2, 4 min): cabe a volta que apanhar o Chatwoot ja de pe. *Proposta*.
ESPERA_DA_REABERTURA_S = 600

MEDICAO = r'''
def replicas(quantas):
    feito = kubectl("-n", ESPACO, "scale", "deployment", "chatwoot", "--replicas=%d" % quantas, tempo=30)
    if feito.returncode != 0:
        raise Falhou("o Chatwoot nao passou a %d replica(s)" % quantas)


def prontas():
    feito = kubectl("-n", ESPACO, "get", "deployment", "chatwoot", "-o", "jsonpath={.spec.replicas}|{.status.replicas}|{.status.readyReplicas}", tempo=30)
    return feito.stdout.strip() if feito.returncode == 0 else None


def passagens(cliente):
    """`[(id, estado, tem conversa la fora, avisos de colega a caminho)]`, da mais antiga para a mais nova."""
    return [(l[0], l[1], l[2] == "t", int(l[3])) for l in sql(
        "/*q:falhadas*/ SELECT h.handoff_id, h.status, h.external_id IS NOT NULL, (SELECT count(*) FROM "
        "platform.outbound_messages o WHERE o.contact_id = c.contact_id AND o.idempotency_key = 'hnd:' || h.handoff_id || ':msg') "
        "FROM platform.handoffs h JOIN platform.conversations c ON c.id = h.conversation_id "
        "WHERE c.contact_id = '%s' ORDER BY h.opened_at;" % cliente.contacto)]


def pedir_em_baixo(cliente, quantas):
    cliente.escrever("quero falar com uma pessoa")
    falhou = esperar(lambda: [p[1] for p in passagens(cliente)][quantas - 1:] == ["degraded"], 60)
    emitir("a passagem %d falha" % quantas, bool(falhou), passagens=passagens(cliente))
    if not falhou:
        raise Falhou("com o Chatwoot em baixo, a passagem %d nao ficou degradada" % quantas)
    cliente.exigir_modo("a passagem %d falha" % quantas, "pausada")
    cliente.exigir_saida("o aviso da passagem %d" % quantas)


def medir_a_passagem_falhada():
    cliente = Cliente()
    cliente.consentir("ola")
    if prontas() != "1|1|1":
        raise Falhou("inconclusivo: o Chatwoot nao estava pronto, com uma replica, antes de comecar")
    try:
        replicas(0)
        if not esperar(lambda: prontas() == "0||", 120):
            raise Falhou("inconclusivo: o Chatwoot nao parou")
        pedir_em_baixo(cliente, 1)
        cliente.tocar("continuar")
        cliente.exigir_modo("continuar", "bot")
        primeira = passagens(cliente)
        exigir("o Continuar fecha a passagem", [p[1:] for p in primeira] == [("cancelled", False, 0)],
               "a passagem que falhou ficou por fechar", passagens=primeira)
        cliente.exigir_saida("a resposta do assistente")
        pedir_em_baixo(cliente, 2)
    finally:
        with a_repor():
            # A limpeza corre no Pod do Chatwoot: sem ele de pe, a conversa la fora ficava.
            replicas(1)
            voltou = bool(esperar(lambda: prontas() == "1|1|1", 300))
            emitir("reposicao", voltou, servico="chatwoot")
            if not voltou:
                raise Falhou("o Chatwoot nao voltou em 300 s")
    if not esperar(lambda: cliente.modo() == "humano", ESPEC_REABERTURA):
        raise Falhou("a segunda passagem nao se reabriu em %d s" % ESPEC_REABERTURA)
    # A volta da primeira na fila podia ainda vir depois da segunda.
    time.sleep(120)
    fim = passagens(cliente)
    exigir("so a segunda se reabre", [p[1:] for p in fim] == [("cancelled", False, 0), ("degraded", True, 1)],
           "abriram-se as duas, ou o cliente recebeu avisos a mais", passagens=fim)


def exigir(passo, ok, porque, **campos):
    emitir(passo, bool(ok), **campos)
    if not ok:
        raise Falhou(porque)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("passagem-falhada: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_passagem_falhada()\n")
    medicao = MEDICAO.replace("ESPEC_REABERTURA", str(ESPERA_DA_REABERTURA_S))
    return texto.replace(conversa.ANCORA, medicao + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(
        transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=2400, em_directo=True
    )
