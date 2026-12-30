/**
 * O anfitrião do HND: as rotas que levam o *handoff* à máquina de modos
 * (KAM-329, critérios 1 e 2).
 *
 * - `POST /internal/handoff` — o AGR pede uma pessoa. Autenticada pelo
 *   `x-kamba-interno` (a credencial de rede do KAM-025). O HND abre a passagem
 *   no provedor e, **só se ele aceitou** (`waiting`), a máquina dispara
 *   `handoff_pedido`. Responde 200 com o `external_id`, ou 503 numa passagem
 *   `degraded` — e o AGR degrada (§11.5). Leva `por_configurar: true` quando à loja
 *   falta a conta ou um segredo do atendimento (KAM-447).
 * - `POST /hnd/callback/:tenantId` — o *agent bot* do Chatwoot. Autenticada pela
 *   assinatura do Chatwoot com o `secret` do bot deste tenant (KAM-333; o `receber`
 *   do HND, §3.15); com `resolved`, a
 *   máquina dispara `handoff_resolvido`.
 * - `POST /internal/modos/pausa` — o AGR pausa a conversa (o *handoff* degradou,
 *   ou o cliente abusou). Mesma credencial da primeira; a máquina dispara
 *   `pausa_do_assistente` (emenda 1.171, aceite a 2026-12-10). Responde 200 com
 *   o modo que fica, ou 404 quando a conversa não é deste tenant.
 * - `POST /internal/rascunho` — o `postDraft` do concierge (KAM-377). Mesma credencial da
 *   pausa (só a do AGR); publica o rascunho como nota privada na conversa do contacto no
 *   Chatwoot e responde 200 com o `external_id`, ou 503 — e o AGR degrada (§11.5). A decisão
 *   do operador volta pelo `/hnd/callback/:tenantId`, numa nota privada com um comando.
 * - `POST /internal/nota` — o aviso que o cliente ainda não recebeu, ao colega que o atende
 *   (KAM-475). Mesma credencial da pausa. Responde 200 com `saiu`: `false` quando não há
 *   passagem aberta, e 503 quando ela ainda não tem conversa no Chatwoot ou ele não responde.
 *
 * O processo que monta isto (o `Handoff` com o cliente do Chatwoot, os *tokens*
 * do cofre, a fila do espelho e a retoma) não nasce aqui: o Chatwoot de
 * *staging* não tem conta nenhuma, e o seu arranque é o credor nomeado na
 * verificação do KAM-329.
 */

import {
  CABECALHO_DA_ASSINATURA_DO_CHATWOOT,
  CABECALHO_DO_MOMENTO_DO_CHATWOOT,
  type Corpo,
  type NotaDoOperador,
  TECTO_DO_TEXTO,
  type Veredicto,
  assinaturaDoChatwootValida,
  codigoDoErro,
  lerNotaDoOperador,
  segredoConfere,
} from "@kamba/core-ts/hnd";
import type { Logger } from "@kamba/core-ts/logger";
import {
  ConversaDesconhecidaError,
  type MaquinaDeModos,
  type PedidoDaPassagem,
  type passagemPelaMaquina,
} from "@kamba/core-ts/modos";
import { Hono } from "hono";

/** A credencial de rede, o mesmo cabeçalho do `agr_shim.ts` e do AGR. */
export const CABECALHO_INTERNO = "x-kamba-interno";

