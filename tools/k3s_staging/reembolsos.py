"""As devolucoes e o extracto do banco em `staging` (KAM-404): do pagamento a mais a encomenda `reembolsada`.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas do painel da `stock` (cerca de dois minutos).
**Deixa linhas na loja de ensaio que a base nao deixa apagar**: um contacto sintetico, uma encomenda, tres casos
resolvidos e tres entradas do extracto. O stock do artigo volta ao de antes.

1. a flag esta ligada no COM e no painel, e o consumidor dos reembolsos tem as duas subscricoes;
2. um cliente sintetico encomenda, e a encomenda fica paga;
3. um segundo pagamento da mesma encomenda abre um caso; o dono devolve-o, o PAY fecha-o, e a encomenda continua paga;
4. o dono carrega o extracto: a transferencia com o numero da encomenda associa-se sozinha, a que ninguem
   identifica fica na lista, e a que o dono diz ser a mais abre um caso que ele devolve; as tres ficam auditadas;
5. o pagamento da encomenda e para devolver: o dono devolve, e ela chega a `reembolsada`.

**Limites.** Os dois pagamentos sao eventos escritos na base por este guiao, e nao confirmacoes de um dono no
WhatsApp: nada passa pelo ledger nem por um PSP. O WhatsApp recusa uma segunda confirmacao da mesma encomenda; um
pagamento manual a mais chega a loja pelo extracto, que e o passo 4. As accoes do dono sao as chamadas que o painel faz ao COM: a pagina
nao se abre. O dono da loja de ensaio pode receber os avisos de uma encomenda verdadeira.

`python -m k3s_staging --root .. reembolsos --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-404"
ARTIGO = "stg-cabo"
# Sempre dez algarismos: com nove a comecar por 9, o COM le um telemovel e recusa a referencia.
DEZ = "%010d" % int(TRACO[:8], 16)
TIPOS_DO_PAY = ("order.refund_requested", "order.refund_resolved")


def no_com_como(tipo, rota, **corpo):
    corpo.update(actor={"kind": tipo, "id": ACTOR}, trace_id="medicao-" + TRACO)
    feito = no_pod("onboarding-web", NODE_COM, json.dumps({"rota": rota, "tenant": TENANT, "corpo": corpo}))
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o Pod do painel nao respondeu (codigo %d)" % feito.returncode)
    if r["http"] != 200:
        raise Falhou("o COM recusou %s (HTTP %s)" % (rota, r["http"]))
    return r["corpo"]["valor"]


def estado_da(encomenda):
    return um("/*q:estado*/ SELECT estado FROM platform.orders_mirror WHERE id = '%s';" % encomenda)


def exigir_estado(rotulo, encomenda, estado):
    visto = esperar(lambda: estado_da(encomenda) == estado, 90)
    if not visto:
        # Um pagamento por tratar ainda baixa o stock depois do `repor`: o lote nao mede por cima.
        POR_REPOR.append("pagamento")
    exigir(rotulo, visto, "a encomenda nao chegou a " + estado, order_id=encomenda, estado=estado_da(encomenda))


def pagar_pelo_pay(encomenda):
    """Os dois factos que o `pay` escreve quando entra o dinheiro: sem eles a encomenda nao fica paga (KAM-044)."""
    facto = ("SELECT f.estado_novo FROM platform.payment_charges c CROSS JOIN LATERAL platform.append_payment_event(c.id, '%s', "
             "c.account_id, c.amount_minor, 'consulta', true, '%s', NULL, 'provider', NULL, 'medicao-404-%s', '{}', NULL) f "
             "WHERE c.order_id = '%s';")
    linhas = sql("/*q:pagar*/ " + dar_tempo("o.id = '%s'" % encomenda)
                 + "BEGIN; SET LOCAL application_name = 'pay'; SET LOCAL app.tenant_id = '%s'; " % TENANT
                 + "".join(facto % (tipo, decisao, TRACO, encomenda)
                           for tipo, decisao in (("pagamento_recebido", "informativo"), ("pagamento_confirmado", "aceite")))
                 + " COMMIT;")
    exigir("o registo aceita o dinheiro", linhas[-1:] == [["paga"]], "a cobranca nao ficou paga", order_id=encomenda, estados=linhas)


def pagar_outra_vez(encomenda, total):
    """So o evento: a encomenda ja esta paga, e o que se mede e o caso que ele abre."""
    payload = json.dumps({"order_id": encomenda, "valor_minor": int(total), "currency": "AOA",
                          "autenticacao": {"authn_method": "manual", "authn_ok": True}})
    sql("/*q:pagar*/ " + dar_tempo("o.id = '%s'" % encomenda) + "SELECT platform.evt_emitir('payment.manual_confirmed', 1::smallint, '%s'::uuid, 'order', '%s', "
        "'%s'::jsonb, p_produtor => '%s');" % (TENANT, encomenda, payload, ACTOR))


def casos(encomenda):
    return [c for c in no_com("/internal/refund-cases")["casos"] if c["orderId"] == encomenda]


def caso_novo(rotulo, encomenda, motivo):
    novos = esperar(lambda: [c for c in casos(encomenda) if c["motivo"] == motivo and c["desfecho"] is None], 90)
    exigir(rotulo, len(novos or []) == 1, "nao ha um caso por resolver", order_id=encomenda, do_caso=motivo,
           casos=[c["id"] for c in novos or []])
    return novos[0]["id"]


def devolver(rotulo, caso):
    r = no_com("/internal/resolve-refund", refund_case_id=caso, desfecho="reembolsado", motivo_da_falha=None,
               prova_ref="404-" + DEZ)
    fechado = esperar(lambda: um("/*q:caso*/ SELECT estado FROM platform.refund_cases WHERE id = '%s';" % caso)
                      == "concluido", 90)
    exigir(rotulo, r["feito"] and fechado, "o caso nao fechou", refund_case_id=caso, recusa=r.get("motivo"))


def medir_o_extracto(encomenda, numero, total):
    hoje = um("/*q:hoje*/ SELECT to_char(now() AT TIME ZONE 'Africa/Luanda', 'DD/MM/YYYY');")
    # So algarismos: a referencia nao aceita quatro letras seguidas, e o traco e hexadecimal.
    solta, a_mais = ("404%d-%s" % (n, DEZ) for n in (1, 2))
    kz = "%d,%02d" % divmod(int(total), 100)
    linhas = ["data;valor_kz;referencia", "%s;%s;%s" % (hoje, kz, numero), "%s;1,01;%s" % (hoje, solta),
              "%s;1,02;%s" % (hoje, a_mais)]
    r = no_com("/internal/import-bank-statement", conteudo_base64=base64.b64encode("\n".join(linhas).encode()).decode())
    exigir("o extracto entra", r.get("aceite") and (r["novas"], r["associadas"]) == (3, 1),
           "nao entraram tres com uma associada", novas=r.get("novas"), associadas=r.get("associadas"),
           recusadas=r.get("recusadas"))
    lista = {e["referencia"]: e for e in no_com("/internal/bank-entries")["entradas"]}
    por_tratar = [lista[x] for x in (solta, a_mais) if x in lista]
    exigir("as transferencias sem dono", [e["estado"] for e in por_tratar] == ["por_associar"] * 2,
           "nao ficaram na lista", entradas=[e["id"] for e in por_tratar])
    fora, excedente = (no_com("/internal/settle-bank-entry", bank_entry_id=e["id"], versao=e["versao"],
                              destino=destino, numero_publico=de)
                       for e, destino, de in zip(por_tratar, ("fora", "excedente"), (None, numero)))
    exigir("o dinheiro a mais do extracto", excedente["feito"], "nao abriu a devolucao", recusa=excedente.get("motivo"))
    devolver("o excedente do extracto devolvido",
             caso_novo("o excedente do extracto abre um caso", encomenda, "pagamento_duplicado"))
    auditadas = int(um("/*q:auditoria*/ SELECT count(*) FROM platform.audit_log WHERE tenant_id = '%s' AND "
                       "action = 'bank_entry.settle' AND actor_id = '%s' AND criado_at >= '%s';"
                       % (TENANT, ACTOR, COMECO)) or 0)
    exigir("a associacao auditada", fora["feito"] and auditadas == 3, "a accao ou o registo falhou", auditadas=auditadas)


def medir_os_reembolsos():
    global COMECO
    COMECO = um("/*q:relogio*/ SELECT clock_timestamp();")
    flags = {s: flag_do_pod(s, "COM_REEMBOLSOS_DO_DONO") for s in ("com", "onboarding-web")}
    subscritos = sorted(l[0] for l in sql("/*q:subscricoes*/ SELECT tipo FROM platform.evt_subscricoes "
                                          "WHERE consumer = 'com_reembolsos' AND activo ORDER BY tipo;"))
    exigir("a flag e o consumidor", set(flags.values()) == {"1"} and subscritos == sorted(TIPOS_DO_PAY),
           "a flag esta desligada, ou falta uma subscricao", flags=flags, subscritos=subscritos)
    antes = {ARTIGO: oferta(ARTIGO)["stockQuantidade"]}
    if not antes[ARTIGO]:
        raise Falhou("inconclusivo: %s sem stock declarado" % ARTIGO)
    cliente = Cliente()
    cliente.consentir("ola")
    rascunho = {"contact_id": cliente.contacto, "draft_id": "medicao-404-" + TRACO, "draft_version": 1,
                "entrega_modo": "levantamento", "linhas": [{"sku": ARTIGO, "qty": 1}]}
    v = no_com_como("agente", "/internal/propose-cart", **rascunho)
    encomenda = no_com_como("agente", "/internal/create-order", cart_id=v["cart_id"],
                            total_esperado_minor=v["total_minor"], **rascunho)["orderId"]
    # Com a encomenda escrita o contacto ja nao se apaga, e a limpeza do G2 parava nele.
    clientes.remove(cliente)
    emitir("fica na loja", True, order_id=encomenda, contact_id=cliente.contacto)
    try:
        exigir_estado("a encomenda espera o pagamento", encomenda, "aguarda_pagamento")
        pagar_pelo_pay(encomenda)
        exigir_estado("a encomenda paga", encomenda, "paga")
        pagar_outra_vez(encomenda, v["total_minor"])
        devolver("o duplicado devolvido", caso_novo("o duplicado abre um caso", encomenda, "pagamento_duplicado"))
        exigir_estado("a encomenda continua paga", encomenda, "paga")
        numero, versao = sql("/*q:numero*/ SELECT numero_publico, version FROM platform.orders_mirror "
                             "WHERE id = '%s';" % encomenda)[0]
        medir_o_extracto(encomenda, numero, v["total_minor"])
        no_com("/internal/transition", order_id=encomenda, para="reembolso_pendente", expected_version=int(versao),
               causa="medicao_kam_404")
        devolver("o pagamento devolvido", caso_novo("o pedido abre um caso", encomenda, "disputa"))
        exigir_estado("a encomenda reembolsada", encomenda, "reembolsada")
    finally:
        with a_repor():
            repor(antes, {ARTIGO: antes[ARTIGO] - 1})
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("reembolsos: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_os_reembolsos()\n")
    # A `stock` primeiro: as chamadas do painel ao COM sao as dela, e o ACTOR daqui fica por cima.
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=1200)
