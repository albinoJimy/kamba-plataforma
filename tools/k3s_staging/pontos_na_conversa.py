"""O ponto de levantamento na conversa, em `staging` (KAM-397): a morada da loja, a escolha e a confirmacao.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as mensagens da `consulta` e o painel da `levantamento`. Corre
**depois** da `levantamento`, que deixa a loja de ensaio com um ponto, e com a flag do AGR ligada.

1. a flag dos pontos esta ligada em cada Pod do AGR, e a loja tem um so ponto activo;
2. um cliente pergunta a morada: recebe a morada e o horario desse ponto;
3. compra: o resumo diz onde se levanta, sem perguntar, e da o «Confirmar»;
4. o dono declara outro ponto, e outro cliente compra: recebe os dois em lista, e so depois da escolha o «Confirmar»;
5. o dono desliga o escolhido antes do toque: nao ha encomenda, e a pergunta volta com o que resta;
6. escolhe o que resta e confirma: a confirmacao leva a morada e o horario, e a encomenda guarda o ponto.

**O que muda em `staging`.** Fica **uma encomenda sintetica** do `stg-carregador`, com uma unidade presa, e o contacto
dela: a base nao deixa apaga-las, e a cobranca manual nao expira ate ao KAM-403. O ponto da medicao desliga-se no fim, e
o outro contacto limpa-se. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. pontos-na-conversa --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, levantamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
NORTE = "Medicao 397 norte"


def comprar(cliente):
    """Uma unidade do carregador, ate ao resumo ou a pergunta do ponto."""
    r = escrever(cliente, "quero comprar carregador")
    if ids_de(r, "qty:"):
        r = tocar_no_id(cliente, ids_de(r, "qty:")[0], "list_reply")
    return r


def diz_o_ponto(texto, ponto, com_nome=True):
    """A morada e o horario, e o nome quando se diz."""
    morada = "Morada: " + " ".join(ponto["endereco"].split())
    return morada in texto and "Hor\u00e1rio: " in texto and (not com_nome or "Levantar em: " + ponto["nome"] in texto)


def respostas(cliente):
    """Todas as respostas ao ultimo passo: as instrucoes de pagamento podem sair a seguir a confirmacao."""
    return [" ".join(bytes.fromhex(l[0]).decode().split()) for l in sql(
        "/*q:respostas*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex') FROM platform.agent_replies "
        "WHERE contact_id = '%s' AND criado_at > '%s';" % (cliente.contacto, cliente.escritas[-1]))]


def com_um_ponto(cliente, loja):
    r = escrever(cliente, "qual e a morada da loja?")
    exigir("a morada da loja", diz_o_ponto(r["texto"], loja, com_nome=False), "nao deu a morada e o horario",
           reply_id=r["id"])
    r = comprar(cliente)
    exigir("um ponto nao se pergunta", diz_o_ponto(r["texto"], loja) and not ids_de(r, "ponto:") and
           len(ids_de(r, "confirm:")) == 1, "perguntou, ou o resumo nao diz onde se levanta", reply_id=r["id"])


def com_dois_pontos(cliente, loja):
    p = os_nossos().get(NORTE, {"id": None, "versao": 0, "nome": NORTE})
    gravar_ponto(dict(p, endereco=ENDERECOS[NORTE], horario=HORARIO, activo=True))
    norte = os_nossos()[NORTE]
    r = comprar(cliente)
    exigir("dois pontos perguntam-se", set(ids_de(r, "ponto:")) == {"ponto:" + loja["id"], "ponto:" + norte["id"]} and
           not ids_de(r, "confirm:"), "nao deu os dois a escolher, ou deixou confirmar", reply_id=r["id"])
    r = tocar_no_id(cliente, "ponto:" + norte["id"], "list_reply")
    exigir("o ponto escolhido", diz_o_ponto(r["texto"], norte) and len(ids_de(r, "confirm:")) == 1,
           "o resumo nao leva o ponto escolhido", reply_id=r["id"])

    gravar_ponto(norte, activo=False)
    r = tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    exigir("desligado antes do Confirmar", "Esse ponto de levantamento" in r["texto"] and
           ids_de(r, "ponto:") == ["ponto:" + loja["id"]] and encomendas(cliente) == 0,
           "encomendou num ponto desligado, ou nao voltou a perguntar", reply_id=r["id"], encomendas=encomendas(cliente))

    r = tocar_no_id(cliente, "ponto:" + loja["id"], "list_reply")
    exigir("o ponto que resta", diz_o_ponto(r["texto"], loja) and len(ids_de(r, "confirm:")) == 1,
           "o resumo nao leva o ponto que resta", reply_id=r["id"])
    tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    esperar(lambda: any(diz_o_ponto(t, loja) for t in respostas(cliente)), 60)
    exigir("a confirmacao", any(diz_o_ponto(t, loja) for t in respostas(cliente)),
           "a confirmacao nao leva a morada e o horario", encomendas=encomendas(cliente))
    guardado = sql("/*q:ponto_da_encomenda*/ SELECT levantamento_ponto_id, encode(convert_to(levantamento_ponto_nome, 'UTF8'), "
                   "'hex'), numero_publico FROM platform.orders_mirror WHERE contact_id = '%s';" % cliente.contacto)
    exigir("o ponto na encomenda", [(l[0], bytes.fromhex(l[1]).decode()) for l in guardado] == [(loja["id"], loja["nome"])],
           "a encomenda nao guarda o ponto, ou nao ha uma so", numeros=[l[2] for l in guardado])


def medir_os_pontos_na_conversa():
    flags = flags_dos_pods("KAMBA_PONTOS_DE_LEVANTAMENTO")
    exigir("a flag em cada Pod", bool(flags) and set(flags) == {"ligada"}, "os pontos nao estao ligados em todos",
           flags=flags)
    activos = no_com("/internal/pickup-points", todos=False)["pontos"]
    exigir("a loja tem um ponto", len(activos) == 1, "a medicao pede um so ponto activo: corra antes a `levantamento`",
           activos=len(activos))
    um_so, cliente = Cliente(), Cliente()
    try:
        um_so.consentir("ola")
        com_um_ponto(um_so, activos[0])
        cliente.consentir("ola")
        com_dois_pontos(cliente, activos[0])
    finally:
        with a_repor():
            try:
                desligar_os_pontos()
            finally:
                with a_repor():
                    # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
                    for c in [c for c in (um_so, cliente) if c.contacto and encomendas(c)]:
                        clientes.remove(c)
                        emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("pontos-na-conversa: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_pontos_na_conversa()\n")
    # O ACTOR que fica e o da `levantamento`, que grava os pontos.
    partes = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + levantamento.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