export interface MontagemDoHnd {
  readonly passagem: Pick<ReturnType<typeof passagemPelaMaquina>, "abrir" | "receber">;
  readonly maquina: Pick<MaquinaDeModos, "disparar">;
  /** Lida a cada pedido: o segredo roda (`agr_internal_token`). */
  readonly credencial: () => Promise<string> | string;
  /**
   * A da entrada (`hnd_internal_token`, decisao «3A» do fundador de 2026-12-11, KAM-333):
   * vale so no `POST /internal/handoff`. Quem a tem nao pausa conversas nem corre turnos do AGR.
   */
  readonly credencialDaEntrada?: () => Promise<string> | string;
  /** O `secret` do *agent bot* do tenant, com que o Chatwoot assina os *callbacks* (KAM-333). */
  readonly segredoDoBot: (tenantId: string) => Promise<string> | string;
  /**
   * Avisa o cliente de que a conversa pausou, com o texto do motivo: a passagem degradada
   * (KAM-333) ou o abuso (KAM-343, critério 4). Só depois de a pausa ter mudado mesmo a
   * conversa para `pausada`. Ver a rota da pausa.
   */
  readonly avisarPausa?: (alvo: {
    readonly tenantId: string;
    readonly conversationId: string;
    readonly motivo: (typeof MOTIVOS_DA_PAUSA)[number];
  }) => Promise<void>;
  /**
   * O concierge (KAM-377): publica o rascunho no provedor e trata a nota do operador. Sem ele
   * a rota responde 503 e o AGR degrada, como antes.
   */
  readonly rascunho?: {
    readonly publicar: (pedido: PedidoDeRascunho) => Promise<string>;
    readonly decidir: (tenantId: string, nota: NotaDoOperador) => Promise<void>;
  };
  /**
   * A nota ao colega que atende (KAM-475). `false` sem passagem aberta; levanta quando a nota ainda
   * não pode sair. Sem ela a rota responde 503, e o aviso continua guardado.
   */
  readonly nota?: (pedido: PedidoDeNota) => Promise<boolean>;
  readonly log?: Logger;
}

/** O corpo do `POST /internal/nota` (KAM-475). */
export interface PedidoDeNota {
  readonly tenantId: string;
  readonly conversationId: string;
  readonly texto: string;
}

function lerNota(corpo: unknown): PedidoDeNota | null {
  if (typeof corpo !== "object" || corpo === null) return null;
  const c = corpo as Record<string, unknown>;
  if (![c.tenant_id, c.conversation_id].every((v) => typeof v === "string" && UUID.test(v))) return null;
  if (typeof c.texto !== "string" || c.texto.length === 0 || c.texto.length > TECTO_DO_TEXTO) return null;
  return { tenantId: c.tenant_id as string, conversationId: c.conversation_id as string, texto: c.texto };
}

/** O corpo do `POST /internal/rascunho` (KAM-377): o rascunho e a pergunta, sem o resto do estado. */
export interface PedidoDeRascunho {
  readonly tenantId: string;
  readonly contactId: string;
  readonly conversationId: string;
  readonly draftId: string;
  readonly texto: string;
  readonly pergunta: string;
}

/** O `draft_id` é `sha256(thread_id:turn_seq)` em hex (`maquina.draft_id` do AGR). */
const DRAFT_ID = /^[0-9a-f]{64}$/;

function lerRascunho(corpo: unknown): PedidoDeRascunho | null {
  if (typeof corpo !== "object" || corpo === null) return null;
  const c = corpo as Record<string, unknown>;
  if (![c.tenant_id, c.contact_id, c.conversation_id].every((v) => typeof v === "string" && UUID.test(v))) return null;
  if (typeof c.draft_id !== "string" || !DRAFT_ID.test(c.draft_id)) return null;
  if (typeof c.texto !== "string" || c.texto.length === 0 || c.texto.length > TECTO_DO_TEXTO) return null;
  const pergunta = c.pergunta === undefined ? "" : c.pergunta;
  if (typeof pergunta !== "string" || pergunta.length > TECTO_DO_TEXTO) return null;
  return {
    tenantId: c.tenant_id as string,
    contactId: c.contact_id as string,
    conversationId: c.conversation_id as string,
    draftId: c.draft_id,
    texto: c.texto,
    pergunta,
  };
}

