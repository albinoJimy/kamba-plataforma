/**
 * O anfitrião do HND: as duas rotas que levam o *handoff* à máquina de modos
 * (KAM-329, critérios 1 e 2).
 *
 * - `POST /internal/handoff` — o AGR pede uma pessoa. Autenticada pelo
 *   `x-kamba-interno` (a credencial de rede do KAM-025). O HND abre a passagem
 *   no provedor e, **só se ele aceitou** (`waiting`), a máquina dispara
 *   `handoff_pedido`. Responde 200 com o `external_id`, ou 503 numa passagem
 *   `degraded` — e o AGR degrada (§11.5).
 * - `POST /hnd/callback/:tenantId` — o *agent bot* do Chatwoot. Autenticada pela
 *   assinatura do Chatwoot com o `secret` do bot deste tenant (KAM-333; o `receber`
 *   do HND, §3.15); com `resolved`, a
 *   máquina dispara `handoff_resolvido`.
 * - `POST /internal/modos/pausa` — o AGR pausa a conversa (o *handoff* degradou,
 *   ou o cliente abusou). Mesma credencial da primeira; a máquina dispara
 *   `pausa_do_assistente` (emenda 1.171, aceite a 2026-12-10). Responde 200 com
 *   o modo que fica, ou 404 quando a conversa não é deste tenant.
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
  type Veredicto,
  assinaturaDoChatwootValida,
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
  readonly log?: Logger;
}

/** Uma assinatura que nao confere: um texto com espacos, que nenhum `secret` gerado e. */
const ASSINATURA_ERRADA = "assinatura que nao confere";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Os seis campos, todos texto não vazio; os três identificadores em UUID. */
function lerPedido(corpo: unknown): (PedidoDaPassagem & { readonly mensagem?: string }) | null {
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
  };
}

/** O tecto do texto da passagem: o do corpo de uma mensagem de texto da Graph. */
export const TECTO_DA_MENSAGEM = 4_096;

/** Os dois motivos da `PortaDeModos.pausar` do AGR (`handoff/servico.py`, `vendedor/nos.py`). */
export const MOTIVOS_DA_PAUSA = ["handoff_degradado", "abuso"] as const;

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
    m.log?.excepcao(erro, "tratador_falhou");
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
      return c.json({ estado: aberto.estado }, 503);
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
        if (!desconhecida && alvo.motivo === "handoff_degradado") await m.avisarPausa?.(alvo);
      });
    return c.json({ aceite: true }, 200);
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
    // A recusa é uma só, sem o motivo: o motivo conta-se no HND, e no corpo era
    // um oráculo («sem_secret» contra «conta_desconhecida») sobre outro tenant.
    return v.aceite ? c.json({ ok: true }, 200) : c.json({ error: "unauthorized" }, 401);
  });

  return app;
}
