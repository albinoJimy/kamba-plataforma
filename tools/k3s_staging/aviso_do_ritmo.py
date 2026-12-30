"""O aviso a quem passa das 20 mensagens num minuto, em `staging` (KAM-603).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. Nao cria encomendas.

1. um contacto novo escreve depressa ate o AGR descartar, e le **um** aviso, sem botoes;
2. continua a escrever, e nao le outro;
3. passado o minuto que o aviso pede, o «ola» volta a ter resposta.

As replicas do AGR contam cada uma as suas mensagens: com duas, o aviso so tem de sair as 41. Por isso escreve-se de
cinco em cinco, ate ele sair. Com o no lento (turnos de 2 s ou mais), o tecto de turnos da loja segura as mensagens e o
limite pode nao se atingir. Que as replicas dao um so aviso prova-se em `db/tests_agr/test_aviso_do_ritmo.py`, e nao aqui. **Leva cerca de tres minutos.**

`python -m k3s_staging --root .. aviso-do-ritmo --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
def avisos_do_ritmo(cliente):
    """`(texto, botoes)` de cada aviso deste contacto. A chave dele acaba em `:ritmo`."""
    return sql("/*q:ritmo*/ SELECT texto, jsonb_array_length(botoes) FROM platform.agent_replies "
               "WHERE tenant_id = '%s' AND contact_id = '%s' AND right(chave, 6) = ':ritmo';" % (TENANT, cliente.contacto))


def escrever_depressa(cliente, quantas):
    """Todas ao mesmo tempo, e sem esperar pela resposta: uma de cada vez, o minuto passava antes das 41."""
    with concurrent.futures.ThreadPoolExecutor(5) as ao_mesmo_tempo:
        for feita in [ao_mesmo_tempo.submit(cliente.escrever, "ola") for _ in range(quantas)]:
            feita.result()


def medir_o_aviso_do_ritmo():
    cliente = Cliente()
    cliente.consentir("ola")
    escritas = 0
    while escritas < 90 and not avisos_do_ritmo(cliente):
        escrever_depressa(cliente, 5)
        escritas += 5
    vistos = esperar(lambda: avisos_do_ritmo(cliente), 30) or []
    exigir("o aviso", len(vistos) == 1 and "Espere um minuto" in vistos[0][0] and str(vistos[0][1]) == "0",
           "nao saiu um aviso, e so um, sem botoes. Se o registo do AGR nao tem ritmo_excedido, o limite nao se atingiu: repetir", escritas=escritas, avisos=len(vistos))
    escrever_depressa(cliente, 10)
    time.sleep(10)
    exigir("nao se repete", len(avisos_do_ritmo(cliente)) == 1, "saiu outro no mesmo excesso", avisos=len(avisos_do_ritmo(cliente)))
    time.sleep(65)
    r = escrever(cliente, "ola")
    exigir("passado o minuto", bool(r["opcoes"]) and "Espere um minuto" not in r["texto"], "continuou sem resposta", reply_id=r["id"])
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("aviso-do-ritmo: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_aviso_do_ritmo()\n")
    partes = "import concurrent.futures\n" + stock.MEDICAO + carrinho.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=900)
