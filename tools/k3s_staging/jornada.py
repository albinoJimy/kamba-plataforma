"""A jornada do cliente contra o `staging` real, depois de cada instalacao: o gate G2 (KAM-351).

    python -m k3s_staging --root .. jornada --ambiente staging --ssh root@<no> --chave <ficheiro>
    (e o `aplicar`, no fim, com o `--kubeconfig` e o `--contexto` dele: o G2 de cada instalacao)

O guiao corre no no, pelo `ssh`, ou onde corre o `aplicar` (o Pod do `puxar`, KAM-328), e so fala com o
cluster pelo `kubectl`. **Nunca le um Secret** (a trava do `aplicar`, e a conta `puxador` nao o pode): o
*webhook* assina-se dentro do Pod do GWY, e o HMAC do BSUID calcula-se dentro do da entrada, os dois pelo
lancador, que ja tem os valores. Um contacto sintetico fala com a loja de
ensaio (`db/loja_staging.py`) pelos servicos que estao a correr, e afirma as invariantes da E1
(`db/tests_jornadas/invariantes.py`, ADR-L016) sobre o que lhe chega:

1. **o primeiro contacto com consentimento**: uma pergunta, o aviso, «Continuar»; o consentimento fica
   registado, a conversa volta a `bot` e a pergunta tem resposta do AGR, aceite para envio;
2. **o PARAR com «Continuar»**: a confirmacao sai e a conversa fica em `pausada`; o texto seguinte recebe o
   aviso da pausa, e o «Continuar» devolve a conversa ao assistente;
3. **o pedido de humano**: abre a passagem, com conversa no Chatwoot e saida util;
3a. **a desistencia com rasto** (KAM-353, P6): cada envio que a Graph recusou de vez sobe o contador
   `SEND_FAILED` no processo que enviou. O alerta `envio_desistido_pela_graph` nao le estas recusas, que
   sao do destino ficticio (KAM-622): o passo mostra quantas ficaram de cada lado, sem decidir por isso;
3b. **o prazo da pausa e as alternativas** (KAM-360, D1 e D3 do KAM-353): a passagem sem colega ha 25 h
   pausa a conversa e o HND manda as alternativas; o cliente calado ha 25 h volta a `bot`. Depois da
   desistencia, **os textos aprovados** (D2 e D3) em cada Pod do HND;
4. a **I3** sobre o contacto inteiro; e, aconteca o que acontecer, **a limpeza**: a conversa do Chatwoot
   e as linhas do contacto na base, por esta ordem.

**O destino do envio** e o BSUID do contacto, `ZZ.KAMBA-JORNADA-<16 hex>`: a resposta vai por ele
(`resposta/destinatario.ts`), e a Meta nunca da um BSUID assim, por isso a Graph real recusa-o e nao chega
a ninguem. O numero (`999` + 9 digitos, indicativo reservado pela UIT) so entra no *webhook*, e a base
guarda dele o HMAC. A I1 em `staging` e a do G1 com o «aceite» medido na nossa saida: uma linha de
`outbound_messages` do passo (as repeticoes `:rN` de um aviso anterior nao contam) num estado final da
Graph — enviada, ou recusada **pelo destino** (`RECUSAS_DO_DESTINO`). Qualquer outra recusa (o *token*, a
permissao) e falha. **Limite:** o 100 da Graph e generico; com o destino sintetico um corpo mal formado
tambem o da, e o «aceite» so se mede com um destino que a Graph aceite (a proposta A do bloco).

**O traco** leva so identificadores internos, estados e codigos: nunca o telefone, o `wamid` nem o texto.

Codigo de saida: 0 passou, 1 uma invariante ou um passo falhou, 2 recusa (nada se injectou).
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

from . import aplicar, fonte, gerar, valores

#: O tenant da loja de ensaio (`db/loja_staging.py`, `TENANT`); o ensaio confere-o.
TENANT = "00000000-0000-4000-8000-000000276001"
#: O prazo da I1, o mesmo do G1 (`db/tests_jornadas/invariantes.py`, `PRAZO_DA_SAIDA_S`); o ensaio confere-o.
PRAZO_DA_SAIDA_S = 60.0

#: O tecto do guiao inteiro no no, para todas as medicoes que o reusam. Os 300 s acima dos 900 de antes sao a limpeza:
#: a espera pelos avisos, o sossego e as tentativas do DELETE. Cortado a meio, o guiao nao imprime nada.
TEMPO_DO_GUIAO = 1200
#: A variavel do *app secret* no ambiente do GWY (o lancador le-a do Secret montado).
APP_SECRET = "KAMBA_SECRET_" + "META_APP_SECRET"

#: As recusas da Graph que dizem «este destinatario nao existe ou nao pode receber», e mais nada: e o
#: desfecho esperado de um numero `999`. *Proposta* (KAM-351): 131026 (nao entregavel), 131030 (fora da
#: lista de teste) e 100 (parametro invalido, o `to`); a primeira corrida mede o que a Graph da.
RECUSAS_DO_DESTINO = ("131026", "131030", "100")

#: A chave de pesquisa do contacto no ambiente da entrada (`<kid>:<base64>`; `identity/chaves.ts`), e a anterior.
PEPPER = "KAMBA_SECRET_PEPPER_CONTACT_HMAC"

#: Os estados da saida em que a Graph aceitou o envio.
ACEITES = ("sent", "delivered", "read")

#: As linhas do contacto, pela ordem em que as chaves estrangeiras as deixam sair (todas `NO ACTION`,
#: medido no `pg_constraint` de `staging` a 2026-12-15). A `audit_log` e *append-only* de proposito e
#: fica, e a `tool_audit` so deixa sair, pela purga diaria, o que tem mais de 90 dias: so levam identificadores. **A `agent_replies` antes da `outbound_messages`**, a mesma ordem
#: do consumidor: ele tranca a resposta numa ligacao e escreve o envio noutra, e ao contrario prendiam-se um ao outro
#: sem a base o ver (`docs/evidencia/KAM-396.md`, §2).
LIMPEZA = (
    "agent_replies", "held_notices", "reminders", "saved_carts", "delivery_addresses", "handoffs", "outbound_messages", "agent_messages", "media_assets", "quote_requests",
    "price_quotes", "consent_event", "contact_endpoints", "contact_details", "contact_deks", "contact_xtenant_pseudonym",
    "fraud_signals", "owner_actions", "owner_phone_changes", "payment_confirmation_suspensions", "payment_confirmers", "payment_confirmer_requests", "orders_mirror", "erasure_ledger", "dsar_requests", "conversations", "contacts",
)

#: No Chatwoot, com o ambiente dele. Entrada: os `handoffId` da jornada. Saida: contagens.
RUBY = """
ids = JSON.parse(STDIN.read)
conversas = Conversation.where("custom_attributes->>'handoffId' IN (?)", ids.empty? ? [""] : ids).to_a
mensagens = conversas.sum { |c| c.messages.where(message_type: :incoming).count }
contactos = conversas.map(&:contact).compact.uniq
conversas.each(&:destroy!)
contactos.each { |c| c.destroy! if c.conversations.reload.empty? }
puts JSON.generate({ conversas: conversas.size, mensagens_do_cliente: mensagens, contactos: contactos.size })
"""

#: No GWY, pelo lancador: assina o corpo com o *app secret* do proprio Pod e manda-o a porta dele. Saida:
#: so o estado HTTP, ou `SEM` sem o segredo.
NODE = """
import { createHmac } from 'node:crypto';
let corpo = '';
for await (const p of process.stdin) corpo += p;
const segredo = process.env.@APP@ || '';
if (!segredo) { process.stdout.write('SEM'); process.exit(0); }
const r = await fetch('http://127.0.0.1:' + process.env.PORT + '/wa/webhook', {
  method: 'POST', body: corpo,
  headers: { 'content-type': 'application/json',
             'x-hub-signature-256': 'sha256=' + createHmac('sha256', segredo).update(corpo).digest('hex') },
});
process.stdout.write(String(r.status));
""".replace("@APP@", APP_SECRET)

#: Na entrada, pelo lancador: o `bsuid_hmac` do BSUID (`identity/cripto.ts`, `hmacDePesquisa`) com a chave
#: actual e a anterior. Saida: a lista em hex; a chave nunca sai do Pod.
NODE_HMAC = r"""
import { createHmac } from 'node:crypto';
let t = '';
for await (const p of process.stdin) t += p;
const e = JSON.parse(t);
const r = [];
for (const n of ['@PEPPER@', '@PEPPER@_ANTERIOR']) {
  const v = process.env[n] || '';
  const i = v.indexOf(':');
  if (i < 1) continue;
  r.push(createHmac('sha256', Buffer.from(v.slice(i + 1), 'base64'))
    .update('kamba.identity.v1\0bsuid\0' + e.tenant + '\0' + e.bsuid, 'utf8').digest('hex'));
}
process.stdout.write(JSON.stringify(r));
""".replace("@PEPPER@", PEPPER)

#: Num processo que envia ao cliente, pelo lancador: as linhas dos contadores do KAM-353 e do KAM-622 no
#: `/metrics` dele, pela porta do proprio processo. Saida: so essas linhas (nomes, etiquetas e valores).
NODE_METRICAS = """
const porta = process.env.CONSUMIDOR_PORT || process.env.ENTRADA_PORT || process.env.HND_PORT;
const r = await fetch('http://127.0.0.1:' + porta + '/metrics');
const t = await r.text();
process.stdout.write(t.split('\\n').filter((l) => /^(outbound_window_closed_total|outbound_refused_total|reply_suppressed_total)\\{/.test(l)).join('\\n'));
"""

#: Os tres processos que enviam ao cliente, cada um com o seu registo da saida (KAM-353): o consumidor
#: das respostas do AGR, a entrada dos avisos do gate e o HND dos textos dele. A entrada e o HND tem
#: duas replicas em `staging`, e cada Pod conta so o que enviou: le-se o `/metrics` de todos.
ENVIADORES = ("worker-canal-consumidor", "worker-canal-entrada", "worker-canal-hnd")

#: No `onboarding-lote`, pelo lancador: uma volta das 24 h agora, a **mesma** do processo (o
#: `volta_dos_modos.ts` da G1, que a imagem traz), com o ambiente e o `KAMBA_PAUSA_COM_PRAZO` do Pod.
#: E a volta de cada 15 min adiantada, idempotente pelo predicado, e corre para todos os tenants `ativo` de
#: `staging`: pode adiantar ate 15 min a pausa ou a reactivacao de outras conversas de ensaio (KAM-360).
VOLTA = 'KAMBA_APP_DB_URL="$KAMBA_LOTE_APP_DB_URL" exec node services/onboarding-web/tests/apoio/volta_dos_modos.ts'

#: Em cada Pod do HND, pelo lancador: um processo novo com o ambiente do contentor (o do spec e o do lancador)
#: le o `textosDaPausa()` do codigo instalado. Sao os aprovados pelo fundador (KAM-353, D2 e D3)? So o
#: resultado da comparacao sai, nunca o texto. Corre depois da medicao das desistencias: importa o
#: `hnd_servidor.ts` inteiro, e um OOM do Pod a meio zerava o contador dele.
NODE_TEXTOS = """
const { pathToFileURL } = await import('node:url');
const m = await import(pathToFileURL(process.cwd() + '/services/worker-canal/src/hnd_servidor.ts').href);
const t = m.textosDaPausa();
process.stdout.write(JSON.stringify({abuso: t.abuso === m.TEXTOS_APROVADOS.pausaPorAbuso,
                                     alternativas: t.alternativas === m.TEXTOS_APROVADOS.alternativas}));
"""

#: As funcoes puras do guiao: o ensaio corre-as sozinhas.
FUNCOES = r'''
def numero_sintetico(aleatorio):
    """`999` + 9 digitos: o indicativo 999 e reservado pela UIT, de pais nenhum."""
    return "999" + "".join(aleatorio.choice("0123456789") for _ in range(9))


def bsuid_sintetico(aleatorio):
    """Um BSUID que a Meta nunca atribui: `ZZ` (codigo de pais reservado) e letras, onde ela usa algarismos.

    Sem BSUID a resposta nao sai (`resposta/destinatario.ts`, `NO_RECIPIENT`): o CHR guarda do telefone
    do *webhook* so o HMAC. E o BSUID que leva a resposta a Graph real, e por isso e ele que nao pode ser
    de ninguem.
    """
    return "ZZ.KAMBA-JORNADA-" + "".join(aleatorio.choice("0123456789abcdef") for _ in range(16))


def corpo_do_webhook(numero, bsuid, wamid, instante, mensagem, waba, telefone_id):
    item = {"from": numero, "from_user_id": bsuid, "id": wamid, "timestamp": str(instante)}
    perfil = {"profile": {"name": "Cliente Jornada"}, "wa_id": numero, "user_id": bsuid}
    if bsuid is None:
        del item["from_user_id"], perfil["user_id"]
    item.update(mensagem)
    valor = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "999000351001", "phone_number_id": telefone_id},
        "contacts": [perfil],
        "messages": [item],
    }
    return json.dumps({"object": "whatsapp_business_account",
                       "entry": [{"id": waba, "changes": [{"field": "messages", "value": valor}]}]})


def desfecho(estado, codigo, aceites, recusas):
    """`aceite`, `recusado_pelo_destino`, `pendente` ou `falhou` para uma linha da saida."""
    if estado in aceites:
        return "aceite"
    if estado == "failed":
        return "recusado_pelo_destino" if (codigo or "") in recusas else "falhou"
    if estado == "suppressed_by_human":
        return "suprimido"
    return "pendente"


#: As repeticoes de um aviso do gate (`consentimento/contrato.ts`, `chaveDaRepeticao`): nao sao do passo.
REPETICAO = ":r[0-9]+(:pausa)?$"


def contador(texto, nome, motivo, etiqueta="motivo"):
    """A soma de `nome{motivo="..."}` (ou de outra etiqueta) na exposicao Prometheus; 0 quando a serie ainda nao nasceu.

    Soma, e nao a primeira: um texto com o `/metrics` de varios Pods traz uma linha por Pod. Ler
    so a primeira deu `contadas` 2 contra 9 na G2 de `staging` (KAM-353, 2026-12-15).
    """
    total = 0.0
    for linha in (texto or "").splitlines():
        m = re.match(r'^%s\{%s="%s"\}\s+([0-9.e+]+)$' % (re.escape(nome), etiqueta, re.escape(motivo)), linha.strip())
        if m:
            total += float(m.group(1))
    return total


def uuid_valido(texto):
    return re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", texto or "") is not None

def subida(antes, depois, nome, motivo, etiqueta="motivo"):
    """Quanto o contador subiu, Pod a Pod; `None` quando um Pod reiniciou ou desapareceu a meio.

    Um Pod que reinicia volta a zero, e um que desaparece leva o que contou: nos dois casos a soma
    mente sem ficar negativa, e a medicao e inconclusiva. Um Pod novo contou tudo depois do `antes`.
    """
    total = 0.0
    for pod, texto in antes.items():
        if pod not in depois:
            return None
        delta = contador(depois[pod], nome, motivo, etiqueta) - contador(texto, nome, motivo, etiqueta)
        if delta < 0:
            return None
        total += delta
    return total + sum(contador(t, nome, motivo, etiqueta) for pod, t in depois.items() if pod not in antes)


def ordens_da_limpeza(tabelas, lista, wamids):
    """Uma transaccao: ou sai tudo, ou nada. Os prazos sao da base, porque matar o cliente deixa o DELETE vivo la dentro."""
    ordens = ["BEGIN;", "SET LOCAL lock_timeout = '5s';", "SET LOCAL statement_timeout = '15s';"]
    for tabela in tabelas:
        if tabela == "handoffs":
            ordens.append("DELETE FROM platform.handoffs WHERE conversation_id IN "
                          "(SELECT id FROM platform.conversations WHERE contact_id IN (%s));" % lista)
        else:
            ordens.append("DELETE FROM platform.%s WHERE contact_id IN (%s);" % (tabela, lista))
    # A entrada (`inbound_events`, sem tenant nem contacto): o `event_key` de uma mensagem e o `wamid`.
    if wamids:
        ordens.append("DELETE FROM platform.inbound_events WHERE kind = 'message' AND event_key IN (%s);" % wamids)
    return "\n".join(ordens + ["COMMIT;"])
'''

#: Os avisos que falam dos contactos (ou da conversa deles) e que um consumidor subscrito ainda nao tratou. As
#: subscricoes leem-se da base, com as condicoes do `SQL_A_REPOR`. Uma entrada aberta na fila de mortos ja falhou e nao espera.
SQL_POR_TRATAR = """
SELECT s.consumer, o.tipo, o.event_id
  FROM platform.events_outbox o
  JOIN platform.evt_subscricoes s ON s.tipo = o.tipo AND s.activo AND o.envelope->'finalidades' ? s.finalidade
 WHERE o.tenant_id = '%(tenant)s' AND o.criado_at >= '%(desde)s'
   AND EXISTS (SELECT 1 FROM platform.contacts k
                 LEFT JOIN platform.conversations v ON v.contact_id = k.contact_id
                WHERE k.contact_id IN (%(lista)s)
                  AND (strpos(o.envelope::text, k.contact_id::text) > 0 OR strpos(o.envelope::text, v.id::text) > 0))
   AND NOT EXISTS (SELECT 1 FROM platform.events_consumed c WHERE c.consumer = s.consumer AND c.event_id = o.event_id)
   AND NOT EXISTS (SELECT 1 FROM platform.events_dlq d
                    WHERE d.consumer = s.consumer AND d.event_id = o.event_id AND d.estado <> 'reprocessada')
 ORDER BY o.criado_at, s.consumer;
"""

A_REPOR = r'''
#: O que uma medicao mudou na loja e nao conseguiu repor (KAM-470): o `lote` nao mede por cima disso.
POR_REPOR = []
#: O que uma medicao faz antes da limpeza, passe ou falhe (KAM-528). O G2 nao poe aqui nada.
AO_FIM = []


class a_repor:
    """`with a_repor():` a volta do que uma medicao desfaz num `finally`. Uma falha la dentro vai na linha `fim`."""
    def __enter__(self):
        return self

    def __exit__(self, tipo, erro, rasto):
        if tipo is not None:
            POR_REPOR.append(tipo.__name__)
        return False
'''

#: Usa o que o CORPO define, e por isso so se chama depois dele.
DESVIO = r'''
import os

#: Quem e o dono verdadeiro, enquanto o papel esta noutro (KAM-493). Nao fica na base: de 60 em 60 s o
#: `onboarding-lote` faz do contacto que tem o papel o confirmador `dono`, e a base deixava de saber quem era o outro.
#: Um ConfigMap, e nao um ficheiro do no (KAM-608): mede-se do no e de um Pod, e cada um tem de ver o desvio do outro.
REGISTO_DO_DESVIO = "kamba-dono-desviado"
#: Onde as medicoes de antes do KAM-608 o deixavam. So se le e se apaga.
REGISTO_ANTIGO = os.path.expanduser("~/.kamba-dono-desviado-%s.json" % ESPEC["tenant"])
#: *Proposta*: um evento adiado volta ao AGR ate 300 s depois.
ESPERA_DOS_AVISOS_AO_DONO = 330
#: *Proposta*: a base que recusa uma ligacao aceita outra segundos depois.
TENTATIVAS_DE_REPOR = 6
#: Os eventos que avisam o dono: o `TIPOS_PARA_O_DONO` do AGR. Um ensaio confere os dois.
AVISAM_O_DONO = ("order.created", "payment.confirmed", "payment.manual_confirmed", "stock.low", "order.cancelled", "order.exception",
                 "catalog.name_reviewed", "tenant.limitation_changed", "conversation.handoff_blocked", "channel.updated")
#: O que o `onboarding-lote` faz de minuto a minuto: quem tem o papel passa a ser quem confirma pagamentos.
CONFIRMADOR_DO_DONO = "SELECT set_config('app.tenant_id', '%s', true); SELECT platform.confirmador_do_dono(); " % ESPEC["tenant"]


def desvio_por_repor():
    lido = kubectl("-n", ESPACO, "get", "configmap", REGISTO_DO_DESVIO, "--ignore-not-found", "-o", "json", tempo=40)
    if lido.returncode != 0:
        raise Falhou("inconclusivo: nao se sabe se o papel de dono ficou desviado (codigo %d)" % lido.returncode)
    dados = (json.loads(lido.stdout).get("data") or {}) if lido.stdout.strip() else {}
    if dados.get("verdadeiro"):
        return {"verdadeiro": dados["verdadeiro"], "desde": dados["desde"]}
    if os.path.exists(REGISTO_ANTIGO):
        with open(REGISTO_ANTIGO) as ficheiro:
            return json.load(ficheiro)
    return None


def escrever_o_registo(dados):
    """Insiste: esquece-se a meio da reposicao, e uma recusa do cluster nesse instante saltava o que falta dela."""
    for vez in range(3):
        feito = kubectl("-n", ESPACO, "apply", "--server-side", "--force-conflicts", "--field-manager", "kamba-medicao", "-f", "-",
                        entrada=json.dumps({"apiVersion": "v1", "kind": "ConfigMap",
                                            "metadata": {"name": REGISTO_DO_DESVIO, "namespace": ESPACO}, "data": dados}), tempo=40)
        if feito.returncode == 0:
            return
        time.sleep(5)
    raise Falhou("o registo do dono desviado nao se escreveu (codigo %d)" % feito.returncode)


def registar_o_desvio(verdadeiro, desde):
    escrever_o_registo({"verdadeiro": verdadeiro, "desde": str(desde)})


def esquecer_o_desvio():
    escrever_o_registo({})
    if os.path.exists(REGISTO_ANTIGO):
        os.remove(REGISTO_ANTIGO)


def dono_da_loja():
    """O dono, se os tres sitios que o dizem concordam: o papel, a loja e quem confirma pagamentos."""
    linhas = sql("/*q:dono_da_loja*/ SELECT k.contact_id FROM platform.contacts k JOIN platform.tenants t ON t.id = k.tenant_id "
                 "AND t.owner_contact_id = k.contact_id JOIN platform.payment_confirmers p ON p.tenant_id = k.tenant_id "
                 "AND p.contact_id = k.contact_id AND p.papel = 'dono' AND p.ativo WHERE k.tenant_id = '%s' AND k.papel = 'dono';" % TENANT)
    return linhas[0][0] if len(linhas) == 1 else ""


def passar_o_papel(contacto):
    """Tira o papel a quem o tem e da-o a este, numa transaccao. O `papel_mudou_at` nao se toca: bloqueia accoes do dono."""
    sql("/*q:passar*/ BEGIN; UPDATE platform.contacts SET papel = 'cliente' WHERE tenant_id = '%s' AND papel = 'dono'; "
        "UPDATE platform.contacts SET papel = 'dono' WHERE tenant_id = '%s' AND contact_id = '%s'; "
        "UPDATE platform.tenants SET owner_contact_id = '%s' WHERE id = '%s'; %sCOMMIT;"
        % (TENANT, TENANT, contacto, contacto, TENANT, CONFIRMADOR_DO_DONO))


def devolver_o_papel(verdadeiro):
    """Insiste: uma recusa da base neste instante deixava o dono verdadeiro sem o papel. So depois esquece o registo."""
    for vez in range(TENTATIVAS_DE_REPOR):
        try:
            passar_o_papel(verdadeiro)
            if dono_da_loja() == verdadeiro:
                esquecer_o_desvio()
                return
        except Exception as erro:
            emitir("a base recusou devolver o papel", False, erro=type(erro).__name__, vez=vez + 1)
        if vez + 1 < TENTATIVAS_DE_REPOR:
            time.sleep(5)
    raise Falhou("o papel de dono nao voltou a quem o tinha: a medicao seguinte torna a tentar, por " + REGISTO_DO_DESVIO)


def avisos_por_chegar(desde):
    """Avisos destas compras de que o AGR ainda nao tomou nota: depois da volta, iam para o dono verdadeiro."""
    return int(um("/*q:por_chegar*/ SELECT count(*) FROM platform.events_outbox o WHERE o.tenant_id = '%s' "
                  "AND o.criado_at >= '%s' AND o.tipo IN (%s) AND NOT EXISTS (SELECT 1 FROM platform.held_notices h "
                  "WHERE h.tenant_id = o.tenant_id AND h.event_id = o.event_id AND h.destinatario = 'dono') "
                  "AND NOT EXISTS (SELECT 1 FROM platform.events_consumed c WHERE c.event_id = o.event_id "
                  "AND c.consumer LIKE 'agr%%');" % (TENANT, desde, ", ".join("'%s'" % t for t in AVISAM_O_DONO))) or 0)


def recusar_o_que_espera(desde):
    """Os pagamentos destas compras que ainda esperam pela loja: com o papel devolvido, o dono verdadeiro ouvia falar deles
    quando escrevesse a loja. Recusa-os o contacto ficticio, enquanto tem o papel. So os de clientes nascidos na medicao."""
    recusadas = [l[0] for l in sql(
        "/*q:recusar_o_que_espera*/ SET app.tenant_id = '%s'; SELECT n.recusada FROM platform.payment_charges c "
        "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
        "JOIN platform.contacts k ON k.contact_id = o.contact_id AND k.criado_at >= '%s' "
        "JOIN platform.payment_confirmers p ON p.tenant_id = c.tenant_id AND p.papel = 'dono' AND p.ativo "
        "CROSS JOIN LATERAL platform.pagamento_manual_recusar(c.id, p.contact_id, 'medicao-493-' || c.id) n "
        "WHERE c.tenant_id = '%s' AND c.provider = 'manual' AND c.estado = 'pendente_confirmacao';" % (TENANT, desde, TENANT))]
    if recusadas:
        emitir("os pagamentos por confirmar recusados", all(r == "t" for r in recusadas), quantos=len(recusadas))


def calar_o_dono(desde):
    """Nada destas compras fica por dar. Devolve quantos avisos nao chegaram a tempo de se calarem."""
    esperar(lambda: avisos_por_chegar(desde) == 0, ESPERA_DOS_AVISOS_AO_DONO)
    faltam = avisos_por_chegar(desde)
    sql("/*q:calar_o_dono*/ UPDATE platform.held_notices SET estado = 'calado', motivo = 'ja_nao_e_verdade', "
        "mudado_at = now() WHERE tenant_id = '%s' AND destinatario = 'dono' AND estado = 'guardado' "
        "AND criado_at >= '%s';" % (TENANT, desde))
    recusar_o_que_espera(desde)
    return faltam


def recuperar_o_dono():
    """Acaba o que uma medicao que morreu deixou a meio: cala os avisos dela e devolve o papel. Sem desvio, nao faz nada."""
    registo = desvio_por_repor()
    if registo is None:
        return
    faltam = calar_o_dono(registo["desde"])
    if faltam:
        raise Falhou("%d aviso(s) de uma medicao interrompida ainda podem sair ao dono verdadeiro: repita dentro de minutos" % faltam)
    devolver_o_papel(registo["verdadeiro"])
    emitir("o papel de dono estava desviado, e voltou", True)


class dono_desviado:
    """`with dono_desviado():` a volta do que compra: os avisos vao para um contacto ficticio, e nao para o telefone de quem
    e dono da loja de ensaio (KAM-493). Enquanto dura, o dono verdadeiro e atendido como cliente.

    O contacto ficticio fica na loja: pode ter confirmado pagamentos, e as respostas que recebeu sao a marca de que ja se disse.

    shortcut: um processo que morra a meio deixa o papel desviado ate a medicao seguinte o devolver; reve-se se
    acontecer mais do que uma vez."""
    def __enter__(self):
        recuperar_o_dono()
        self.verdadeiro = dono_da_loja()
        if not self.verdadeiro:
            raise Falhou("inconclusivo: a loja nao tem um so dono que tambem confirme pagamentos, e nao se sabe a quem o devolver")
        self.ficticio = ficticio = Cliente()
        ficticio.consentir("ola")
        clientes.remove(ficticio)
        self.desde = um("/*q:relogio*/ SELECT clock_timestamp();")
        registar_o_desvio(self.verdadeiro, self.desde)
        try:
            passar_o_papel(ficticio.contacto)
            if dono_da_loja() != ficticio.contacto:
                raise Falhou("o papel de dono nao passou ao contacto ficticio")
        except BaseException:
            with a_repor():
                devolver_o_papel(self.verdadeiro)
            raise
        emitir("os avisos ao dono desviados", True, contact_id=ficticio.contacto)
        return self

    def __exit__(self, tipo, erro, rasto):
        with a_repor():
            faltam = None
            try:
                faltam = calar_o_dono(self.desde)
            finally:
                devolver_o_papel(self.verdadeiro)
                emitir("o dono verdadeiro reposto", faltam == 0, avisos_por_chegar=faltam)
            if faltam:
                raise Falhou("%d aviso(s) destas compras ainda podem sair ao dono verdadeiro" % faltam)
        return False
'''

CORPO = r'''
import random, time

ESPACO = ESPEC["espaco"]["metadata"]["name"]
TENANT = ESPEC["tenant"]
PRAZO = ESPEC["prazo"]
TENTATIVAS_DA_LIMPEZA = 3
#: *Proposta*: cobre as primeiras tentativas de um consumidor, e nao as ultimas (cerca de 12 min).
ESPERA_DOS_AVISOS = 180
#: *Proposta*: a 2026-12-24 duas respostas atrasadas sairam com 17 s de intervalo (`docs/evidencia/KAM-396.md`, seccao 2).
SOSSEGO = 30
#: Segundos para a base e os contadores acertarem no passo da desistencia (KAM-457; *proposta*).
ACERTO = 30
TRACO = secrets.token_hex(6)
INICIO = time.monotonic()


class Falhou(Exception):
    pass


def emitir(passo, ok, **ids):
    linha = {"jornada": TRACO, "passo": passo, "ok": ok, "t_s": round(time.monotonic() - INICIO, 1)}
    linha.update(ids)
    print(json.dumps(linha, sort_keys=True), flush=True)


def sql(texto):
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "--", "psql", "-U", ESPEC["admin"],
                    "-d", ESPEC["base"], "-v", "ON_ERROR_STOP=1", "-v", "VERBOSITY=terse", "-qAt", "-F", "|",
                    entrada=texto, tempo=120)
    if feito.returncode != 0:
        erro = ([l for l in feito.stderr.splitlines() if "ERROR" in l] or ["codigo %d" % feito.returncode])[0]
        raise Falhou("a base recusou: " + erro[:160])
    return [linha.split("|") for linha in feito.stdout.splitlines() if linha]


def um(texto):
    linhas = sql(texto)
    return linhas[0][0] if linhas else ""


def esperar(condicao, segundos=PRAZO):
    fim = time.monotonic() + segundos
    while True:
        r = condicao()
        if r or time.monotonic() >= fim:
            return r
        time.sleep(1)


canal = sql("/*q:canal*/ SELECT waba_id, phone_number_id FROM platform.tenant_channels "
            "WHERE tenant_id = '%s' ORDER BY id LIMIT 1;" % TENANT)
if not canal:
    sair(2, "a loja de ensaio nao tem canal: corra antes o `semear` da loja")
WABA, TELEFONE_ID = canal[0]
NA_PASTA = 'exec node --input-type=module -e "$0"'


def no_pod(deployment, codigo, entrada):
    """O `codigo` em Node dentro do Pod, pelo lancador: com o ambiente do servico, sem o ler daqui."""
    return kubectl("-n", ESPACO, "exec", "-i", "deployment/" + deployment, "-c", deployment, "--",
                   *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, codigo]), entrada=entrada, tempo=60)
FINAIS = ("aceite", "recusado_pelo_destino")
clientes = []
#: Os ids de todos os contactos ficticios desta corrida: a `clientes` perde os que encomendaram, que a limpeza nao apaga.
nascidos = []


def de(linha):
    return desfecho(linha[1], linha[2], ESPEC["aceites"], ESPEC["recusas"])


class Cliente:
    """Um contacto sintetico: numero `999` e BSUID que a Meta nunca atribui. Afirma a I1 e a I3."""

    def __init__(self):
        aleatorio = random.SystemRandom()
        self.numero = numero_sintetico(aleatorio)
        self.bsuid = bsuid_sintetico(aleatorio)
        self.contacto = None
        self.escritas = []
        self.wamids = []
        self.hashes = None
        clientes.append(self)

    def enviar(self, mensagem):
        self.escritas.append(um("/*q:relogio*/ SELECT clock_timestamp();"))
        wamid = "wamid." + base64.urlsafe_b64encode(secrets.token_bytes(18)).decode().rstrip("=")
        self.wamids.append(wamid)
        corpo = corpo_do_webhook(self.numero, self.bsuid, wamid, int(time.time()), mensagem, WABA, TELEFONE_ID)
        feito = no_pod("gwy", ESPEC["node"], corpo)
        estado = feito.stdout.strip()[-3:]
        if estado == "SEM":
            sair(2, "o GWY nao tem o app secret da Meta: corra antes o `segredos`")
        if feito.returncode != 0 or estado != "200":
            raise Falhou("o GWY respondeu %s ao webhook assinado" % (estado or "codigo %d" % feito.returncode))
        if self.contacto is None:
            self.contacto = esperar(self._novo, 30)
            if not self.contacto:
                raise Falhou("a primeira mensagem nao criou contacto: a entrada nao a leu")
            nascidos.append(self.contacto)
            emitir("primeira mensagem", True, contact_id=self.contacto)

    def escrever(self, texto):
        self.enviar({"type": "text", "text": {"body": texto}})

    def tocar(self, botao):
        self.enviar({"type": "interactive",
                     "interactive": {"type": "button_reply", "button_reply": {"id": botao, "title": botao}}})

    def _novo(self):
        """O contacto do nosso BSUID, pelo HMAC dele: nunca o de outra pessoa que escreva a mesma hora."""
        if self.hashes is None:
            feito = no_pod("worker-canal-entrada", ESPEC["node_hmac"], json.dumps({"tenant": TENANT, "bsuid": self.bsuid}))
            try:
                lidos = json.loads(feito.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                raise Falhou("o HMAC do BSUID nao se calculou na entrada (codigo %d)" % feito.returncode)
            self.hashes = [h for h in lidos if re.match(r"^[0-9a-f]{64}$", h)]
            if not self.hashes:
                sair(2, "a entrada nao tem a chave de pesquisa do contacto")
        hashes = ", ".join("decode('%s', 'hex')" % h for h in self.hashes)
        linhas = sql("/*q:contactos*/ SELECT DISTINCT contact_id FROM platform.contact_endpoints "
                     "WHERE tenant_id = '%s' AND tipo = 'bsuid' AND bsuid_hmac IN (%s);" % (TENANT, hashes))
        if len(linhas) > 1:
            raise Falhou("inconclusivo: o BSUID sintetico tem %d contactos" % len(linhas))
        return linhas[0][0] if linhas and uuid_valido(linhas[0][0]) else None

    def saida_desde(self, instante):
        return sql("/*q:saida*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
                   "WHERE contact_id = '%s' AND created_at > '%s' AND idempotency_key !~ '%s' ORDER BY created_at;"
                   % (self.contacto, instante, REPETICAO))

    def exigir_saida(self, rotulo):
        """I1 em `staging`: depois da ultima mensagem, uma saida que a Graph aceitou ou que o destino recusou."""
        desde = self.escritas[-1]
        uteis = esperar(lambda: [l for l in self.saida_desde(desde) if de(l) in FINAIS] or None)
        resumo = [{"outbound_id": l[0], "estado": l[1], "codigo": l[2] or None, "desfecho": de(l)}
                  for l in self.saida_desde(desde)]
        emitir(rotulo, bool(uteis), invariante="I1", contact_id=self.contacto, saida=resumo)
        if not uteis:
            raise Falhou("I1: '%s' sem saida aceite para envio em %d s" % (rotulo, PRAZO))
        return uteis

    def modo(self):
        return um("/*q:modo*/ SELECT mode FROM platform.conversations WHERE contact_id = '%s' "
                  "ORDER BY last_inbound_at DESC NULLS LAST LIMIT 1;" % self.contacto)

    def exigir_modo(self, rotulo, esperado):
        if esperar(lambda: self.modo() == esperado, 30) is not True:
            emitir(rotulo, False, contact_id=self.contacto, modo=self.modo() or None)
            raise Falhou("'%s': a conversa ficou em %r e nao em %r" % (rotulo, self.modo(), esperado))

    def consentir(self, pergunta):
        """O primeiro contacto: a pergunta, o aviso, "Continuar", o consentimento e a resposta do AGR."""
        self.escrever(pergunta)
        self.exigir_saida("o aviso do consentimento")
        self.tocar("continuar")
        aceitou = esperar(lambda: um("/*q:consentiu*/ SELECT count(*) FROM platform.consent_event "
                                     "WHERE contact_id = '%s' AND accepted;" % self.contacto) not in ("", "0"))
        if not aceitou:
            emitir("continuar", False, contact_id=self.contacto, modo=self.modo() or None)
            raise Falhou("o 'Continuar' nao registou o consentimento")
        self.exigir_modo("continuar", "bot")
        respostas = esperar(lambda: sql("/*q:respostas*/ SELECT reply_id, conversation_id FROM platform.agent_replies "
                                        "WHERE contact_id = '%s' ORDER BY criado_at;" % self.contacto))
        emitir("resposta do AGR", bool(respostas), contact_id=self.contacto,
               conversation_id=respostas[0][1] if respostas else None, reply_ids=[r[0] for r in respostas or []])
        if not respostas:
            raise Falhou("I1: a pergunta do primeiro contacto nunca teve resposta do AGR")
        self.exigir_saida("a resposta a pergunta do primeiro contacto")

    def exigir_substitutas(self):
        """I3: cada resposta suprimida tem uma substituta depois da mensagem que a precedeu."""
        orfas = 0
        for (suprimida,) in sql("/*q:suprimidas*/ SELECT created_at FROM platform.outbound_messages "
                                "WHERE contact_id = '%s' AND state = 'suppressed_by_human';" % self.contacto):
            desde = max([e for e in self.escritas if e <= suprimida] or [suprimida])
            if not [l for l in self.saida_desde(desde) if de(l) in FINAIS]:
                orfas += 1
        emitir("I3", orfas == 0, invariante="I3", contact_id=self.contacto, orfas=orfas)
        if orfas:
            raise Falhou("I3: %d resposta(s) suprimida(s) sem substituta" % orfas)


def jornada_do_parar():
    """O primeiro contacto com consentimento, e o PARAR com "Continuar"."""
    cliente = Cliente()
    cliente.consentir("Bom dia, que produtos tem?")
    cliente.escrever("PARAR")
    cliente.exigir_saida("PARAR")
    cliente.exigir_modo("PARAR", "pausada")
    cliente.escrever("ainda estao ai?")
    aviso = cliente.exigir_saida("texto em pausada (o aviso da pausa)")
    cliente.tocar("continuar")
    cliente.exigir_saida("continuar em pausada")
    # Em `pausada`, so reactiva o "Continuar" que vem depois de um aviso da pausa que podia ter chegado ao
    # cliente (KAM-329; decisao 2A do KAM-343, `SQL_AVISOS_DO_TECTO`): um aviso recusado pelo destino nao
    # conta, e o botao le-se como texto. Com o destino sintetico a reactivacao so se mede quando a Graph
    # aceitar o aviso (a proposta do destino de teste, KAM-351).
    if any(de(l) == "aceite" for l in aviso):
        cliente.exigir_modo("continuar em pausada", "bot")
        emitir("reactivacao", True, contact_id=cliente.contacto, modo="bot")
    else:
        cliente.exigir_modo("continuar em pausada", "pausada")
        emitir("reactivacao", True, contact_id=cliente.contacto, modo="pausada",
               por_medir="o aviso da pausa foi recusado pelo destino sintetico; a regra manda ignorar o botao")
    cliente.exigir_substitutas()


def pedir_humano(cliente):
    """O pedido de humano: a passagem com conversa no Chatwoot, a saida util e o modo `humano`. Devolve a passagem."""
    cliente.escrever("quero falar com uma pessoa")
    # A passagem abre e so depois ganha a conversa do Chatwoot (`external_id`): espera-se pelas duas.
    abertas = esperar(lambda: sql("/*q:passagens*/ SELECT h.handoff_id, h.status, coalesce(h.external_id, '') "
                                  "FROM platform.handoffs h JOIN platform.conversations c "
                                  "ON c.id = h.conversation_id WHERE c.contact_id = '%s' AND h.external_id IS NOT NULL "
                                  "AND h.opened_at >= '%s';" % (cliente.contacto, cliente.escritas[-1])))
    emitir("pedido de humano", bool(abertas), contact_id=cliente.contacto, modo=cliente.modo() or None,
           passagens=[{"handoff_id": a[0], "estado": a[1], "no_chatwoot": bool(a[2])} for a in abertas or []])
    if not abertas:
        raise Falhou("o pedido de uma pessoa nao abriu passagem com conversa no Chatwoot")
    cliente.exigir_saida("pedido de humano")
    cliente.exigir_modo("pedido de humano", "humano")
    return abertas[0][0]


def jornada_do_humano():
    """O pedido de humano: a passagem, a conversa no Chatwoot, a saida util."""
    cliente = Cliente()
    cliente.consentir("Ola, tem carregadores?")
    pedir_humano(cliente)
    cliente.exigir_substitutas()


def volta_do_lote():
    """Uma volta das 24 h do lote, no Pod dele (`VOLTA`); falha se nao acabou ou se a volta dos modos falhou."""
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-lote", "-c", "onboarding-lote", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", ESPEC["volta"]]), entrada="", tempo=180)
    concluida = all(s in feito.stdout for s in ("feita", "modos_inactividade_concluida", "passagens_volta_concluida"))
    if feito.returncode != 0 or not concluida:
        memoria = " (137: o limite de memoria do Pod)" if feito.returncode == 137 else ""
        raise Falhou("a volta do lote nao acabou bem (codigo %d%s)" % (feito.returncode, memoria))


def textos_do_hnd():
    """`{pod: {"abuso": bool, "alternativas": bool}}`: cada Pod do HND manda os textos aprovados?"""
    lidos = {}
    for pod in pods_de("worker-canal-hnd"):
        feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", "worker-canal-hnd", "--",
                        *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, ESPEC["node_textos"]]), entrada="", tempo=60)
        try:
            lidos[pod] = json.loads(feito.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            lidos[pod] = {"abuso": False, "alternativas": False}
    return lidos


def jornada_do_prazo():
    """KAM-360: as decisoes D1 e D3 do KAM-353, medidas em `staging` (o D2 e o D3 no HND: `jornada_dos_textos`).

    A passagem sem colega ha 25 h: a volta do lote pausa a conversa (`sem_humano_24h`) e o HND manda as
    alternativas (D3, o texto aprovado). O cliente calado ha 25 h, e a passagem ja fora de `waiting`: a
    volta seguinte devolve a conversa a `bot` (o prazo da pausa, D1). O tempo anda pela base: as duas
    datas do contacto sintetico recuam 25 h, e mais nada.
    """
    cliente = Cliente()
    cliente.consentir("Boa tarde, tem capas de telemovel?")
    passagem = pedir_humano(cliente)
    if not re.match(r"^[0-9a-zA-Z-]+$", passagem):
        raise Falhou("a passagem veio num formato que nao se pode por numa consulta")
    sql("/*q:envelhecer-passagem*/ UPDATE platform.handoffs SET opened_at = opened_at - interval '25 hours' "
        "WHERE handoff_id = '%s' AND status = 'waiting';" % passagem)
    volta_do_lote()
    cliente.exigir_modo("sem colega ha 24 h", "pausada")
    chave = "hnd:%s:timeout" % passagem
    alternativas = esperar(lambda: [l for l in sql(
        "/*q:alternativas*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
        "WHERE contact_id = '%s' AND idempotency_key = '%s';" % (cliente.contacto, chave)) if de(l) in FINAIS] or None)
    emitir("as alternativas", bool(alternativas), invariante="I1", decisao="D3", contact_id=cliente.contacto,
           saida=[{"outbound_id": l[0], "estado": l[1], "desfecho": de(l)} for l in alternativas or []])
    if not alternativas:
        raise Falhou("I1: a passagem expirou e as alternativas nao sairam em %d s" % PRAZO)
    # O prazo nao reactiva com uma passagem `waiting`: espera-se que o HND a expire.
    if not esperar(lambda: um("/*q:estado-passagem*/ SELECT status FROM platform.handoffs WHERE handoff_id = '%s';"
                              % passagem) not in ("", "waiting"), 30):
        raise Falhou("a passagem expirada continua `waiting` ao fim de 30 s")
    sql("/*q:envelhecer-conversa*/ UPDATE platform.conversations SET last_inbound_at = last_inbound_at - "
        "interval '25 hours' WHERE contact_id = '%s';" % cliente.contacto)
    volta_do_lote()
    if esperar(lambda: cliente.modo() == "bot", 30) is not True:
        emitir("prazo da pausa", False, decisao="D1", contact_id=cliente.contacto, modo=cliente.modo() or None)
        raise Falhou("D1: o cliente calado ha 25 h continua em %r, e nao em 'bot'" % cliente.modo())
    emitir("prazo da pausa", True, decisao="D1", contact_id=cliente.contacto, modo="bot")
    cliente.exigir_substitutas()


def jornada_dos_textos():
    """KAM-360: cada Pod do HND tem os textos aprovados da pausa por abuso e das alternativas (D2, D3)."""
    textos = textos_do_hnd()
    aprovados = bool(textos) and all(v.get("abuso") and v.get("alternativas") for v in textos.values())
    emitir("os textos aprovados no HND", aprovados, decisao="D2 e D3", pods=textos)
    if not aprovados:
        raise Falhou("D2/D3: um Pod do HND nao manda os textos aprovados (`KAMBA_TEXTOS_DA_PAUSA`)")


def pods_de(deployment):
    """Os Pods de um servico, pela etiqueta dos manifestos (`gerar.py`, `NOME`)."""
    feito = kubectl("-n", ESPACO, "get", "pods", "-l", "app.kubernetes.io/name=" + deployment,
                    "--field-selector=status.phase=Running", "-o", "name", tempo=60)
    return [l.strip() for l in feito.stdout.splitlines() if l.strip().startswith("pod/")] if feito.returncode == 0 else []


def hora():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def metricas(horas=None):
    """Os contadores de cada Pod dos tres processos que enviam, `{pod: texto}`; `None` quando um nao se leu.

    `horas` recebe a hora a que cada Pod se leu: um a um, a volta inteira ja levou 30 s.
    """
    linhas = {}
    for deployment in ESPEC["enviadores"]:
        pods = pods_de(deployment)
        if not pods:
            return None
        for pod in pods:
            feito = kubectl("-n", ESPACO, "exec", "-i", pod, "-c", deployment, "--",
                            *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, ESPEC["node_metricas"]]),
                            entrada="", tempo=60)
            if feito.returncode != 0:
                return None
            linhas[pod] = feito.stdout
            if horas is not None:
                horas[pod] = hora()
    return linhas



def recusas_no_registo(pod, deployment):
    """A hora e o codigo de cada recusa que o Pod registou, logo a seguir a conta-la. Mais nenhum campo sai daqui."""
    feito = kubectl("-n", ESPACO, "logs", pod, "-c", deployment,
                    "--since=%ds" % (int(time.monotonic() - INICIO) + 60), tempo=60)
    if feito.returncode != 0:
        return None
    vistas = []
    for linha in feito.stdout.splitlines():
        try:
            registo = json.loads(linha)
        except ValueError:
            continue
        if isinstance(registo, dict) and registo.get("outcome") in ("envio_recusado", "envio_a_corrigir"):
            vistas.append([registo.get("ts"), registo.get("error_code")])
    return vistas


def prova_da_desistencia(antes, medidas, medir, contactos):
    """O que decide uma jornada vermelha, escrito antes da limpeza: so horas, codigos e identificadores internos.

    Uma leitura a mais, que **nao muda o veredicto**: se os contadores chegarem as recusas, a que faltava
    contou tarde; se nao chegarem, perdeu-se. O registo de cada Pod diz a que horas ele contou cada uma.
    """
    medir()
    leituras = [{"recusas_na_base": m[1], "contadas": m[2], "base_lida_em": m[4], "pods": {
        pod: {"lido_em": m[3].get(pod), "subiu": contador(texto, "outbound_window_closed_total", "SEND_FAILED")
              - contador(antes.get(pod, ""), "outbound_window_closed_total", "SEND_FAILED")}
        for pod, texto in (m[0] or {}).items()}} for m in medidas]
    linhas = sql("/*q:recusas*/ SELECT id, to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"'), "
                 "error_code::text FROM platform.outbound_messages WHERE contact_id IN (%s) AND state = 'failed' "
                 "ORDER BY created_at;" % contactos)
    emitir("prova da desistencia", False, leituras=leituras, a_ultima_e_so_prova=True,
           recusas=[{"outbound_id": l[0], "criada_em": l[1], "codigo": l[2]} for l in linhas],
           registo={pod: recusas_no_registo(pod, d) for d in ESPEC["enviadores"] for pod in pods_de(d)})


def jornada_da_desistencia(antes):
    """KAM-353 (P6): cada envio que a Graph recusou deixa rasto e conta.

    O destino sintetico e recusado pela Graph (`RECUSAS_DO_DESTINO`): cada linha `failed` dos contactos
    da jornada com um desses codigos e um envio largado, e a soma do
    `outbound_window_closed_total{motivo="SEND_FAILED"}` dos tres processos que enviam tem de ter subido
    pelo menos outras tantas. Outro trafego so a faz subir mais; um reinicio de um Pod a meio poe o dele
    a zero e a medicao fica inconclusiva (e diz-se).

    KAM-622: mostra tambem `como_ensaio` e `como_cliente` (`outbound_refused_total`), que **nao mudam o
    veredicto**. So o segundo acende o alerta; numa verificacao limpa fica a zero.

    KAM-457: uma recusa que caia entre a leitura dos contadores e a contagem na base esta numa e nao na
    outra. A medicao inteira repete-se: uma vez pelo menos, e enquanto nao passarem `ACERTO`
    segundos desde o inicio. **A ordem e de proposito**: contadores primeiro, base depois. Ao contrario, uma recusa tardia que contasse tapava outra que nunca contou.
    """
    contactos = ", ".join("'%s'" % c.contacto for c in clientes if c.contacto) or "NULL"
    medidas = []

    def medir():
        horas = {}
        depois = metricas(horas)
        falhadas = int(um("/*q:falhadas*/ SELECT count(*) FROM platform.outbound_messages WHERE contact_id IN (%s) "
                          "AND state = 'failed' AND error_code::text IN (%s);"
                          % (contactos, ", ".join("'%s'" % r for r in ESPEC["recusas"]))) or 0)
        lidos = antes is not None and depois is not None
        subiu = subida(antes, depois, "outbound_window_closed_total", "SEND_FAILED") if lidos else None
        medidas.append((depois, falhadas, subiu, horas, hora()))
        # Um `/metrics` por ler ou um Pod reiniciado nao se resolvem a espera: para logo, e diz-se.
        return subiu is None or subiu >= falhadas

    # Pelo menos uma repeticao, por mais que a primeira demore: a 2026-12-24 ela levou os 30 s inteiros
    # (cinco Pods, um a um), o prazo acabou com ela e a jornada ficou vermelha sem ter repetido.
    fim = time.monotonic() + ACERTO
    if not medir():
        esperar(medir, fim - time.monotonic())
    depois, falhadas, subiu = medidas[-1][:3]
    if antes is None or depois is None:
        emitir("desistencia com rasto", False, falhadas=falhadas, por_medir="um /metrics dos que enviam nao se leu")
        raise Falhou("o /metrics de um dos processos que enviam nao se leu")
    sem_turno = subida(antes, depois, "reply_suppressed_total", "sem_turno")
    emitir("desistencia com rasto", subiu is not None and subiu >= falhadas, falhadas=falhadas, contadas=subiu,
           medidas=[[m[1], m[2]] for m in medidas], suprimidas_sem_turno=sem_turno, pods=len(depois),
           janela_fechada=subida(antes, depois, "outbound_window_closed_total", "WINDOW_CLOSED"),
           como_ensaio=subida(antes, depois, "outbound_refused_total", "ensaio", "destino"),
           como_cliente=subida(antes, depois, "outbound_refused_total", "cliente", "destino"))
    if subiu is None:
        raise Falhou("inconclusivo: um Pod dos que enviam reiniciou ou desapareceu a meio")
    if subiu < falhadas:
        # A `limpar` apaga as linhas a seguir: sem isto, a falha de 2026-12-24 ficou por decidir duas vezes.
        try:
            prova_da_desistencia(antes, medidas, medir, contactos)
        except Exception as erro:  # noqa: BLE001 - a prova que falhe nao muda o veredicto nem impede a limpeza
            emitir("prova da desistencia", False, por_medir=type(erro).__name__)
        raise Falhou("P6: %d envio(s) recusados pela Graph e so %d contado(s)" % (falhadas, subiu))


def esperar_pelos_avisos(lista, desde):
    """`SOSSEGO` segundos seguidos sem avisos por tratar: um turno do Assistente ainda a correr nao tem aviso na base, e
    so se ve quando a resposta nasce. Com o prazo esgotado levanta, e **os dados ficam**: apaga-los punha na fila de
    mortos os avisos que falta tratar."""
    fim, limpo = time.monotonic() + ESPERA_DOS_AVISOS, None
    while True:
        faltam = sql("/*q:por-tratar*/" + ESPEC["por_tratar"] % {"tenant": TENANT, "desde": desde, "lista": lista})
        agora = time.monotonic()
        if faltam and agora >= fim:
            raise Falhou("nada se apagou na base: %d aviso(s) por tratar ao fim de %d s (%s); contactos: %s" % (
                len(faltam), ESPERA_DOS_AVISOS, ", ".join(" ".join(f) for f in faltam[:5]), lista))
        limpo = None if faltam else (agora if limpo is None else limpo)
        if limpo is not None and agora - limpo >= SOSSEGO:
            return
        time.sleep(5)


def apagar(ordens):
    """Repete so quando a base cortou por prazo: uma resposta atrasada ainda estava a sair."""
    for tentativa in range(1, TENTATIVAS_DA_LIMPEZA + 1):
        try:
            return sql("/*q:limpar*/\n" + ordens)
        except Falhou as erro:
            if "timeout" not in str(erro) or tentativa == TENTATIVAS_DA_LIMPEZA:
                raise
            time.sleep(5)


def limpar():
    """A conversa do Chatwoot e as linhas de cada contacto. Corre sempre, e diz o que ficou."""
    por_ler = 0
    for cliente in clientes:
        # O webhook foi, e o contacto pode ter nascido depois do prazo do `enviar`.
        if cliente.wamids and not cliente.contacto:
            cliente.contacto = esperar(cliente._novo, 30)
            por_ler += not cliente.contacto
    contactos = [c for c in clientes if c.contacto]
    feito = {"contactos": len(contactos)}
    if por_ler:
        feito["erro"] = "%d cliente(s) com mensagem mandada e sem contacto na base" % por_ler
    if not contactos:
        return feito
    lista = ", ".join("'%s'" % c.contacto for c in contactos)
    # A saida acalma antes de apagar, e os avisos tratam-se: um aviso cuja resposta ja nao existe acaba na fila de mortos.
    finais = ESPEC["aceites"] + ("failed", "suppressed_by_human")
    esperar(lambda: not [l for c in contactos for l in c.saida_desde(c.escritas[0]) if l[1] not in finais], 30)
    passagens = [l[0] for l in sql("/*q:todas-passagens*/ SELECT h.handoff_id FROM platform.handoffs h "
                                   "JOIN platform.conversations c ON c.id = h.conversation_id "
                                   "WHERE c.contact_id IN (%s);" % lista)]
    if passagens:
        # Pelo lancador, como o `atendimento`: o ambiente do Chatwoot vem do Secret.
        r = kubectl("-n", ESPACO, "exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--",
                    *(ESPEC["lancador"] + ["bundle", "exec", "rails", "runner", ESPEC["ruby"]]),
                    entrada=json.dumps(passagens), tempo=300)
        try:
            feito["chatwoot"] = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            feito["chatwoot"] = {"erro": "codigo %d" % r.returncode}
    # So agora, junto do DELETE: o passo do Chatwoot demora, e uma resposta podia nascer entretanto.
    esperar_pelos_avisos(lista, min(c.escritas[0] for c in contactos))
    wamids = ", ".join("'%s'" % w for c in clientes for w in c.wamids)
    apagar(ordens_da_limpeza(ESPEC["limpeza"], lista, wamids))
    feito["contactos_restantes"] = int(um("/*q:restante*/ SELECT count(*) FROM platform.contacts "
                                          "WHERE contact_id IN (%s);" % lista) or 0)
    return feito


resultado, codigo = "passou", 0
try:
    antes = metricas()
    for jornada in (jornada_do_parar, jornada_do_humano, jornada_do_prazo):
        emitir(jornada.__name__, True, inicio=True)
        jornada()
    jornada_da_desistencia(antes)
    jornada_dos_textos()
except Falhou as erro:
    resultado, codigo = "falhou", 1
    print("jornada: " + str(erro), file=sys.stderr)
    # Uma limpeza que tambem falha levanta por cima do que falhou primeiro, e e esse que se quer saber.
    por_baixo = erro.__context__
    while por_baixo is not None:
        print("jornada: e antes disso: " + (str(por_baixo) if isinstance(por_baixo, Falhou) else type(por_baixo).__name__), file=sys.stderr)
        por_baixo = por_baixo.__context__
except BaseException:
    # Um erro do proprio guiao, ou um sinal: a linha do fim nao pode dizer que passou. A excepcao sai depois da limpeza.
    resultado, codigo = "falhou", 1
    raise
finally:
    # Nada daqui impede a limpeza: um `print` com o `ssh` caido tambem levanta, e por isso o erro so se diz depois dela.
    falhas = []
    for passo in AO_FIM:
        try:
            if not passo():
                falhas.append(passo.__name__)
        except Exception as erro:  # noqa: BLE001
            falhas.append("%s: %s" % (passo.__name__, erro))
    if falhas:
        resultado, codigo = "falhou", 1
    try:
        limpeza = limpar()
    except Falhou as erro:
        limpeza, codigo = {"erro": str(erro)}, 1
        print("jornada: a limpeza falhou: " + str(erro), file=sys.stderr)
    if limpeza.get("contactos_restantes") or "erro" in limpeza or "erro" in limpeza.get("chatwoot", {}):
        codigo = 1
    if falhas:
        print("jornada: antes da limpeza falhou " + "; ".join(falhas), file=sys.stderr)
    emitir("fim", codigo == 0, resultado=resultado, limpeza=limpeza, reposto=not POR_REPOR, duracao_s=round(time.monotonic() - INICIO, 1))
sys.exit(codigo)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    # O preludio do `segredos` so ate as duas travas: sem escrever o espaco e sem ler o Secret.
    preludio = valores.GUIAO[: valores.GUIAO.index("\nespaco = kubectl(")].replace('"segredos: "', '"jornada: "')
    especificacao = {
        "ambiente": ambiente,
        "kubectl": kubectl,
        "espaco": gerar.espaco(),
        "lancador": list(fonte.LANCADOR),
        "tenant": TENANT,
        "prazo": PRAZO_DA_SAIDA_S,
        "aceites": list(ACEITES),
        "recusas": list(RECUSAS_DO_DESTINO),
        "limpeza": list(LIMPEZA),
        "por_tratar": SQL_POR_TRATAR,
        "admin": configuracao["POSTGRES_USER"],
        "base": configuracao["KAMBA_DB_NAME"],
        "ruby": RUBY,
        "node": NODE,
        "node_hmac": NODE_HMAC,
        "node_metricas": NODE_METRICAS,
        "enviadores": list(ENVIADORES),
        "volta": VOLTA,
        "node_textos": NODE_TEXTOS,
    }
    codificada = base64.b64encode(json.dumps(especificacao).encode()).decode()
    # A especificacao chega como lista; o `desfecho` compara com tuplos.
    tuplos = 'ESPEC["aceites"] = tuple(ESPEC["aceites"]); ESPEC["recusas"] = tuple(ESPEC["recusas"])\n'
    return preludio.replace("@ESPEC@", codificada) + "\n" + tuplos + FUNCOES + A_REPOR + DESVIO + CORPO


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh` (`--ssh`, `--chave`), ou aqui com o `kubectl` do `aplicar` (`--kubeconfig`, `--contexto`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    if getattr(opcoes, "kubeconfig", None):
        kubectl = ["kubectl", "--kubeconfig", str(opcoes.kubeconfig), "--context", opcoes.contexto]
        transporte = transporte or [sys.executable, "-"]
    else:
        kubectl = ["k3s", "kubectl"]
        transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, kubectl, configuracao), tempo=TEMPO_DO_GUIAO)


def argumentos(analisador) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
    analisador.add_argument("--reserva", help="o id de uma reserva que ja se tem (`reserva tomar`): mede dentro dela (KAM-468)")