/** Uma assinatura que nao confere: um texto com espacos, que nenhum `secret` gerado e. */
const ASSINATURA_ERRADA = "assinatura que nao confere";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Os seis campos, todos texto não vazio; os três identificadores em UUID. */
function lerPedido(corpo: unknown): PedidoDaPassagem | null {
  if (typeof corpo !== "object" || corpo === null) return null;
  const c = corpo as Record<string, unknown>;
  const campos = ["tenant_id", "contact_id", "conversation_id", "handoff_id", "motivo", "resumo"];
  if (!campos.every((k) => typeof c[k] === "string" && (c[k] as string).length > 0)) return null;
  if (![c.tenant_id, c.contact_id, c.conversation_id].every((v) => UUID.test(v as string))) return null;
  return {
    tenantId: c.tenant_id as string,
    contactId: c.contact_id as string,
    conversationId: c.conversation_id as string,
    handoffId: c.handoff_id as string,
    motivo: c.motivo as string,
    resumo: c.resumo as string,
    // KAM-333, critério 5: o texto «humano a caminho» que o AGR compôs (com a
    // apresentação, se for a primeira mensagem). Opcional e limitado.
    ...(typeof c.mensagem === "string" && c.mensagem.length > 0 && c.mensagem.length <= TECTO_DA_MENSAGEM
      ? { mensagem: c.mensagem }
      : {}),
    // KAM-476: o evento que pediu a passagem, com que o AGR confirma o texto se ela só abrir mais tarde. Sem o
    // campo (o AGR de antes) ou com outra coisa nele, não se sabe quem a pediu, e o texto não se guarda.
    ...(c.event_id === null || (typeof c.event_id === "string" && UUID.test(c.event_id)) ? { eventId: c.event_id } : {}),
  };
}

/** O tecto do texto da passagem: o do corpo de uma mensagem de texto da Graph. */
export const TECTO_DA_MENSAGEM = 4_096;

/** Os erros do `pg` sem ligação são `Error` sem classe: o registo tem de os distinguir. */
export function porqueFalhou(erro: unknown): string {
  return erro instanceof Error && /connection timeout|timeout exceeded when trying to connect/i.test(erro.message)
    ? "sem_ligacao_a_base"
    : codigoDoErro(erro);
}

/** Os tres motivos da `PortaDeModos.pausar` do AGR (`handoff/servico.py`, `vendedor/apoio.py`). */
export const MOTIVOS_DA_PAUSA = ["handoff_degradado", "handoff_degradado_perigo", "abuso"] as const;

function lerPausa(corpo: unknown): { tenantId: string; conversationId: string; motivo: (typeof MOTIVOS_DA_PAUSA)[number] } | null {
  if (typeof corpo !== "object" || corpo === null) return null;
  const c = corpo as Record<string, unknown>;
  if (typeof c.tenant_id !== "string" || !UUID.test(c.tenant_id)) return null;
  if (typeof c.conversation_id !== "string" || !UUID.test(c.conversation_id)) return null;
  if (!(MOTIVOS_DA_PAUSA as readonly unknown[]).includes(c.motivo)) return null;
  return { tenantId: c.tenant_id, conversationId: c.conversation_id, motivo: c.motivo as (typeof MOTIVOS_DA_PAUSA)[number] };
}

