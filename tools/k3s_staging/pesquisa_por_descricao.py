"""O que o cliente recebe em `staging` quando diz para que serve o artigo, ou lhe chama outro nome (KAM-415).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as mensagens da `consulta`. So le a loja de ensaio.

1. a flag da descricao e a dos filtros estao ligadas em cada Pod do AGR;
2. um cliente usa outro nome («phones») e ve os auriculares, com a frase que diz que e um palpite;
3. diz para que quer o artigo, sem «tem» nem «quero»: ve o mesmo, o que prova que a mensagem chega a pesquisa;
4. outro quer comprar dois pelo outro nome: ve o artigo, sem «Confirmar» e sem nada no carrinho;
5. outro descreve o que a loja nao tem: nao ve artigo nenhum;
6. outro diz o nome da loja: ve o artigo sem a frase, como antes.

**Nao fica encomenda nenhuma**, e os contactos limpam-se no fim. A latencia nao se mede aqui: em `staging` o tempo da
resposta e quase todo do modelo. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. pesquisa-por-descricao --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, stock, valores

MEDICAO = r'''
PALPITE = "Pelo que escreveu, pode ser isto"
NOMES = ("Auriculares", "Carregador", "Cabo USB", "Pel\u00edcula")


def descrever(rotulo, texto, artigo, palpite):
    """Um cliente novo de cada vez: o artigo a vista de um pedido mudava a leitura do seguinte."""
    cliente = Cliente()
    cliente.consentir("ola")
    r = escrever(cliente, texto)
    tudo = r["texto"] + " " + " ".join(r["opcoes"])
    vistos = [n for n in NOMES if n in tudo]
    exigir(rotulo, vistos == ([artigo] if artigo else []) and (PALPITE in r["texto"]) == palpite,
           "o artigo ou a frase nao e o esperado", reply_id=r["id"], artigos=len(vistos), palpite=PALPITE in r["texto"])
    return cliente, r


def medir_a_descricao():
    for flag in ("KAMBA_PESQUISA_POR_DESCRICAO", "KAMBA_FILTROS_DA_PESQUISA"):
        vistas = flags_dos_pods(flag)
        exigir("a " + flag, bool(vistas) and set(vistas) == {"ligada"}, "nao esta ligada em cada Pod", flags=vistas)
    feitos = []
    for rotulo, texto, artigo, palpite in (
        ("o outro nome", "tem phones?", "Auriculares", True),
        ("o uso", "algo para ouvir m\u00fasica no ouvido", "Auriculares", True),
        ("o que a loja nao tem", "tem algo para aspirar o ch\u00e3o?", "", False),
        ("o nome da loja", "quanto custa o cabo USB tipo C?", "Cabo USB", False),
    ):
        feitos.append(descrever(rotulo, texto, artigo, palpite)[0])
    comprador, r = descrever("comprar pelo outro nome", "quero comprar 2 phones", "Auriculares", True)
    exigir("nada no carrinho", not ids_de(r, "confirm:") and "Total" not in r["texto"],
           "o palpite entrou no carrinho", reply_id=r["id"], opcoes=list(r["opcoes"].values()))
    exigir("nenhuma encomenda", sum(encomendas(c) for c in (*feitos, comprador)) == 0, "a medicao deixou uma encomenda")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("pesquisa-por-descricao: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_descricao()\n")
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
