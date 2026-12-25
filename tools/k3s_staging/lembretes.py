"""Os lembretes de marcacao em `staging` (KAM-438): saem depois de o processo que os marcou morrer.

Ferramenta de medicao, nao gate: reusa o guiao do G2 e limpa o contacto sintetico no fim. A vertical de Servicos nao
esta ligada, e por isso as marcacoes sao da medicao: um servico, um recurso e duas marcacoes na loja de ensaio, escritos
na base e apagados no fim. O COM so confirma dentro do limite `marcacoes_mes`, que a loja nao tem: a medicao poe-no no
modulo que ela ja tem (`vendedor`), so enquanto confirma as duas, e a vertical de Servicos nao se liga. **Troca o Pod do COM uma vez**, que e o reinicio, e demora ate dez minutos.

1. um processo do COM confirma duas marcacoes: cada uma deixa um lembrete, e a promessa do aviso e verdadeira;
2. outro cancela a segunda, e o lembrete dela sai da fila;
3. o Pod do COM apaga-se e nasce outro;
4. a hora do lembrete chega (empurra-se na base), e o `CronJob` `lembretes` escreve-o sozinho, na volta dele;
5. o consumidor entrega-o a Meta uma vez, e a marcacao cancelada nao deixa nada.

**Limites.** O destino e sintetico: a Graph recusa-o, como no G2, e o que se mede e o envio chegar la. Espera-se pela
volta do *job*, e nao pela antecedencia. Com `--telefone [contacto]`, o cliente e o contacto dito, ou a unica pessoa dos
ultimos 15 minutos: recebe um lembrete de teste, exige-se que a Meta o de por entregue, e do contacto dele nada se apaga.

`python -m k3s_staging --root .. lembretes --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from . import aplicar, conversa, jornada, valores

MEDICAO = r'''
# Um processo por operacao, no Pod do COM: o condutor dos ensaios, que a imagem traz.
OPERAR = 'KAMBA_LEMBRETES=ligada KAMBA_ENSAIO="$0" exec node services/com/tests/marcacoes_runner.ts'
# Duas voltas do *job*, e a folga de um Pod a nascer.
ESPERA_DO_JOB = 660


NOME = "Teste do lembrete " + TRACO
SERVICO = "SELECT service_id FROM servicos.services WHERE tenant_id = '%s' AND nome = '%s'" % (TENANT, NOME)


class ClienteDoTelefone:
    """Uma pessoa que acabou de escrever a loja. So o identificador: nem telefone, nem texto, e nada dela se apaga."""

    def __init__(self):
        if TELEFONE is not True:  # dito por quem mede: os outros que escreveram nao contam, e o dono nunca serve
            if not um("/*q:dito*/ SELECT m.contact_id FROM platform.agent_messages m JOIN platform.contacts k "
                      "ON k.tenant_id = m.tenant_id AND k.contact_id = m.contact_id WHERE m.tenant_id = '%s' "
                      "AND m.contact_id = '%s' AND m.canal = 'whatsapp' AND k.papel <> 'dono' "
                      "AND m.criado_at > now() - interval '60 minutes' LIMIT 1;" % (TENANT, TELEFONE)):
                raise Falhou("o contacto dito nao escreveu a loja nos ultimos 60 minutos, ou e o dono")
            self.contacto = TELEFONE
            return
        linhas = sql("/*q:recentes*/ SELECT DISTINCT contact_id FROM platform.agent_messages WHERE tenant_id = '%s' "
                     "AND canal = 'whatsapp' AND criado_at > now() - interval '15 minutes';" % TENANT)
        if len(linhas) != 1:
            raise Falhou("escreveram a loja %d contactos nos ultimos 15 minutos, e tem de ser um so" % len(linhas))
        self.contacto = linhas[0][0]

    def consentir(self, _texto):
        """Ja consentiu ou nao: a promessa da marcacao di-lo a seguir."""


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
        raise Falhou("o COM recusou %s (%s)" % (operacao, r.get("erro") or r.get("tipo")))
    return r["valor"]


def lembrete(marcacao):
    linhas = sql("/*q:lembrete*/ SELECT estado, coalesce(motivo, '') FROM platform.reminders "
                 "WHERE tenant_id = '%s' AND referencia_id = '%s';" % (TENANT, marcacao))
    return linhas[0] if linhas else None


def dar_o_limite():
    """Duas marcacoes, e nao mais. So se a loja ainda o nao tiver: um limite dela nao se toca."""
    dado = um("/*q:dar-limite*/ UPDATE platform.entitlements SET limites = limites || '{\"marcacoes_mes\": 2}'::jsonb "
              "WHERE tenant_id = '%s' AND modulo = 'vendedor' AND ativo AND NOT EXISTS (SELECT 1 FROM platform.entitlements e "
              "WHERE e.tenant_id = '%s' AND e.limites ? 'marcacoes_mes') RETURNING modulo;" % (TENANT, TENANT))
    if not dado:
        raise Falhou("a loja ja tem o limite das marcacoes, ou nao tem o modulo vendedor: a medicao nao lhe toca")


def retirar_o_limite():
    sql("/*q:retirar-limite*/ UPDATE platform.entitlements SET limites = limites - 'marcacoes_mes' "
        "WHERE tenant_id = '%s' AND modulo = 'vendedor';" % TENANT)


def semear(cliente):
    """Um servico, um recurso e dois *holds*, a 30 e a 32 horas. Devolve os `hold_id`."""
    nome = NOME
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
    """So o que a medicao escreveu, pelo servico dela, e antes da limpeza do contacto: o lembrete e a marcacao apontam para ele."""
    sql("/*q:desfazer*/ BEGIN; DELETE FROM platform.reminders WHERE tenant_id = '%s' AND tipo = 'marcacao' AND referencia_id IN "
        "(SELECT booking_id FROM servicos.bookings WHERE service_id IN (%s)); "
        "DELETE FROM platform.usage_ledger WHERE tenant_id = '%s' AND idempotency_key IN "
        "(SELECT 'servicos:hold:' || contact_id || ':' || slot_id FROM servicos.bookings WHERE service_id IN (%s)); "
        "DELETE FROM servicos.bookings WHERE service_id IN (%s); "
        "DELETE FROM servicos.resources WHERE tenant_id = '%s' AND nome = '%s'; "
        "DELETE FROM servicos.services WHERE tenant_id = '%s' AND nome = '%s'; "
        "DELETE FROM platform.tenant_usage u WHERE u.tenant_id = '%s' AND u.chave_limite = 'marcacoes_mes' AND NOT EXISTS "
        "(SELECT 1 FROM platform.usage_ledger l WHERE l.tenant_id = u.tenant_id AND l.chave_limite = u.chave_limite); COMMIT;"
        % (TENANT, SERVICO, TENANT, SERVICO, SERVICO, TENANT, NOME, TENANT, NOME, TENANT))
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
    cliente = ClienteDoTelefone() if TELEFONE else Cliente()
    cliente.consentir("ola")
    dar_o_limite()
    try:
        lembrada, cancelada = [operar(cliente, "confirmar", h) for h in semear(cliente)]
        retirar_o_limite()
        ids = [m["marcacao"]["bookingId"] for m in (lembrada, cancelada)]
        exigir("marcar deixa o lembrete e promete o aviso", [m["lembrete"] for m in (lembrada, cancelada)] == [True, True] and
               [lembrete(i) for i in ids] == [["pendente", ""]] * 2, "nao marcou, ou nao prometeu", marcacoes=ids)
        operar(cliente, "cancelar", ids[1])
        exigir("cancelar tira o lembrete", lembrete(ids[1]) == ["cancelado", ""], "o lembrete ficou", lembrete=lembrete(ids[1]))
        trocar_o_pod()
        sql("/*q:chegou-a-hora*/ UPDATE platform.reminders SET enviar_at = now(), proxima_at = now() "
            "WHERE tenant_id = '%s' AND referencia_id = '%s' AND estado = 'pendente';" % (TENANT, ids[0]))
        inicio = time.monotonic()
        esperar(lambda: lembrete(ids[0])[0] != "pendente", ESPERA_DO_JOB)
        exigir("o job escreve-o sozinho", lembrete(ids[0]) == ["emitido", ""], "o lembrete nao foi emitido",
               lembrete=lembrete(ids[0]), espera_s=round(time.monotonic() - inicio))
        chave = ids[0] + ":reminder:T-24h"
        ler = lambda: sql("/*q:enviado*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
                          "WHERE contact_id = '%s' AND idempotency_key LIKE '%s%%';" % (cliente.contacto, chave))
        servem = lambda l: l[1] in ("delivered", "read") if TELEFONE else de(l) in FINAIS
        esperar(lambda: [l for l in ler() if servem(l)], 300 if TELEFONE else PRAZO)  # um telefone pode estar sem rede
        linhas = ler()
        exigir("entregue no telefone, uma vez" if TELEFONE else "chega a Meta uma vez", len(linhas) == 1 and servem(linhas[0]), "nao chegou, ou chegou mais do que uma vez",
               chave=chave, saida=[{"outbound_id": l[0], "estado": l[1], "codigo": l[2] or None, "desfecho": de(l)} for l in linhas])
        exigir("a cancelada nao deixa nada", lembrete(ids[1]) == ["cancelado", ""], "a cancelada mexeu-se")
    finally:
        with a_repor():
            retirar_o_limite()
            desfazer(cliente)
'''


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--telefone", nargs="?", const=True, default=False, type=lambda v: str(uuid.UUID(v)), metavar="CONTACTO",
                            help="recebe o lembrete quem escreveu a loja: o contact_id dado, na ultima hora, "
                                 "ou, sem ele, a unica pessoa dos ultimos 15 minutos")


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], telefone: bool | str = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("lembretes: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_lembretes()\n")
    return texto.replace(conversa.ANCORA, f"TELEFONE = {telefone!r}\n" + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    # O *job* corre de cinco em cinco minutos: o tecto do G2 leva mais a espera por ele.
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, opcoes.telefone), tempo=jornada.TEMPO_DO_GUIAO + 900)