export function criarAppDoHnd(m: MontagemDoHnd): Hono {
  const app = new Hono();
  app.onError((erro, c) => {
    if (porqueFalhou(erro) === "sem_ligacao_a_base") m.log?.excepcao(erro, "sem_ligacao_a_base");
    else m.log?.excepcao(erro, "tratador_falhou");
    return c.json({ error: "internal" }, 500);
  });

  app.post("/internal/handoff", async (c) => {
    const recebida = c.req.header(CABECALHO_INTERNO) ?? null;
    const confere =
      segredoConfere(recebida, await m.credencial()) ||
      (m.credencialDaEntrada !== undefined && segredoConfere(recebida, await m.credencialDaEntrada()));
    // KAM-333: cada recusa deixa uma linha, sem o corpo. Antes era muda deste lado, e o
    // reteste de 2026-12-14 teve de ser deduzido da base.
    if (!confere) {
      m.log?.warn({ outcome: "passagem_recusada", error_code: "unauthorized" });
      return c.json({ error: "unauthorized" }, 401);
    }
    const pedido = lerPedido(await c.req.json().catch(() => null));
    if (pedido === null) {
      m.log?.warn({ outcome: "passagem_recusada", error_code: "invalid" });
      return c.json({ error: "invalid" }, 400);
    }
    const { aberto } = await m.passagem.abrir(pedido);
    if (aberto.estado !== "waiting") {
      m.log?.warn({ outcome: "passagem_recusada", error_code: `estado_${aberto.estado}`, tenant_id: pedido.tenantId });
      // KAM-447: a entrada diz outra coisa ao cliente quando a loja não tem quem o atenda.
      return c.json({ estado: aberto.estado, ...(aberto.porConfigurar === true ? { por_configurar: true } : {}) }, 503);
    }
    return c.json({ external_id: aberto.externalId, estado: aberto.estado }, 200);
  });

  app.post("/internal/modos/pausa", async (c) => {
    if (!segredoConfere(c.req.header(CABECALHO_INTERNO) ?? null, await m.credencial())) {
      return c.json({ error: "unauthorized" }, 401);
    }
    const alvo = lerPausa(await c.req.json().catch(() => null));
    if (alvo === null) return c.json({ error: "invalid" }, 400);
    // KAM-333, criterio 9: o AGR pede a pausa de dentro do turno, com o advisory lock da
    // conversa na mao, e o `pausa_do_assistente` toma o mesmo lock (ADR-L004). Esperar por ele
    // aqui era um impasse que so o tecto de 10 s do AGR desfazia, e a conversa ficava em `bot`.
    // Responde-se primeiro; a transicao entra quando o turno larga a tranca.
    // shortcut: uma conversa desconhecida ja nao da 404 ao AGR, so `pausa_sem_conversa` no log,
    // e um processo que caia antes da transicao perde a pausa; reve-se se a pausa for por fila.
    // KAM-333: o desenho da degradacao e «mensagem ao cliente, conversa `pausada`» (`02` §14,
    // emenda 1.171). O AGR compoe a mensagem, mas pausa antes de ela sair, e o guarda cala-a
    // (`suppressed_by_human`). Sai daqui, com `doBot: false`, como o «humano a caminho»: so
    // quando esta pausa mudou o modo, para uma repeticao do pedido nao repetir o aviso.
    void m.maquina
      .disparar(alvo, "pausa_do_assistente")
      .then(async (r) => {
        // KAM-343: o abuso tambem pausa antes de a resposta sair, e o guarda calava o `MSG_PAUSADA`.
        if (r.mudou && r.modo === "pausada") await m.avisarPausa?.(alvo);
      })
      .catch(async (erro: unknown) => {
        const desconhecida = erro instanceof ConversaDesconhecidaError;
        m.log?.warn({ outcome: desconhecida ? "pausa_sem_conversa" : "pausa_falhou", tenant_id: alvo.tenantId });
        // KAM-333, decisão 3A: o AGR já não compõe o aviso da degradação quando esta rota
        // respondeu 200, pelo que uma pausa falhada sem aviso deixava o cliente sem mensagem
        // nenhuma. A conversa ficou em `bot`, e o aviso sai daqui na mesma.
        if (!desconhecida && alvo.motivo !== "abuso") await m.avisarPausa?.(alvo);
      });
    return c.json({ aceite: true }, 200);
  });

  app.post("/internal/rascunho", async (c) => {
    if (!segredoConfere(c.req.header(CABECALHO_INTERNO) ?? null, await m.credencial())) {
      m.log?.warn({ outcome: "rascunho_recusado", error_code: "unauthorized" });
      return c.json({ error: "unauthorized" }, 401);
    }
    const pedido = lerRascunho(await c.req.json().catch(() => null));
    if (pedido === null) {
      m.log?.warn({ outcome: "rascunho_recusado", error_code: "invalid" });
      return c.json({ error: "invalid" }, 400);
    }
    if (m.rascunho === undefined) return c.json({ estado: "por_ligar" }, 503);
    try {
      return c.json({ external_id: await m.rascunho.publicar(pedido) }, 200);
    } catch (erro) {
      // O AGR so precisa de saber que nao foi: degrada (§11.5). O porque fica aqui, sem o texto.
      m.log?.warn({
        outcome: "rascunho_nao_publicado",
        tenant_id: pedido.tenantId,
        error_code: codigoDoErro(erro),
      });
      return c.json({ estado: "indisponivel" }, 503);
    }
  });

  app.post("/internal/nota", async (c) => {
    if (!segredoConfere(c.req.header(CABECALHO_INTERNO) ?? null, await m.credencial())) {
      m.log?.warn({ outcome: "nota_recusada", error_code: "unauthorized" });
      return c.json({ error: "unauthorized" }, 401);
    }
    const pedido = lerNota(await c.req.json().catch(() => null));
    if (pedido === null) {
      m.log?.warn({ outcome: "nota_recusada", error_code: "invalid" });
      return c.json({ error: "invalid" }, 400);
    }
    if (m.nota === undefined) return c.json({ estado: "por_ligar" }, 503);
    try {
      return c.json({ saiu: await m.nota(pedido) }, 200);
    } catch (erro) {
      // O AGR repete pela escada. O porque fica aqui, sem o texto.
      m.log?.warn({ outcome: "nota_nao_saiu", tenant_id: pedido.tenantId, error_code: codigoDoErro(erro) });
      return c.json({ estado: "indisponivel" }, 503);
    }
  });

  app.post("/hnd/callback/:tenantId", async (c) => {
    const tenantId = c.req.param("tenantId");
    if (!UUID.test(tenantId)) return c.json({ error: "unauthorized" }, 401);
    const bruto = await c.req.text().catch(() => "");
    let corpo: Corpo = {};
    try {
      const lido: unknown = JSON.parse(bruto);
      if (typeof lido === "object" && lido !== null) corpo = lido as Corpo;
    } catch {
      // Um corpo que nao e JSON fica vazio, e o HND recusa-o (`tipo_desconhecido`).
    }
    // KAM-333: o Chatwoot assina o corpo e nunca manda o `secret` (`assinaturaDoChatwootValida`).
    // Sem os dois cabecalhos vai `null`, e o HND recusa antes de qualquer I/O (`sem_secret`);
    // com uma assinatura que nao confere vai um texto que nunca e o `secret` (`secret_errado`).
    const momento = c.req.header(CABECALHO_DO_MOMENTO_DO_CHATWOOT) ?? null;
    const assinatura = c.req.header(CABECALHO_DA_ASSINATURA_DO_CHATWOOT) ?? null;
    let segredo: string | null = null;
    if (momento !== null || assinatura !== null) {
      const esperado = await m.segredoDoBot(tenantId);
      segredo = assinaturaDoChatwootValida(bruto, momento, assinatura, esperado) ? esperado : ASSINATURA_ERRADA;
    }
    const v: Veredicto = await m.passagem.receber(tenantId, segredo, corpo);
    // KAM-377: a nota do operador numa conversa do concierge, so depois de o `receber` ter
    // autenticado o *callback*. Uma falha nao recusa o *callback*: o `decidir` responde ao
    // operador com a nota `falhou` e regista-a.
    const nota = v.aceite && m.rascunho !== undefined ? lerNotaDoOperador(corpo) : null;
    if (nota !== null) await m.rascunho?.decidir(tenantId, nota);
    // A recusa é uma só, sem o motivo: o motivo conta-se no HND, e no corpo era
    // um oráculo («sem_secret» contra «conta_desconhecida») sobre outro tenant.
    return v.aceite ? c.json({ ok: true }, 200) : c.json({ error: "unauthorized" }, 401);
  });

  return app;
}
