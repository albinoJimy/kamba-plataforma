"""O carrinho guardado e o lembrete dele em `staging` (KAM-393).

Ferramenta de medicao, nao gate: reusa o guiao do G2 e as chamadas da `carrinho`, e limpa o contacto sintetico no fim.
**Sobe o preco do `stg-cabo` em 100 Kz enquanto corre** (um ou dois minutos) e repoe-no. Demora ate dezasseis minutos,
porque espera pela volta do *job*. **Corre a qualquer hora**; perto das 08:00 e das 20:00 de Luanda espera que a hora mude.

1. o cliente junta dois artigos: ficam guardados no COM, com um lembrete por sair;
2. a conversa dele apaga-se do *checkpoint*, como faz a retencao, e o dono sobe o preco;
3. ele diz «ola», e toca em «Ver o carrinho» se o menu de entrada estiver ligado: recebe o carrinho com o preco de agora, dito que mudou, e um botao novo;
4. passam tres horas (empurram-se na base): o `CronJob` `lembretes` escreve o lembrete, uma vez, com os dois botoes, e o
   consumidor entrega-o a Meta. **De noite** o `CronJob` tem de o adiar por `HORAS_DE_SILENCIO`, e quem o escreve depois
   e o codigo instalado no Pod do COM, chamado daqui sem a regra da noite e **so para este carrinho**: outro cliente com um
   lembrete a espera da manha nao o recebe agora. Nenhum servico tem interruptor para isto, e por isso `prod` nao o pode ligar;
5. «Esvaziar carrinho» larga-o, e um «ola» a seguir ja nao o traz;
6. outro carrinho, e «cancelar»: larga-o e cala o lembrete dele.

**Limites.** O destino e sintetico: a Graph recusa-o, como no G2, e o que se mede e o envio chegar la. Nao cria encomendas,
porque nao se apagam: que uma encomenda fecha o carrinho e cala o lembrete mede-se no gate 8, com a base verdadeira.

`python -m k3s_staging --root .. carrinho-guardado --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, carrinho, conversa, jornada, stock, valores

MEDICAO = r'''
ACTOR = "medicao-KAM-393"
# Duas voltas do *job*, e a folga de um Pod a nascer.
ESPERA_DO_JOB = 660
# De noite o *job* adia. Perto da mudanca nao se sabe qual das duas regras a volta dele apanha.
HORA_DE_LUANDA = "(now() AT TIME ZONE 'Africa/Luanda')::time"
DE_NOITE = "SELECT %s < '08:00' OR %s >= '20:00';" % (HORA_DE_LUANDA, HORA_DE_LUANDA)
NA_MUDANCA = "SELECT %s >= '07:40' AND %s < '08:00' OR %s >= '19:40' AND %s < '20:00';" % ((HORA_DE_LUANDA,) * 4)
# Uma volta do codigo instalado, so com o lembrete deste carrinho e sem as horas de silencio. Corre na pasta do COM.
VOLTA_SEM_SILENCIO = """
import { comTenant } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";
const { tratadorDosCarrinhos } = await import(process.cwd() + "/src/carrinhos/index.ts");
const { darVolta } = await import(process.cwd() + "/src/lembretes/volta.ts");
const lembrete = JSON.parse(process.env.KAMBA_ENSAIO);
const app = new Client({ connectionString: process.env.KAMBA_COM_DB_URL, application_name: "com:medicao-kam-393" });
await app.connect();
try {
  const r = await darVolta({
    semTenant: async () => [lembrete],
    noTenant: (tenant, trabalho) => comTenant(app, tenant, () => trabalho(app)),
    tratadores: { carrinho: tratadorDosCarrinhos(process.env, () => false) },
    agora: () => new Date(),
  });
  console.log(JSON.stringify(r));
} finally {
  await app.end();
}
"""
NA_PASTA_DO_COM = 'cd services/com && KAMBA_ENSAIO="$1" exec node --input-type=module -e "$0"'


def guardado(cliente):
    """`[id, estado, linhas, estado do lembrete, motivo]` do carrinho mais recente do cliente."""
    linhas = sql("/*q:guardado*/ SELECT c.saved_cart_id, c.estado, jsonb_array_length(c.linhas), coalesce(r.estado, ''), "
                 "coalesce(r.motivo, '') FROM platform.saved_carts c LEFT JOIN platform.reminders r "
                 "ON r.tenant_id = c.tenant_id AND r.tipo = 'carrinho' AND r.referencia_id = c.saved_cart_id "
                 "WHERE c.contact_id = '%s' ORDER BY c.criado_at DESC LIMIT 1;" % cliente.contacto)
    return linhas[0] if linhas else None


def esquecer_a_conversa(cliente):
    """O que a retencao faz a uma conversa parada: sem *checkpoint*, so o COM sabe do carrinho."""
    fio = "%s:%s" % (TENANT, cliente.contacto)
    sql("/*q:esquecer*/ BEGIN; DELETE FROM lg.checkpoint_writes WHERE thread_id = '%s'; "
        "DELETE FROM lg.checkpoints WHERE thread_id = '%s'; COMMIT;" % (fio, fio))


def passam_tres_horas(cliente):
    """O tempo empurra-se na base, so para este cliente: o lembrete dele fica por sair agora."""
    sql("/*q:passam-tres-horas*/ BEGIN; UPDATE platform.conversations SET last_inbound_at = last_inbound_at - "
        "interval '3 hours' WHERE contact_id = '%s'; UPDATE platform.reminders SET enviar_at = now(), proxima_at = now() "
        "WHERE contact_id = '%s' AND estado = 'pendente'; COMMIT;" % (cliente.contacto, cliente.contacto))


def chegou_a_hora(cliente):
    sql("/*q:chegou-a-hora*/ UPDATE platform.reminders SET enviar_at = now(), proxima_at = now() "
        "WHERE contact_id = '%s' AND estado = 'pendente';" % cliente.contacto)


def escrever_sem_silencio(cliente, carrinho):
    """De noite: o codigo instalado, para este carrinho e mais nenhum."""
    linha = sql("/*q:lembrete*/ SELECT reminder_id FROM platform.reminders WHERE tenant_id = '%s' AND contact_id = '%s' "
                "AND tipo = 'carrinho' AND referencia_id = '%s';" % (TENANT, cliente.contacto, carrinho))
    pedido = json.dumps({"reminder_id": linha[0][0], "tenant_id": TENANT, "tipo": "carrinho", "referencia_id": carrinho})
    chegou_a_hora(cliente)
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/com", "-c", "com", "--",
                    *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA_DO_COM, VOLTA_SEM_SILENCIO, pedido]), entrada="", tempo=60)
    if feito.returncode != 0:
        raise Falhou("a volta sem silencio nao correu (codigo %d)" % feito.returncode)


def o_que_ficou_a_meio(cliente):
    """Um "ola". KAM-383: com a flag do menu, oferece o carrinho num botao, e so o toque o abre."""
    r = escrever(cliente, "ola")
    oferecido = [t for t, i in r["opcoes"].items() if i.startswith("cart:retomar:")]
    return tocar(cliente, r, oferecido[0]) if oferecido else r


def medir_o_guardado():
    for deployment, flag in (("agr", "KAMBA_CARRINHO_GUARDADO"), ("com", "KAMBA_CARRINHO_GUARDADO"),
                             ("com", "KAMBA_LEMBRETE_DO_CARRINHO")):
        valor = flag_do_pod(deployment, flag)
        exigir("a flag %s no %s" % (flag, deployment), valor == "ligada", "esta desligada", flag=valor)
    while um("/*q:mudanca*/ " + NA_MUDANCA) == "t":
        time.sleep(30)
    actual = oferta(CABO)
    if actual["precoTipo"] != "fixo":
        raise Falhou("inconclusivo: o %s nao tem preco fixo" % CABO)
    antes = int(actual["precoMinor"])
    posto = antes + SUBIDA
    cliente = Cliente()
    cliente.consentir("ola")
    escrever(cliente, "quero comprar carregador")
    velho = escrever(cliente, "quero 2 cabos USB")
    primeiro = guardado(cliente)
    exigir("guarda o carrinho e marca o lembrete", primeiro is not None and primeiro[1:] == ["aberto", "2", "pendente", ""] and
           "Confirmar" in velho["opcoes"], "nao guardou os dois artigos, ou nao marcou", guardado=primeiro)
    try:
        gravar_preco(posto)
        esquecer_a_conversa(cliente)
        r = o_que_ficou_a_meio(cliente)
        exigir("volta com o preco de agora", "Cabo USB" in r["texto"] and "Carregador" in r["texto"] and "mudou" in r["texto"] and
               kz(posto) in r["texto"] and r["opcoes"].get("Confirmar") not in (None, velho["opcoes"]["Confirmar"]),
               "nao trouxe o carrinho revalidado", reply_id=r["id"], artigos=["Cabo USB" in r["texto"], "Carregador" in r["texto"]],
               diz_que_mudou="mudou" in r["texto"], preco_novo=kz(posto) in r["texto"])
    finally:
        with a_repor():
            repor_o_preco(antes, posto)
    visto = guardado(cliente)
    exigir("continua a ser o mesmo", visto == primeiro, "abriu outro carrinho, ou perdeu o lembrete", guardado=visto)
    passam_tres_horas(cliente)
    inicio = time.monotonic()
    de_noite = um("/*q:noite*/ " + DE_NOITE) == "t"
    esperar(lambda: guardado(cliente)[3:] != ["pendente", ""], ESPERA_DO_JOB)
    if de_noite:
        visto = guardado(cliente)
        exigir("de noite o job adia o lembrete", visto[3:] == ["pendente", "HORAS_DE_SILENCIO"],
               "o job nao respeitou as horas de silencio, ou nao correu", guardado=visto, espera_s=round(time.monotonic() - inicio))
        escrever_sem_silencio(cliente, primeiro[0])
    visto = guardado(cliente)
    exigir("o lembrete escreve-se sem a regra da noite" if de_noite else "o job escreve o lembrete", visto[3:] == ["emitido", ""], "o lembrete nao foi emitido", guardado=visto,
           espera_s=round(time.monotonic() - inicio))
    ler = lambda: sql("/*q:enviado*/ SELECT id, state, coalesce(error_code::text, '') FROM platform.outbound_messages "
                      "WHERE contact_id = '%s' AND idempotency_key LIKE '%%:reminder:carrinho';" % cliente.contacto)
    # Um destino sintetico nunca entrega, e o que sai a seguir pode esperar por isso (2 min 40 s no KAM-400).
    esperar(lambda: [l for l in ler() if de(l) in FINAIS], 240)
    linhas = ler()
    exigir("chega a Meta uma vez", len(linhas) == 1 and de(linhas[0]) in FINAIS, "nao chegou, ou chegou mais do que uma vez",
           saida=[{"outbound_id": l[0], "estado": l[1], "codigo": l[2] or None, "desfecho": de(l)} for l in linhas])
    botoes = um("/*q:botoes*/ SELECT encode(convert_to(botoes::text, 'UTF8'), 'hex') FROM platform.agent_replies "
                "WHERE contact_id = '%s' AND chave = '%s:reminder:carrinho';" % (cliente.contacto, primeiro[0]))
    lembrete = {"opcoes": {o["titulo"]: o["id"] for o in json.loads(bytes.fromhex(botoes or "5b5d").decode())}}
    exigir("leva os dois botoes", sorted(lembrete["opcoes"]) == ["Esvaziar carrinho", "Ver o carrinho"], "faltam botoes",
           botoes=len(lembrete["opcoes"]))
    r = tocar(cliente, lembrete, "Esvaziar carrinho")
    visto = guardado(cliente)
    exigir("Esvaziar carrinho larga-o", visto[:2] == [primeiro[0], "largado"] and "Confirmar" not in r["opcoes"],
           "o carrinho ficou", reply_id=r["id"], guardado=visto)
    r = escrever(cliente, "ola")
    exigir("largado nao volta", "Confirmar" not in r["opcoes"] and
           not any(i.startswith("cart:") for i in r["opcoes"].values()), "o carrinho largado voltou", reply_id=r["id"])
    escrever(cliente, "quero comprar carregador")
    novo = guardado(cliente)
    exigir("outra compra abre outro", novo[0] != primeiro[0] and novo[1] == "aberto" and novo[3] == "pendente",
           "nao abriu outro carrinho com o lembrete dele", guardado=novo)
    escrever(cliente, "cancelar")
    visto = guardado(cliente)
    exigir("cancelar cala o lembrete", visto[:2] == [novo[0], "largado"] and visto[3] == "cancelado",
           "o carrinho ou o lembrete ficaram", guardado=visto)
    if encomendas(cliente):
        raise Falhou("a medicao criou uma encomenda, e ela fica na loja de ensaio")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("carrinho-guardado: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    with dono_desviado():\n        medir_o_guardado()\n")
    # As chamadas do painel sao da `stock` e as da conversa sao da `carrinho`; o ACTOR daqui fica por cima.
    return texto.replace(conversa.ANCORA, stock.MEDICAO + carrinho.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    # O tecto do G2 leva mais a espera pelo *job*, de cinco em cinco minutos, e a da mudanca da hora.
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO + 2100)
