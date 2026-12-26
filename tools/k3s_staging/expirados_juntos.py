"""Os avisos de pedido expirado, em `staging` (KAM-477 e KAM-478): um so por cliente, e nenhum de noite.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as pecas da `numerario`.

1. o cliente encomenda tres vezes em numerario; a terceira passa, na base, para um contacto sem conversa;
2. o prazo das tres empurra-se para tras, e so nelas: o PAY expira-as e o COM fecha as encomendas;
3. **de dia**, o cliente recebe uma so mensagem, com o numero das duas dele; **de noite** (das 20:00 as 08:00 de Luanda)
   nao recebe nenhuma, e as duas ficam guardadas ate as 08:00;
4. a do contacto sem conversa fica por avisar, e nada entra na fila de mortos.

**Limites.** So se mede a metade da hora a que se corre: o relogio do no nao se mexe. A mensagem ve-se ser escrita, porque a
Meta recusa o numero ficticio.

**O que muda em `staging`.** A definicao do numerario volta ao que era. Ficam **tres encomendas sinteticas** expiradas do
`stg-carregador`, com os dois contactos delas: a base nao deixa apaga-las. Os avisos guardados de noite calam-se no fim, para
nao sairem as 08:00. Nao corras isto durante uma instalacao.

**A saida as 08:00.** Com `--deixar-sair`, de noite, nao se calam: le-se de manha, na `held_notices` e na `agent_replies`,
a que horas sairam e em quantas mensagens.

`python -m k3s_staging --root .. expirados-juntos --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1500

MEDICAO = r'''
ACTOR = "medicao-KAM-477"
# Perto das 08:00 e das 20:00 o aviso podia ser tratado ja com a outra regra: espera-se que a hora mude.
A_ESPERA_DA_MUDANCA = "SELECT (now() AT TIME ZONE 'Africa/Luanda')::time BETWEEN '07:50' AND '08:00' " \
    "OR (now() AT TIME ZONE 'Africa/Luanda')::time BETWEEN '19:50' AND '20:00';"


def os_avisos(encomendas_):
    """`[estado, motivo, hora de sair em Luanda]` do aviso de cada encomenda, pela ordem dada; `None` sem ele."""
    vistos = {o: resto for o, *resto in sql(
        "/*q:avisos*/ SELECT order_id, estado, motivo, coalesce(to_char(sai_apos AT TIME ZONE 'Africa/Luanda', 'HH24:MI'), '') "
        "FROM platform.held_notices WHERE tipo = 'order.expired' AND destinatario = 'cliente' AND order_id IN (%s);"
        % ", ".join("'%s'" % o for o in encomendas_))}
    return [vistos.get(o) for o in encomendas_]


def os_expirados(cliente, desde):
    return [" ".join(bytes.fromhex(l[0]).decode().split()) for l in sql(
        "/*q:expirados*/ SELECT encode(convert_to(texto, 'UTF8'), 'hex') FROM platform.agent_replies "
        "WHERE contact_id = '%s' AND criado_at > '%s' AND texto LIKE '%%terminou%%';" % (cliente.contacto, desde))]


def sem_conversa(encomenda):
    """Um contacto novo, sem telefone e sem conversa, fica com esta encomenda."""
    contacto = um("/*q:contacto-novo*/ INSERT INTO platform.contacts (tenant_id) VALUES ('%s') RETURNING contact_id;" % TENANT)
    sql("/*q:muda-de-contacto*/ UPDATE platform.orders_mirror SET contact_id = '%s' WHERE tenant_id = '%s' AND id = '%s';"
        % (contacto, TENANT, encomenda))
    return contacto


def tres_que_expiram(cliente):
    dele = [encomendar_em_numerario(cliente, n)[0] for n in (1, 2)]
    alheia, _ = encomendar_em_numerario(cliente, 3)
    contacto = sem_conversa(alheia[0])
    if um("/*q:mudanca*/ " + A_ESPERA_DA_MUDANCA) == "t":
        passou = esperar(lambda: um("/*q:mudanca*/ " + A_ESPERA_DA_MUDANCA) == "f", 660)
        exigir("a hora mudou", bool(passou), "o relogio da base nao passou das oito")
    desde = um("/*q:relogio*/ SELECT clock_timestamp();")
    de_noite = um("/*q:hora*/ SELECT extract(hour FROM now() AT TIME ZONE 'Africa/Luanda') NOT BETWEEN 8 AND 19;") == "t"
    todas = [v[0] for v in (*dele, alheia)]
    lista = ", ".join("'%s'" % o for o in todas)
    sql("/*q:passa-o-prazo*/ UPDATE platform.payment_charges SET valid_until = now() - interval '20 minutes' "
        "WHERE tenant_id = '%s' AND order_id IN (%s) AND estado = 'emitida';" % (TENANT, lista))
    certo = esperar(lambda: um("/*q:fechadas*/ SELECT count(*) FROM platform.orders_mirror WHERE estado = 'expirada' "
                               "AND id IN (%s);" % lista) == "3", ESPERA_DO_EVENTO_S)
    exigir("as tres expiram", bool(certo), "uma encomenda ficou de pe", encomendas=todas)
    return dele, alheia[0], contacto, desde, de_noite


def medir_os_expirados_juntos():
    no_pay, no_agr = flag_do_pod("pay", "KAMBA_NUMERARIO"), flags_dos_pods("KAMBA_NUMERARIO")
    exigir("as flags", no_pay == "ligada" and bool(no_agr) and set(no_agr) == {"ligada"}, "falta uma flag",
           pay=no_pay, agr=no_agr)
    antes = definicoes_de_pagamento()[NUMERARIO]
    cliente = Cliente()
    cliente.consentir("ola")
    ids = []
    try:
        gravar_numerario(True)
        dele, alheia, contacto, desde, de_noite = tres_que_expiram(cliente)
        ids = [v[0] for v in dele]
        fim = "guardado" if de_noite else "enviado"
        esperar(lambda: [a and a[0] for a in os_avisos(ids)] == [fim, fim], ESPERA_DO_EVENTO_S)
        time.sleep(SOSSEGO_DO_AVISO_S)
        vistos, textos = os_avisos(ids), os_expirados(cliente, desde)
        if de_noite:
            exigir("de noite nada sai", textos == [] and all(a == ["guardado", "horas_de_silencio", "08:00"] for a in vistos),
                   "saiu um aviso, ou nao ficou para as oito", avisos=vistos, mensagens=len(textos))
        else:
            exigir("de dia uma so mensagem", len(textos) == 1 and all(v[1] in textos[0] for v in dele),
                   "nao foi uma mensagem com os dois pedidos", avisos=vistos, mensagens=len(textos))
        esperar(lambda: os_avisos([alheia])[0] is not None, ESPERA_DO_EVENTO_S)
        exigir("sem conversa fica por avisar", os_avisos([alheia])[0] == ["por_avisar", "sem_conversa", ""],
               "a loja nao ve que falta avisar", aviso=os_avisos([alheia])[0])
        mortos = um("/*q:mortos*/ SELECT count(*) FROM platform.events_dlq WHERE tipo = 'order.expired' "
                    "AND envelope->'payload'->>'order_id' IN (%s);" % ", ".join("'%s'" % o for o in [*ids, alheia]))
        exigir("nada na fila de mortos", mortos == "0", "um aviso esgotou as tentativas", entradas=mortos)
    finally:
        with a_repor():
            # Primeiro repoe a loja: o que vem a seguir le a base, e pode levantar.
            repor_o_numerario(antes)
            if ids and not DEIXAR_SAIR:
                sql("/*q:calar*/ UPDATE platform.held_notices SET estado = 'calado', motivo = 'ja_nao_e_verdade' "
                    "WHERE estado = 'guardado' AND order_id IN (%s);" % ", ".join("'%s'" % o for o in ids))
            # Um contacto com encomenda nao se apaga (chaves estrangeiras).
            if encomendas(cliente):
                clientes.remove(cliente)
                emitir("fica na loja de ensaio", True, contact_id=cliente.contacto, encomendas=encomendas(cliente))


#: Depois de o aviso chegar ao fim, quanto se espera por um segundo que nao devia vir.
SOSSEGO_DO_AVISO_S = 20
'''


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--deixar-sair", action="store_true",
                            help="de noite, nao calar os avisos no fim, para se ler de manha a que horas sairam")


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], deixar_sair: bool = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("expirados-juntos: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_expirados_juntos()\n")
    pecas = stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO + f"\nDEIXAR_SAIR = {deixar_sair!r}\n" + MEDICAO
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, opcoes.deixar_sair)
    return valores.correr_no_no(transporte, texto, tempo=TEMPO_S)
