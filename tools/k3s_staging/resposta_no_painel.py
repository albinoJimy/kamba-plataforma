"""Um valor solto no WhatsApp depois de o dono confirmar no painel, em `staging` (KAM-525).

Ferramenta de medicao, nao gate: reusa o guiao do G2, a compra da `incompletos` e o dono ficticio da `jornada`.

1. as flags estao no `agr` e no `onboarding-web`, e a loja nao tem pagamentos por confirmar: com eles o valor solto
   leva outra resposta, e a medicao para antes de comprar, inconclusiva;
2. dois clientes compram o mesmo artigo por transferencia e dizem que pagaram: o dono recebe as duas perguntas;
3. o dono confirma a primeira pela rota do painel: a conversa dele diz que ja nao tem de escrever o valor;
4. escreve so o valor no WhatsApp: a segunda continua por confirmar, e ele le como dizer de que pedido fala;
5. escreve o numero do pedido e o valor: a segunda fica paga;
6. escreve o valor outra vez, sem nada a espera: ouve que ja respondeu no painel, e nada muda.

**Limites.** O dono e ficticio, e a pagina do painel nao se abre: chama-se a rota do AGR do Pod do painel, como ela. A parte de
um pagamento e a falta da segunda pessoa estao em `db/tests_agr/test_valor_depois_do_painel.py`. Um orcamento por responder
na loja de ensaio fica com o valor solto do passo 6, e reprova-o sem haver defeito.

**O que muda em `staging`.** Ficam **duas encomendas sinteticas** pagas do `stg-carregador`, com os contactos delas: a base nao
deixa apaga-las. Nao corras isto durante uma instalacao.

`python -m k3s_staging --root .. resposta-no-painel --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, consulta, conversa, incompletos, jornada, numerario, pagamento, stock, valores

TEMPO_S = 1200

MEDICAO = r'''
ACTOR = "medicao-KAM-525"

# No Pod do painel, pelo lancador: a chamada que a pagina do pagamento faz ao AGR. A credencial nunca sai do Pod.
NODE_AGR = """
let t = '';
for await (const p of process.stdin) t += p;
const r = await fetch(process.env.KAMBA_AGR_URL.replace(/\\/+$/, '') + '/internal/painel/confirmar-pagamento', {
  method: 'POST', signal: AbortSignal.timeout(20000), body: t,
  headers: { 'content-type': 'application/json', 'x-kamba-interno': process.env.KAMBA_SECRET_AGR_PAINEL_TOKEN },
});
process.stdout.write(JSON.stringify({ http: r.status, corpo: await r.json() }));
"""


def confirmar_no_painel(numero, valor):
    import uuid
    feito = no_pod("onboarding-web", NODE_AGR, json.dumps(
        {"tenant_id": TENANT, "numero_publico": numero, "valor": str(valor // 100), "chave": str(uuid.uuid4())}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)
    return [r["http"], r["corpo"].get("outcome"), r["corpo"].get("decisao")]


def por_confirmar_na_loja():
    # A regra do `SQL_PENDENTES` do AGR, com a `_A_ESPERA_DA_LOJA` dos pagamentos incompletos.
    return [l[0] for l in sql(
        "/*q:por_confirmar_na_loja*/ SET app.tenant_id = '%s'; SELECT o.numero_publico FROM platform.owner_actions a "
        "JOIN platform.payment_charges c ON c.tenant_id = a.tenant_id AND a.ref = c.id::text "
        "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
        "WHERE a.tenant_id = '%s' AND a.tipo = 'confirmar_pagamento' AND a.estado = 'pendente' "
        "AND (c.estado = 'pendente_confirmacao' OR (c.estado = 'emitida' AND "
        "(SELECT s.situacao FROM platform.cobranca_situacao(c.id) s) = 'sem_resposta')) ORDER BY 1;" % (TENANT, TENANT))]


def a_espera_da_loja(cliente):
    vista = encomendar_por_transferencia(cliente, 1)
    escrever(cliente, "ja paguei")
    return exigir_igual("a espera da loja", cliente, vista, "pendente_confirmacao")


def medir_com(dono, primeiro, segundo):
    desde = agora()
    uma, outra = a_espera_da_loja(primeiro), a_espera_da_loja(segundo)
    valor = int(uma[5])
    exigir("o mesmo valor", int(outra[5]) == valor, "as duas encomendas tinham de custar o mesmo")
    perguntas = [bool(saida_com(dono, "pago o pedido " + v[1], desde)) for v in (uma, outra)]
    exigir("as duas perguntas", all(perguntas), "o dono nao recebeu as duas", recebidas=perguntas)

    desde = agora()
    dado = confirmar_no_painel(uma[1], valor)
    exigir("confirma no painel", dado == [200, "decidido", "confirma"], "o painel nao confirmou", resposta=dado)
    ditos = saida_com(dono, "Confirmou no painel", desde)
    exigir("a conversa sabe", len(ditos) == 1 and uma[1] in ditos[0] and kz(valor) not in ditos[0],
           "a pergunta continua a ser a ultima mensagem, ou o aviso diz o valor", avisos=len(ditos))

    r = escrever(dono, str(valor // 100))
    exigir("o valor solto nao confirma o outro", a_ultima(segundo)[4] == "pendente_confirmacao" and
           outra[1] + " <valor>" in r["texto"], "confirmou o pedido de outro cliente, ou nao disse como responder",
           reply_id=r["id"], encomenda=a_ultima(segundo))
    r = escrever(dono, "%s %d" % (outra[1], valor // 100))
    certa, vista = esperar_pela_ultima(segundo, lambda v: (v[2], v[4]) == ("paga", "paga"))
    exigir("com o numero confirma", certa and outra[1] in r["texto"], "a segunda nao ficou paga", reply_id=r["id"], encomenda=vista)
    r = escrever(dono, str(valor // 100))
    exigir("sem nada a espera", "respondeu no painel" in r["texto"] and uma[1] in r["texto"], "nao disse que ja respondeu",
           reply_id=r["id"])


def medir_a_resposta_no_painel():
    flags = {s: flag_do_pod(s, "KAMBA_CONFIRMAR_NO_PAINEL") for s in ("agr", "onboarding-web")}
    exigir("a flag", set(flags.values()) == {"ligada"}, "falta a flag num dos dois", flags=flags)
    faltam = por_confirmar_na_loja()
    exigir("a loja sem pagamentos por confirmar", not faltam,
           "inconclusivo: a loja tem %d por confirmar, e nada se comprou" % len(faltam), pedidos=faltam)
    primeiro, segundo = Cliente(), Cliente()
    with dono_desviado() as desvio:
        try:
            for c in (primeiro, segundo):
                c.consentir("ola")
            escrever(desvio.ficticio, "ola")
            medir_com(desvio.ficticio, primeiro, segundo)
        finally:
            with a_repor():
                for c in [c for c in (primeiro, segundo) if c.contacto and encomendas(c)]:
                    # Um contacto com encomenda nao se apaga (chaves estrangeiras), e fazia falhar a limpeza do outro.
                    # O que ficar por confirmar, recusa-o o `dono_desviado` antes de devolver o papel.
                    clientes.remove(c)
                    emitir("fica na loja de ensaio", True, contact_id=c.contacto, encomendas=encomendas(c))
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("resposta-no-painel: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_resposta_no_painel()\n")
    pecas = (stock.MEDICAO + carrinho.MEDICAO + consulta.MEDICAO + pagamento.MEDICAO + numerario.MEDICAO
             + incompletos.MEDICAO + MEDICAO)
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=TEMPO_S)
