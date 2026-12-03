"""As leituras da base do guiao da compra real (KAM-281). Correm **dentro** do cluster.

O anfitriao manda este ficheiro inteiro a um `Job` na imagem da base, em `python -c`,
pela `PilhaDoCluster` do KAM-294: as credenciais leem-se do Secret do no e nao passam
por esta maquina. Por isso o ficheiro nao importa nada de `tools/`: so a biblioteca
padrao e o `db/ligacao.py`, que a imagem da base traz em `/app/db`.

    python -c "<este ficheiro>" inicio
    python -c "<este ficheiro>" medir <desde> <sal>

**So leitura, e sem o dono da base.** Duas ligacoes, cada uma numa transaccao `READ ONLY`
(ver `PAPEIS`). O `READ ONLY` e da base, e nao desta promessa: um `CREATE` ou um `INSERT`
la dentro recusa com `25006` (medido, anexo do KAM-281 §3).

**O que sai.** Identificadores internos, contagens, instantes, estados e booleanos.
Nunca a referencia: sai o `sha256` dela com um sal que o anfitriao gera por medicao, e o
anfitriao compara-o com o da referencia que quem testa viu no telemovel e grava so o
booleano. Nunca um texto de mensagem, nem o identificador do numero ou do contacto na
Meta. O `contact_id` e interno, mas e de uma pessoa: sai so a contagem.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys

#: Os papeis das leituras, e nenhum e o dono, que o `db/ligacao.py` reserva ao
#: `bootstrap.py`. Medido contra a base migrada (anexo §3): o `kamba_batch` (com
#: `BYPASSRLS`) le tudo menos a `agent_replies`, que e so do `kamba_app`; esse le-a com o
#: contexto do *tenant* da loja, pela RLS. As quatro consultas da `agent_replies` vao pelo
#: segundo, e o resto pelo primeiro.
PAPEIS = ("batch", "app")

#: O *tenant* e o dono da loja ficticia do KAM-276 (`db/loja_staging.py`, `TENANT` e
#: `DONO`). Um ensaio confere que sao os mesmos valores la e aqui.
TENANT = "00000000-0000-4000-8000-000000276001"
DONO = "00000000-0000-4000-8000-000000276005"

#: O aviso de paga ao cliente, pelo `order.paid` (KAM-284). O texto e o do AGR
#: (`services/agr/src/kamba_agr/eventos/handlers.py`, `TEXTOS`), e o *template* e o tipo
#: com `_` (`template_do_evento`). Um ensaio confere o texto contra o ficheiro do AGR.
TEXTO_DE_PAGA = "O seu pagamento foi confirmado. Vamos preparar o seu pedido."
TEMPLATE_DE_PAGA = "order_paid"

#: O sufixo da chave do reenvio unico do Outbound (`packages/core-ts/src/resposta/efeito.ts`,
#: `chaveDoReenvio`, KAM-227): uma resposta pode dar duas mensagens a Meta.
REENVIO = ":reenvio"

#: Os estados de uma mensagem que a Meta aceitou (`outbound_messages.state`).
ACEITES = ("sent", "delivered", "read")

SQL_AGORA = "SELECT now()"

SQL_STOCK = (
    "SELECT sku, stock_quantidade, stock_reservada FROM platform.offer_terms "
    " WHERE tenant_id = %s AND deleted_at IS NULL ORDER BY sku"
)

SQL_ENCOMENDAS = (
    "SELECT id::text, contact_id::text, estado, criado_at, paga_at, paga_via, lines_snapshot "
    "  FROM platform.orders_mirror WHERE tenant_id = %s AND criado_at >= %s ORDER BY criado_at"
)

#: A primeira mensagem do cliente ao numero da loja, como o GWY a registou.
SQL_PRIMEIRA_ENTRADA = (
    "SELECT min(e.recebido_at), count(*) FROM platform.inbound_events e "
    "  JOIN platform.tenant_channels ch ON ch.phone_number_id = e.phone_number_id "
    " WHERE ch.tenant_id = %s AND e.kind = 'message' AND e.recebido_at >= %s"
)

#: A primeira resposta pelo WhatsApp depois dela: quando o AGR a gravou, quando o Outbound
#: a deu a Meta (`entregue_at`) e quando a Meta disse que chegou ao telemovel
#: (`delivered_at`, pelos estados que o `worker-canal` ingere), pela chave ou pelo reenvio.
SQL_PRIMEIRA_RESPOSTA = (
    "SELECT r.criado_at, r.entregue_at, "
    "       (SELECT min(o.delivered_at) FROM platform.outbound_messages o "
    "         WHERE o.tenant_id = r.tenant_id AND o.idempotency_key IN (r.chave, r.chave || %s)) "
    "  FROM platform.agent_replies r "
    " WHERE r.tenant_id = %s AND r.canal = 'whatsapp' AND r.criado_at >= %s ORDER BY r.criado_at LIMIT 1"
)

#: Quantas pessoas falaram com a loja pelo WhatsApp na janela, sem o dono. So quem testa.
SQL_CONTACTOS = (
    "SELECT count(DISTINCT contact_id) FROM platform.agent_replies "
    " WHERE tenant_id = %s AND canal = 'whatsapp' AND contact_id <> %s AND criado_at >= %s"
)

SQL_COBRANCAS = (
    "SELECT id::text, referencia, estado, provider, metodo, motivo_falha FROM platform.payment_charges "
    " WHERE tenant_id = %s AND order_id = %s ORDER BY criado_at"
)

SQL_LEDGER = (
    "SELECT tipo_evento, authn_method, decisao, count(*), min(recebido_at), min(ocorrido_at) "
    "  FROM platform.payment_events "
    " WHERE tenant_id = %s AND order_id = %s GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"
)

SQL_CADEIA = "SELECT count(*) FROM platform.verify_ledger_chain(%s)"

#: O `order.paid` da encomenda, no *outbox* e no arquivo: o mesmo `event_id` conta uma vez.
SQL_ORDER_PAID = (
    "SELECT count(DISTINCT event_id) FROM ("
    "  SELECT event_id FROM platform.events_outbox "
    "   WHERE tenant_id = %s AND tipo = 'order.paid' AND agregado_tipo = 'order' AND agregado_id = %s"
    "  UNION ALL"
    "  SELECT event_id FROM platform.events_log "
    "   WHERE tenant_id = %s AND tipo = 'order.paid' AND agregado_tipo = 'order' AND agregado_id = %s"
    ") x"
)

#: A referencia da cobranca paga, no texto ou nos parametros do *template* de uma
#: resposta a quem fez a encomenda. **Sem espacos dos dois lados:** o AGR mostra-a em
#: grupos de tres, como o Multicaixa (`referencia_display`, KAM-284), e a cobranca guarda
#: so os digitos. So a contagem sai.
SQL_REFERENCIA_NA_MENSAGEM = (
    "SELECT count(*) FROM platform.agent_replies "
    " WHERE tenant_id = %s AND contact_id = %s AND criado_at >= %s "
    "   AND (position(%s IN regexp_replace(coalesce(texto, ''), '\\s', '', 'g')) > 0 "
    "        OR position(%s IN regexp_replace(coalesce(template_parametros::text, ''), '\\s', '', 'g')) > 0)"
)

#: Os avisos de paga a quem fez a encomenda: as respostas gravadas, e as mensagens que a
#: Meta aceitou por cada uma (a chave e o reenvio). Um aviso gravado com dois envios
#: aceites chega duas vezes ao telemovel.
SQL_AVISOS_DE_PAGA = (
    "SELECT count(*), coalesce(sum((SELECT count(*) FROM platform.outbound_messages o "
    "        WHERE o.tenant_id = r.tenant_id AND o.idempotency_key IN (r.chave, r.chave || %s) "
    "          AND o.state IN ('sent', 'delivered', 'read'))), 0) "
    "  FROM platform.agent_replies r "
    " WHERE r.tenant_id = %s AND r.contact_id = %s AND r.criado_at >= %s "
    "   AND (r.texto = %s OR r.template_nome = %s)"
)

#: Qualquer chamada a um modelo registada, de qualquer *tenant*: nesta onda nenhum passo
#: da compra chama um, e o *screening* do catalogo corre no `semear`, antes da corrida.
SQL_LLM = "SELECT count(*) FROM dat.llm_call_log WHERE ts >= %s"

SQL_TRANSFERENCIAS = (
    "SELECT count(*) FILTER (WHERE ts >= %s), count(*) FROM platform.v_transfer_audit WHERE tenant_id = %s"
)

SQL_AUDITORIA = (
    "SELECT action, count(*) FROM platform.audit_log "
    " WHERE tenant_id = %s AND criado_at >= %s GROUP BY action ORDER BY action"
)

SQL_SAIDAS = (
    "SELECT state, count(*), count(error_code) FROM platform.outbound_messages "
    " WHERE tenant_id = %s AND created_at >= %s GROUP BY state ORDER BY state"
)


def _iso(instante: datetime.datetime | None) -> str | None:
    if instante is None:
        return None
    return instante.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _segundos(depois: datetime.datetime | None, antes: datetime.datetime | None) -> float | None:
    if depois is None or antes is None:
        return None
    return round((depois - antes).total_seconds(), 3)


def resumo(referencia: str, sal: str) -> str:
    """O `sha256` da referencia sem espacos, com o sal da medicao. O anfitriao faz o mesmo."""
    return hashlib.sha256((sal + "".join(referencia.split())).encode()).hexdigest()


def _linhas(cursor, sql: str, *args) -> list:
    cursor.execute(sql, args)
    return list(cursor.fetchall())


def _um(cursor, sql: str, *args):
    return _linhas(cursor, sql, *args)[0]


def stock(cursor) -> dict:
    """O disponivel de cada SKU da loja: a quantidade declarada menos a reservada."""
    return {
        sku: {"quantidade": q, "reservada": r, "disponivel": None if q is None else q - r}
        for sku, q, r in _linhas(cursor, SQL_STOCK, TENANT)
    }


def inicio(cursor) -> dict:
    """O instante da base e o stock, antes de quem testa mandar a primeira mensagem."""
    return {"desde": _iso(_um(cursor, SQL_AGORA)[0]), "tenant_id": TENANT, "stock": stock(cursor)}


def _quantidades(linhas) -> dict[str, int]:
    """`sku -> qty` do `lines_snapshot`. Uma forma que nao se le fica de fora."""
    if isinstance(linhas, str):
        linhas = json.loads(linhas)
    somas: dict[str, int] = {}
    for linha in linhas if isinstance(linhas, list) else []:
        if isinstance(linha, dict) and isinstance(linha.get("sku"), str) and isinstance(linha.get("qty"), int):
            somas[linha["sku"]] = somas.get(linha["sku"], 0) + linha["qty"]
    return somas


def medir(cursor, desde_texto: str, sal: str, conversa=None) -> dict:
    """Tudo o que o anfitriao classifica. `conversa` le a `agent_replies` (o `kamba_app`)."""
    conversa = cursor if conversa is None else conversa
    desde = datetime.datetime.fromisoformat(desde_texto.replace("Z", "+00:00"))
    fim = _um(cursor, SQL_AGORA)[0]
    entrada, entradas = _um(cursor, SQL_PRIMEIRA_ENTRADA, TENANT, desde)
    resposta = _linhas(conversa, SQL_PRIMEIRA_RESPOSTA, REENVIO, TENANT, entrada) if entrada is not None else []
    gravada, aceite, chegou = resposta[0] if resposta else (None, None, None)
    encomendas = _linhas(cursor, SQL_ENCOMENDAS, TENANT, desde)
    medido: dict = {
        "desde": _iso(desde),
        "fim": _iso(fim),
        "tenant_id": TENANT,
        "entradas": entradas,
        "contactos": _um(conversa, SQL_CONTACTOS, TENANT, DONO, desde)[0],
        "resposta": {
            "gravada_s": _segundos(gravada, entrada),
            "aceite_pela_meta_s": _segundos(aceite, entrada),
            "entregue_no_telemovel_s": _segundos(chegou, entrada),
        },
        "encomendas": len(encomendas),
        "chamadas_a_modelos": _um(cursor, SQL_LLM, desde)[0],
        "saidas": {estado: {"mensagens": n, "com_erro": e} for estado, n, e in _linhas(cursor, SQL_SAIDAS, TENANT, desde)},
        "auditoria": {accao: n for accao, n in _linhas(cursor, SQL_AUDITORIA, TENANT, desde)},
        "stock": stock(cursor),
    }
    janela, total = _um(cursor, SQL_TRANSFERENCIAS, desde, TENANT)
    medido["v_transfer_audit"] = {"na_janela": janela, "da_loja": total}
    if len(encomendas) != 1:
        return medido
    order_id, contact_id, estado, criado_at, paga_at, paga_via, linhas = encomendas[0]
    cobrancas = _linhas(cursor, SQL_COBRANCAS, TENANT, order_id)
    ledger = _linhas(cursor, SQL_LEDGER, TENANT, order_id)
    recebidos = [r for r in ledger if r[0] == "pagamento_recebido"]
    recebido = min((r[4] for r in recebidos if r[4] is not None), default=None)
    ocorrido = min((r[5] for r in recebidos if r[5] is not None), default=None)
    # So a referencia da cobranca paga: quem testa pode ter visto a de uma tentativa falhada.
    pagas = [c[1] for c in cobrancas if c[2] == "paga" and c[1]]
    avisos, envios = _um(conversa, SQL_AVISOS_DE_PAGA, REENVIO, TENANT, contact_id, desde, TEXTO_DE_PAGA,
                         TEMPLATE_DE_PAGA)
    medido["encomenda"] = {
        "order_id": order_id,
        "estado": estado,
        "paga_via": paga_via,
        "quantidades": _quantidades(linhas),
        "criada_desde_a_entrada_s": _segundos(criado_at, entrada),
        "paga_desde_o_pagamento_s": _segundos(paga_at, recebido),
        "paga_desde_o_facilitador_s": _segundos(paga_at, ocorrido),
        "cobrancas": [
            {"charge_id": c[0], "estado": c[2], "provider": c[3], "metodo": c[4], "motivo_falha": c[5],
             "elos_partidos": _um(cursor, SQL_CADEIA, c[0])[0]}
            for c in cobrancas
        ],
        "referencias_pagas": [resumo(r, sal) for r in pagas],
        "referencia_na_mensagem": any(
            _um(conversa, SQL_REFERENCIA_NA_MENSAGEM, TENANT, contact_id, desde, d, d)[0] > 0
            for d in ("".join(r.split()) for r in pagas)
        ),
        "ledger": [
            {"tipo_evento": t, "authn_method": a, "decisao": d, "eventos": n} for t, a, d, n, _, _ in ledger
        ],
        "order_paid": _um(cursor, SQL_ORDER_PAID, TENANT, order_id, TENANT, order_id)[0],
        "avisos_de_paga": avisos,
        "avisos_de_paga_enviados": envios,
    }
    return medido


def ler(passo: str, argumentos: list[str], ligar=None) -> dict:
    """Uma transaccao so de leitura por papel, e o passo pedido. As ligacoes fecham sempre."""
    if ligar is None:
        sys.path.insert(0, "/app/db")
        import ligacao

        ligar = ligacao.ligar
    conexoes = {}
    try:
        cursores = {}
        for papel in PAPEIS:
            conexoes[papel] = ligar(papel)
            cursor = conexoes[papel].cursor()
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '30s'")
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (TENANT,))
            cursores[papel] = cursor
        if passo == "inicio" and not argumentos:
            return inicio(cursores["batch"])
        if passo == "medir" and len(argumentos) == 2:
            return medir(cursores["batch"], argumentos[0], argumentos[1], conversa=cursores["app"])
        raise SystemExit(f"compra_real: passo desconhecido: {passo}")
    finally:
        for conexao in conexoes.values():
            conexao.rollback()
            conexao.close()


def principal(argv: list[str], ambiente=os.environ, por_ficheiro: bool = "__file__" in globals(), ler_=ler) -> int:
    """Dentro de um Pod, e so por `python -c`: o ficheiro em disco nao e uma porta."""
    if por_ficheiro or not ambiente.get("KUBERNETES_SERVICE_HOST"):
        print("compra_real: as leituras correm num Pod, pelo comando no anfitriao", file=sys.stderr)
        return 2
    if ambiente.get("KAMBA_DB_HOST") != "postgres":
        print("compra_real: KAMBA_DB_HOST nao e o da pilha", file=sys.stderr)
        return 2
    if not argv:
        return 2
    print(json.dumps(ler_(argv[0], argv[1:]), default=str))
    return 0


if __name__ == "__main__":
    sys.exit(principal(sys.argv[1:]))
