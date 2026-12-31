"""A resposta que uma pessoa escreve no Chatwoot chega ao cliente, em `staging` (KAM-448, evidencia §4, ponto 2).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e o pedido de humano dele.

1. um cliente ficticio pede uma pessoa, e a conversa abre-se no Chatwoot;
2. nessa conversa escreve-se uma nota privada e uma resposta, em nome de quem la atende: o Chatwoot avisa o
   `worker-canal-hnd`, que confere a assinatura com o segredo da loja;
3. a resposta sai ao cliente uma vez, a nota nunca, e a conversa continua com a pessoa.

**Limites.** O numero e inventado, e a Meta recusa-o: ve-se que o envio saiu daqui, nao que chegou a um telefone. E quem
escreve e o `rails runner`, e nao alguem no ecra do Chatwoot.

`python -m k3s_staging --root .. resposta-da-pessoa --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, avisos_guardados, conversa, jornada, valores

TEMPO_S = 900

MEDICAO = r'''
# Pelo Chatwoot, com o ambiente dele. Saida: so identificadores.
RESPOSTA_NO_CHATWOOT = """
# medicao resposta-da-pessoa
pedido = JSON.parse(STDIN.read)
conversa = Conversation.where("custom_attributes->>'handoffId' = ?", pedido["passagem"]).first
quem = conversa && conversa.account.users.first
ids = [true, false].map do |privada|
  conversa.messages.create!(account: conversa.account, inbox: conversa.inbox, sender: quem, message_type: :outgoing,
                            private: privada, content: privada ? pedido["nota"] : pedido["resposta"]).id
end if quem
puts JSON.generate({ conversa: !conversa.nil?, pessoa: !quem.nil?, nota: ids && ids[0], resposta: ids && ids[1] })
"""


def saidas_da(passagem, mensagem):
    """Os envios que nasceram desta mensagem do Chatwoot: a chave leva o id dela."""
    return sql("/*q:resposta_da_pessoa*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
               "WHERE idempotency_key = 'hnd:%s:%d';" % (passagem, int(mensagem)))


def medir_a_resposta():
    cliente = Cliente()
    cliente.consentir("Ola, tem carregadores?")
    passagem = pedir_humano(cliente)
    r = no_chatwoot(RESPOSTA_NO_CHATWOOT, {"passagem": passagem, "nota": "Nota so para a loja.", "resposta": "Sim, temos carregadores."})
    if not (r["conversa"] and r["pessoa"]):
        emitir("a pessoa responde no Chatwoot", False, **r)
        raise Falhou("a conversa nao esta no Chatwoot, ou a conta dela nao tem ninguem")
    esperar(lambda: [l for l in saidas_da(passagem, r["resposta"]) if de(l) in FINAIS])
    saidas = saidas_da(passagem, r["resposta"])
    certo = len(saidas) == 1 and de(saidas[0]) in FINAIS
    emitir("a resposta da pessoa sai ao cliente, uma vez", certo, handoff_id=passagem,
           saida=[{"outbound_id": l[0], "estado": l[1], "codigo": l[2] or None} for l in saidas])
    if not certo:
        raise Falhou("a resposta escrita no Chatwoot nao saiu ao cliente, ou saiu repetida")
    time.sleep(SOSSEGO)
    nota = len(saidas_da(passagem, r["nota"]))
    emitir("a nota privada fica na loja", nota == 0, saidas=nota)
    if nota:
        raise Falhou("uma nota privada saiu ao cliente")
    cliente.exigir_modo("a conversa continua com a pessoa", "humano")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("resposta-da-pessoa: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_resposta()\n")
    return texto.replace(conversa.ANCORA, avisos_guardados.NO_CHATWOOT + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
