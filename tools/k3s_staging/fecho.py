"""O fim de uma medicao que compra: entrega o que pagou, pela porta do painel (KAM-528).

Uma encomenda paga ha sete dias e nunca entregue e um sinal `nao_entrega`, e a escada de risco acaba por limitar a loja de
ensaio, que deixa de aceitar produtos. Este texto entra no guiao pela `stock.MEDICAO`, que todas as que compram trazem, e corre
antes da limpeza, passe ou falhe a medicao. Usa o que o CORPO da `jornada` define.
"""

from __future__ import annotations

ENTREGA = r'''
# No Pod do painel, pelo lancador: a chamada que o painel faz ao COM. A credencial nunca sai do Pod.
NODE_COM = """
let t = '';
for await (const p of process.stdin) t += p;
const e = JSON.parse(t);
const r = await fetch(process.env.ONBOARDING_COM_INTERNO_URL.replace(/\\/+$/, '') + e.rota, {
  method: 'POST', signal: AbortSignal.timeout(15000), body: JSON.stringify(e.corpo),
  headers: { 'content-type': 'application/json', 'x-kamba-tenant': e.tenant,
             'x-kamba-interno': process.env.KAMBA_SECRET_COM_INTERNAL_TOKEN },
});
process.stdout.write(JSON.stringify({ http: r.status, corpo: await r.json() }));
"""

A_PREPARAR = ("em_preparacao", "em_conferencia", "pronta")
#: *Proposta*: o `com-pagamentos` marca a encomenda como paga segundos depois de o pagamento se confirmar.
ESPERA_DO_PAGO = 60


#: O que a loja resolve antes de a encomenda andar, se uma medicao parou a meio: a consulta, a rota e o corpo dela.
POR_RESOLVER = {
    "artigo_em_falta": ("SELECT id FROM platform.order_missing_items WHERE order_id = '%s' AND resolucao IS DISTINCT FROM 'loja_resolveu';",
                        "/internal/resolve-missing-item", lambda i: {"falta_id": i}),
    "cancelamento_pedido": ("SELECT id FROM platform.order_cancel_requests WHERE order_id = '%s' AND decisao IS NULL;",
                            "/internal/resolve-cancellation", lambda i: {"cancelamento_id": i, "aceite": False}),
}


def por_marcar_como_pagas(lista):
    """As que ja se confirmaram, pela cobranca ou pelo evento que duas medicoes escrevem sem ela, e ainda nao estao `paga`."""
    return int(um("/*q:por_marcar_como_pagas*/ SELECT count(*) FROM platform.orders_mirror o WHERE o.tenant_id = '%s' "
                  "AND o.contact_id IN (%s) AND o.estado IN ('aguarda_pagamento', 'pendente_confirmacao') AND (EXISTS (SELECT 1 "
                  "FROM platform.payment_charges c WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id AND c.estado = 'paga') "
                  "OR EXISTS (SELECT 1 FROM platform.events_outbox e WHERE e.tenant_id = o.tenant_id "
                  "AND e.tipo = 'payment.manual_confirmed' AND e.envelope->'payload'->>'order_id' = o.id::text));" % (TENANT, lista)) or 0)


def pagas_por_entregar(lista):
    """As que a escada de risco conta ao fim de sete dias (`SQL_NAO_ENTREGUES`): `paga`, e nunca entregues."""
    return [l[0] for l in sql("/*q:pagas_por_entregar*/ SELECT o.id FROM platform.orders_mirror o WHERE o.tenant_id = '%s' "
                              "AND o.contact_id IN (%s) AND o.estado = 'paga' AND o.entregue_at IS NULL "
                              "AND o.deleted_at IS NULL ORDER BY o.criado_at;" % (TENANT, lista))]


def pelo_painel(rota, corpo):
    """`(o que o COM respondeu, porque recusou)`: um dos dois vem vazio."""
    corpo = dict(corpo, actor={"kind": "dono", "id": "medicao-KAM-528"}, trace_id="medicao-" + TRACO)
    feito = no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return None, "o painel nao respondeu"
    valor = r["corpo"].get("valor") or {}
    if r["http"] != 200 or not valor.get("feito"):
        return None, valor.get("motivo") or "HTTP %s" % r["http"]
    return valor, ""


def entregar(encomenda):
    """Os passos que a loja da no painel, do que falta ate `entregue`. Devolve porque parou, ou vazio."""
    resolvidas = set()
    for _ in range(8):
        estado, modo, preparada, vp, entrega, ve = sql(
            "/*q:andamento*/ SELECT o.estado, o.entrega_modo, coalesce(p.estado, ''), coalesce(p.version, 0), "
            "coalesce(d.estado, ''), coalesce(d.version, 0) FROM platform.orders_mirror o "
            "LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id "
            "LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id "
            "WHERE o.tenant_id = '%s' AND o.id = '%s';" % (TENANT, encomenda))[0]
        if estado == "entregue":
            return ""
        if preparada != "pronta":
            passo = {"preparacao": A_PREPARAR[A_PREPARAR.index(preparada) + 1 if preparada else 0], "expected_version": int(vp)}
        elif modo == "levantamento" or entrega in ("em_transito", "entregue"):
            passo = {"entrega": "entregue", "recebido_por": "cliente", "expected_version": int(ve)}
        else:
            passo = {"entrega": "em_transito", "expected_version": int(ve)}
        _, porque = pelo_painel("/internal/transition", dict(passo, order_id=encomenda))
        if porque in POR_RESOLVER and porque not in resolvidas:
            resolvidas.add(porque)
            consulta, rota, corpo = POR_RESOLVER[porque]
            for (i,) in sql("/*q:por_resolver*/ " + consulta % encomenda):
                pelo_painel(rota, corpo(i))
        elif porque:
            return porque
    return "nao chegou a entregue"


def entregar_o_pago():
    """O que os contactos desta corrida pagaram. O cliente e o unico avisado, e e ficticio. `False` se alguma ficou por entregar."""
    if not nascidos:
        return True
    lista = ", ".join("'%s'" % c for c in nascidos)
    esperar(lambda: por_marcar_como_pagas(lista) == 0, ESPERA_DO_PAGO)
    atrasadas, pagas = por_marcar_como_pagas(lista), pagas_por_entregar(lista)
    if not pagas and not atrasadas:
        return True
    recusas = {}
    for encomenda in pagas:
        porque = entregar(encomenda)
        if porque:
            recusas[encomenda] = porque
    certo = not recusas and not atrasadas
    emitir("as encomendas pagas entregues", certo, entregues=len(pagas) - len(recusas), recusas=recusas, por_marcar_como_pagas=atrasadas)
    return certo


AO_FIM.append(entregar_o_pago)
'''
