"""O «cancelar» e o «quero a azul» em `staging` (KAM-460, KAM-461), sem criar encomenda nenhuma.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `carrinho`, e limpa o contacto sintetico no fim.

1. com a lista de tirar aberta, «quero o cabo» pergunta tirar ou manter, e o «Manter» deixa os dois artigos;
2. «fico com o cabo, tira o resto» tambem pergunta, e o «Tirar» tira so o cabo;
3. «nao quero cancelar» nao larga o carrinho, e «cancelar» larga-o com a resposta de sempre;
4. uma referencia que nao existe, e «cancelar a encomenda» sem haver nenhuma, dizem que nao se encontra e oferecem o
   colega: e a prova de que o AGR le o COM.

**O que aqui nao se mede:** a encomenda registada que continua. Pedia criar uma, que prende stock e nao se apaga (KAM-403):
mede-se no telefone, com uma encomenda que ja la esteja (`docs/evidencia/KAM-460.md`).

`python -m k3s_staging --root .. cancelar --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
def abrir_a_lista_de_tirar(cliente, resumo):
    r = mudar_o_carrinho(cliente, resumo)
    return tocar(cliente, r, "Tirar um artigo", "list_reply")


def exigir_a_pergunta(rotulo, r):
    exigir(rotulo, sorted(r["opcoes"]) == ["Manter", "Tirar"] and "Cabo USB" in r["texto"],
           "nao perguntou se e para tirar ou manter", reply_id=r["id"], opcoes=len(r["opcoes"]))


def exigir_o_carrinho(rotulo, r, cabo, carregador):
    exigir(rotulo, ("Cabo USB" in r["texto"], "Carregador" in r["texto"]) == (cabo, carregador) and
           "Confirmar" in r["opcoes"], "o carrinho nao ficou como devia", reply_id=r["id"])


def exigir_o_texto(rotulo, r, parte, colega):
    exigir(rotulo, parte in r["texto"] and (bool(r["opcoes"]) if colega else so_saidas(r)), "a resposta nao e a esperada",
           reply_id=r["id"], opcoes=len(r["opcoes"]))


def medir_o_cancelar():
    cliente = Cliente()
    cliente.consentir("ola")
    escrever(cliente, "quero comprar carregador")
    r = escrever(cliente, "quero 2 cabos USB")
    exigir_o_carrinho("duas linhas no carrinho", r, True, True)
    abrir_a_lista_de_tirar(cliente, r)
    r = escrever(cliente, "quero o cabo")
    exigir_a_pergunta("quero o cabo", r)
    r = tocar(cliente, r, "Manter")
    exigir_o_carrinho("manter", r, True, True)
    abrir_a_lista_de_tirar(cliente, r)
    r = escrever(cliente, "fico com o cabo, tira o resto")
    exigir_a_pergunta("fico com o cabo", r)
    r = tocar(cliente, r, "Tirar")
    exigir_o_carrinho("tirar", r, False, True)
    r = escrever(cliente, "n\u00e3o quero cancelar")
    exigir_o_texto("nao quero cancelar", r, "n\u00e3o cancelei nada", False)
    r = escrever(cliente, "ver carrinho")
    exigir_o_carrinho("o carrinho ficou", r, False, True)
    r = escrever(cliente, "cancelar")
    exigir_o_texto("cancelar so com carrinho", r, "esvaziei o carrinho", False)
    r = escrever(cliente, "cancela a encomenda ZZZZ9999")
    exigir_o_texto("uma referencia que nao existe", r, "o encontro o pedido ZZZZ9999", True)
    r = escrever(cliente, "quero cancelar a minha encomenda")
    exigir_o_texto("sem encomenda nenhuma", r, "o encontro nenhum pedido seu por concluir", True)
    r = escrever(cliente, "ZZZZ9999")
    exigir_o_texto("so a referencia, a seguir ao cancelar", r, "o encontro o pedido ZZZZ9999", True)
    exigir("nenhuma encomenda", encomendas(cliente) == 0, "a medicao criou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("cancelar: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_cancelar()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=900)
