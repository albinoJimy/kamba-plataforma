"""Os lembretes de marcacao em `staging` (KAM-438): saem depois de o processo que os marcou morrer.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. A vertical de Servicos nao
esta ligada, e por isso as marcacoes sao da medicao: um servico, um recurso e duas marcacoes na loja de ensaio, escritos
na base e apagados no fim. **Troca o Pod do COM uma vez**, que e o reinicio, e demora ate dez minutos.

1. um processo do COM confirma duas marcacoes: cada uma deixa um lembrete, e a promessa do aviso e verdadeira;
2. outro cancela a segunda, e o lembrete dela sai da fila;
3. o Pod do COM apaga-se e nasce outro;
4. a hora do lembrete chega (empurra-se na base), e o `CronJob` `lembretes` escreve-o sozinho, na volta dele;
5. o consumidor entrega-o a Meta uma vez, e a marcacao cancelada nao deixa nada.

**Limites.** O destino e sintetico: a Graph recusa-o, como no G2, e o que se mede e o envio chegar la. Espera-se pela
volta do *job*, e nao pela antecedencia.

`python -m k3s_staging --root .. lembretes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
# Um processo por operacao, no Pod do COM: o condutor dos ensaios, que a imagem traz.
OPERAR = 'KAMBA_LEMBRETES=ligada KAMBA_ENSAIO="$0" exec node services/com/tests/marcacoes_runner.ts'
# Duas voltas do *job*, e a folga de um Pod a nascer.
ESPERA_DO_JOB = 660


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def operar(cliente, operacao, ident):
    pedido = json.dumps({"operacao": operacao, "tenantId": TENANT, "contactId": cliente.contacto, "id": ident})
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/com", "-c", "com", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", OPERAR, pedido]), entrada="", tempo=60)
    try:
        r = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o condutor das marcacoes nao respondeu (codigo %d)" % feito.returncode)
    if r.get("tipo") != "ok":
        raise Falhou("o COM recusou %s (%s)" % (operacao, r.get("tipo")))
    return r["valor"]


def lembrete(marcacao):
    linhas = sql("/*q:lembrete*/ SELECT estado, coalesce(motivo, '') FROM platform.reminders "
                 "WHERE tenant_id = '%s' AND referencia_id = '%s';" % (TENANT, marcacao))
    return linhas[0] if linhas else None


def semear(cliente):
    """Um servico, um recurso e dois *holds*, a 30 e a 32 horas. Devolve os `hold_id`."""
    nome = "medicao-438-" + TRACO
    servico = um("/*q:servico*/ INSERT INTO servicos.services (tenant_id, nome, duracao_min, preco_tipo) "
                 "VALUES ('%s', '%s', 30, 'sob_consulta') RETURNING service_id;" % (TENANT, nome))
    recurso = um("/*q:recurso*/ INSERT INTO servicos.resources (tenant_id, nome) VALUES ('%s', '%s') "
                 "RETURNING resource_id;" % (TENANT, nome))
    return [um("/*q:hold*/ INSERT INTO servicos.bookings (tenant_id, contact_id, service_id, resource_id, slot_id, "
               "inicio_at, fim_at, estado, hold_expires_at) SELECT '%s', '%s', '%s', '%s', '%s-%d', h, "
               "h + interval '30 minutes', 'hold', now() + interval '10 minutes' "
               "FROM (SELECT date_trunc('minute', now()) + interval '%d hours' AS h) x RETURNING hold_id;"
               % (TENANT, cliente.contacto, servico, recurso, nome, horas, horas)) for horas in (30, 32)]


def desfazer(cliente):
    """Antes da limpeza do contacto: o lembrete e a marcacao apontam para ele."""
    nome = "medicao-438-" + TRACO
    sql("/*q:desfazer*/ BEGIN; DELETE FROM platform.reminders WHERE contact_id = '%s'; "
        "DELETE FROM servicos.bookings WHERE contact_id = '%s'; "
        "DELETE FROM servicos.resources WHERE tenant_id = '%s' AND nome = '%s'; "
        "DELETE FROM servicos.services WHERE tenant_id = '%s' AND nome = '%s'; COMMIT;"
        % (cliente.contacto, cliente.contacto, TENANT, nome, TENANT, nome))
    emitir("reposicao", True, contact_id=cliente.contacto)


def trocar_o_pod():
    """O reinicio: os Pods do COM apagam-se, e espera-se por um novo pronto."""
    velhos = pods_de("com")
    if not velhos:
        raise Falhou("nao ha Pod do COM para trocar")
    feito = kubectl("-n", ESPACO, "delete", "--wait=true", "--timeout=120s", *velhos, tempo=150)
    pronto = kubectl("-n", ESPACO, "rollout", "status", "deployment/com", "--timeout=180s", tempo=200)
    novos = pods_de("com")
    exigir("o reinicio do COM", feito.returncode == 0 and pronto.returncode == 0 and novos and not set(novos) & set(velhos),
           "o Pod do COM nao se trocou", antes=velhos, depois=novos)


def medir_os_lembretes():
    cliente = Cliente()
    cliente.consentir("ola")
    try:
        lembrada, cancelada = [operar(cliente, "confirmar", h) for h in semear(cliente)]
        ids = [m["marcacao"]["bookingId"] for m in (lembrada, cancelada)]
        exigir("marcar deixa o lembrete e promete o aviso", [m["lembrete"] for m in (lembrada, cancelada)] == [True, True] and
               [lembrete(i) for i in ids] == [["pendente", ""]] * 2, "nao marcou, ou nao prometeu", marcacoes=ids)
        operar(cliente, "cancelar", ids[1])
        exigir("cancelar tira o lembrete", lembrete(ids[1]) == ["cancelado", ""], "o lembrete ficou", lembrete=lembrete(ids[1]))
        trocar_o_pod()
        sql("/*q:chegou-a-hora*/ UPDATE platform.reminders SET enviar_at = now(), proxima_at = now() "
            "WHERE contact_id = '%s' AND estado = 'pendente';" % cliente.contacto)
        inicio = time.monotonic()
        esperar(lambda: lembrete(ids[0])[0] != "pendente", ESPERA_DO_JOB)
        exigir("o job escreve-o sozinho", lembrete(ids[0]) == ["emitido", ""], "o lembrete nao foi emitido",
               lembrete=lembrete(ids[0]), espera_s=round(time.monotonic() - inicio))
        chave = ids[0] + ":reminder:T-24h"
        ler = lambda: sql("/*q:enviado*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
                          "WHERE contact_id = '%s' AND idempotency_key LIKE '%%:reminder:%%';" % cliente.contacto)
        esperar(lambda: [l for l in ler() if de(l) in FINAIS])
        linhas = ler()
        exigir("chega a Meta uma vez", len(linhas) == 1 and de(linhas[0]) in FINAIS, "nao chegou, ou chegou mais do que uma vez",
               chave=chave, saida=[{"outbound_id": l[0], "estado": l[1], "codigo": l[2] or None, "desfecho": de(l)} for l in linhas])
        exigir("a cancelada nao deixa nada", lembrete(ids[1]) == ["cancelado", ""], "a cancelada mexeu-se")
    finally:
        with a_repor():
            desfazer(cliente)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("lembretes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_lembretes()\n")
    return texto.replace(conversa.ANCORA, MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    # O *job* corre de cinco em cinco minutos: o tecto do G2 leva mais a espera por ele.
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO + 900)
