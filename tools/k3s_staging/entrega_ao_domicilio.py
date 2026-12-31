"""A entrega ao domicilio na conversa, em `staging` (KAM-395): a modalidade, a zona, a morada e a encomenda.

Ferramenta de medicao, nao gate: reusa o guiao do G2, as mensagens da `consulta` e as zonas da `entregas`. Quatro a
seis minutos, a qualquer hora.

1. as flags estao ligadas no AGR, no COM e na entrada, e o dono declara duas zonas;
2. o cliente compra: pergunta-se levantar ou receber, sem «Confirmar»;
3. «Entrega ao domicílio»: a lista das zonas, com «Outra zona»;
4. um sitio que a loja nao serve: diz-se, e oferece-se levantar ou um colega;
5. a zona escolhida: diz-se a taxa e pede-se a morada; quem nao ve a mensagem ouve-a outra vez, e na segunda morada
   basta a rua escrita (KAM-505). O botao da localizacao nao se mede aqui: a Graph recusa o cliente sintetico;
6. a localizacao do WhatsApp e a rua escrita ficam na **mesma** morada, cifradas;
7. a rua nao esta na conversa guardada do AGR nem nos registos;
8. o resumo leva a marca da morada, que so o envio troca (KAM-398); «Alterar» muda para levantar, sem marca, e volta a
   receber, noutra morada, sem encomenda pelo meio;
9. «Confirmar»: uma encomenda de entrega, com a taxa no total e a ultima morada presa a ela;
10. «ja paguei», o dono confirma o pagamento, e com a encomenda paga le a morada, com a linha de auditoria.

**O que muda em `staging`.** Fica **uma encomenda sintetica** do `stg-carregador`, com uma unidade presa, e o contacto
dela: a base nao deixa apaga-las. As zonas desligam-se no fim, e a loja volta a so levantar.

`python -m k3s_staging --root .. entrega-ao-domicilio --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, dados_do_cliente, entregas, jornada, pagamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-395"
# Inventada, e diferente em cada corrida: procura-se nos registos sem achar a de outra.
RUA = "Ensaio" + "".join(chr(97 + b % 26) for b in secrets.token_bytes(8))
NOVA = "Mudada" + RUA
PIN = {"latitude": -8.838333, "longitude": 13.234444}


def moradas(cliente):
    """`[zona, tem referencia, tem pin, encomenda]` de cada morada do cliente. Sem nenhuma cifra."""
    return sql("/*q:moradas*/ SELECT zona_id, tem_referencia, tem_pin, coalesce(order_id::text, '') "
               "FROM platform.delivery_addresses WHERE contact_id = '%s';" % cliente.contacto)


def da_escolha_a_morada(cliente, norte):
    r = pedir_o_carregador(cliente)
    exigir("pergunta levantar ou receber", sorted(ids_de(r, "modo:")) == ["modo:entrega", "modo:levantamento"] and
           not ids_de(r, "confirm:"), "nao perguntou, ou deixou confirmar", reply_id=r["id"])
    r = tocar_no_id(cliente, "modo:entrega")
    exigir("a lista das zonas", "zona:" + norte["id"] in r["opcoes"].values() and "zona:outra" in r["opcoes"].values(),
           "nao deu as zonas da loja e a saida", reply_id=r["id"], opcoes=len(r["opcoes"]))
    r = escrever(cliente, "e para Sitio Nenhum 395")
    exigir("fora das zonas", "nas zonas de entrega" in r["texto"] and "modo:levantamento" in r["opcoes"].values() and
           moradas(cliente) == [], "nao disse, ou nao ofereceu levantar", reply_id=r["id"])
    r = tocar_no_id(cliente, "zona:" + norte["id"], "list_reply")
    exigir("a taxa, e pede a morada", kz(int(norte["precoMinor"])) in r["texto"] and "ponto de refer" in r["texto"] and
           not ids_de(r, "confirm:"), "nao disse a taxa, ou nao pediu a morada", reply_id=r["id"])
    r = escrever(cliente, "nao consigo ver a mensagem")
    exigir("quem nao ve ouve outra vez", "ponto de refer" in r["texto"] and [m[1:3] for m in moradas(cliente)] == [["f", "f"]],
           "nao repetiu a pergunta, ou guardou a frase como morada", reply_id=r["id"])
    r = dizer(cliente, "a localizacao", {"type": "location", "location": PIN})
    exigir("a localizacao guarda-se", [m[2] for m in moradas(cliente)] == ["t"] and len(ids_de(r, "confirm:")) == 1,
           "nao guardou o pin, ou o carrinho nao voltou", reply_id=r["id"], moradas=len(moradas(cliente)))
    r = escrever(cliente, "Rua " + RUA + ", casa azul, perto da escola")
    exigir("a rua junta-se ao pin", [m[:3] for m in moradas(cliente)] == [[norte["id"], "t", "t"]] and
           len(ids_de(r, "confirm:")) == 1 and RUA not in r["texto"], "ha outra morada, falta uma parte, ou repetiu-a",
           reply_id=r["id"], moradas=len(moradas(cliente)))
    exigir("o controlo: a conversa le-se", na_conversa(cliente, "[MORADA]") > 0, "a marca nao esta na conversa")
    vezes = na_conversa(cliente, RUA)
    exigir("a rua nao fica na conversa", vezes == 0, "a rua esta no checkpoint", linhas=vezes)
    vistos = nos_registos(RUA)
    exigir("a rua nao sai nos registos", not any(vistos.values()), "a rua esta nos registos", vezes=vistos)
    return r


def na_duvida(norte):
    """KAM-598. Noutro contacto: com mais dois passos, o da encomenda passava das 20 mensagens num minuto, e o AGR
    descarta as que vem a seguir (`RITMO_POR_CONTACTO`)."""
    cliente = Cliente()
    cliente.consentir("ola")
    pedir_o_carregador(cliente)
    tocar_no_id(cliente, "modo:entrega")
    tocar_no_id(cliente, "zona:" + norte["id"], "list_reply")
    r = escrever(cliente, "estou no hospital")
    exigir("na duvida pergunta (KAM-598)", sorted(ids_de(r, "morada:")) == ["morada:certa", "morada:outra"] and
           not ids_de(r, "confirm:"), "aceitou calado, ou deixou confirmar", reply_id=r["id"])
    r = tocar_no_id(cliente, "morada:certa")
    exigir("e o sim deixa confirmar", len(ids_de(r, "confirm:")) == 1, "o carrinho nao voltou", reply_id=r["id"])


def mudar_a_entrega(cliente, norte, r):
    """KAM-398: a morada esta no resumo como marca, e "Alterar" muda a modalidade e a morada."""
    def pelo_alterar(resumo):
        lista = tocar(cliente, resumo, "Alterar")
        exigir("o Alterar tem a entrega", "modo:mudar" in lista["opcoes"].values(), "falta mudar a entrega", reply_id=lista["id"])
        return tocar_no_id(cliente, "modo:mudar", "list_reply")

    def marcas(resumo):
        return resumo["texto"].count("[morada de entrega]")

    exigir("a morada no resumo, so a marca", marcas(r) == 1, "o resumo nao traz a marca da morada", reply_id=r["id"], marcas=marcas(r))
    r = pelo_alterar(r)
    exigir("volta a perguntar como recebe", sorted(ids_de(r, "modo:")) == ["modo:entrega", "modo:levantamento"],
           "nao perguntou a modalidade", reply_id=r["id"])
    r = tocar_no_id(cliente, "modo:levantamento")
    exigir("a levantar, sem morada", marcas(r) == 0 and len(ids_de(r, "confirm:")) == 1, "ficou a morada, ou nao ha resumo",
           reply_id=r["id"], marcas=marcas(r))
    pelo_alterar(r)
    tocar_no_id(cliente, "modo:entrega")
    tocar_no_id(cliente, "zona:" + norte["id"], "list_reply")
    r = escrever(cliente, "Rua " + NOVA + ", portao verde")
    exigir("so a rua escrita chega", [m[1:3] for m in moradas(cliente)][-1:] == [["t", "f"]] and len(ids_de(r, "confirm:")) == 1,
           "sem a localizacao nao ha Confirmar", reply_id=r["id"])
    r = dizer(cliente, "a localizacao", {"type": "location", "location": PIN})
    exigir("a morada mudada no resumo", marcas(r) == 1 and RUA not in r["texto"] and len(ids_de(r, "confirm:")) == 1 and
           encomendas(cliente) == 0, "nao voltou ao resumo, repetiu a rua, ou encomendou", reply_id=r["id"], marcas=marcas(r))
    return r


def a_encomenda(cliente, norte, r):
    tocar_no_id(cliente, ids_de(r, "confirm:")[0])
    esperar(lambda: encomendas(cliente), 60)
    feitas = sql("/*q:entrega*/ SELECT id, entrega_modo, entrega_minor, total_minor, numero_publico "
                 "FROM platform.orders_mirror WHERE contact_id = '%s';" % cliente.contacto)
    exigir("uma encomenda de entrega com a taxa", len(feitas) == 1 and feitas[0][1] == "entrega" and
           int(feitas[0][2]) == int(norte["precoMinor"]) < int(feitas[0][3]), "nao nasceu, ou nao leva a taxa",
           encomendas=len(feitas), numeros=[l[4] for l in feitas])
    presas = [m[3] for m in moradas(cliente)]
    exigir("a morada fica presa a encomenda", presas == [feitas[0][0]], "a morada nao ficou na encomenda", moradas=len(presas))
    escrever(cliente, "ja paguei")
    confirmar_como_o_dono(cliente)

    def estado():
        return um("/*q:estado*/ SELECT estado FROM platform.orders_mirror WHERE contact_id = '%s';" % cliente.contacto)

    # O dono le a morada nos estados em que precisa dela, e uma encomenda por pagar nao e um deles.
    esperar(lambda: estado() == "paga", 60)
    exigir("a encomenda fica paga", estado() == "paga", "a confirmacao do dono nao chegou a encomenda", estado=estado())
    lida = no_com("/internal/order-address", order_id=feitas[0][0])
    vistas = int(um("/*q:auditoria*/ SELECT count(*) FROM platform.audit_log WHERE tenant_id = '%s' "
                    "AND action = 'order.address_view' AND actor_id = '%s' AND criado_at > '%s';"
                    % (TENANT, ACTOR, cliente.escritas[-1])))
    exigir("o dono le a morada, com auditoria", NOVA in (lida.get("referencia") or "") and lida.get("pin") == PIN and vistas == 1,
           "nao a leu inteira, ou nao ficou registado", linhas_de_auditoria=vistas)


def medir_a_entrega():
    flags = {"com": flag_do_pod("com", "COM_MORADA_DE_ENTREGA"), "estados": flag_do_pod("com", "COM_DELIVERY_ENABLED"),
             "entrada": flag_do_pod("worker-canal-entrada", "COM_MORADA_DE_ENTREGA")}
    no_agr = flags_dos_pods("KAMBA_ENTREGA_AO_DOMICILIO")
    na_revisao = flags_dos_pods("KAMBA_REVISAO_DA_ENCOMENDA")
    exigir("as flags em staging", set(flags.values()) == {"1"} and set(no_agr) == set(na_revisao) == {"ligada"},
           "falta ligar alguma", flags=flags, agr=no_agr, revisao=na_revisao)
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        velhas = as_nossas()
        for nome, (bairro, preco) in ZONAS.items():
            z = velhas.get(nome, {"id": None, "versao": 0, "nome": nome, "precoMinor": preco})
            gravar_zona(dict(z, provincia="Luanda", municipio=MUNICIPIO, bairros=[bairro], activa=True), preco_minor=preco)
        norte = as_nossas()[list(ZONAS)[0]]
        a_encomenda(cliente, norte, mudar_a_entrega(cliente, norte, da_escolha_a_morada(cliente, norte)))
        na_duvida(norte)
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            desligar()
            if cliente.contacto and encomendas(cliente):
                # Um contacto com encomenda nao se apaga (chaves estrangeiras).
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("entrega-ao-domicilio: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_a_entrega()\n")
    partes = (stock, carrinho, consulta, pagamento, dados_do_cliente, entregas)
    medicoes = "".join(p.MEDICAO for p in partes) + MEDICAO
    return texto.replace(conversa.ANCORA, medicoes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
