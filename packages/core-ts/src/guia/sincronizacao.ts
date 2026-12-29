/**
 * A sincronização do WhatsApp da loja, do pedido à Meta ao fim no guia (KAM-543).
 *
 * O dono que liga o número que já usa no telemóvel (coexistência) só passa a `verificado` com a sincronização acabada
 * (KAM-093, critério 6). A Meta só a faz se lha pedirem, e ninguém a pedia. Corre na volta do guia do
 * `onboarding-lote`, como `kamba_batch`, sobre todas as lojas:
 *
 * ```text
 * seguir     o canal: o guia de uma loja por abrir cai e volta com ele
 * abrir      a `channel_coexistence` de cada ligação nova, com o prazo de 24 h a contar da hora em que se ligou
 * pedir      os contactos e depois o histórico, uma vez cada, com o token da própria loja
 * varrer     12 h alerta; 24 h fecha ou falha (`Coexistente.varrerPrazos`)
 * derivar    o guia, do que o canal e a `channel_coexistence` dizem
 * ```
 *
 * Os avisos que a Meta manda a seguir trata-os o `worker-canal` (`../coexistencia/avisos.ts`), que só escreve na
 * `channel_coexistence`. **O guia deriva-se da base e nunca de um pedido entre processos**: um deles em baixo só atrasa.
 *
 * **Só se pede com o número confirmado** (KAM-541): o histórico de um número que não é do dono não se vai buscar. O
 * prazo corre na mesma, porque o da Meta também corre.
 *
 * O endereço e a forma do pedido estão CONFIRMADOS na documentação da Meta (2026-12-27) e NÃO VERIFICADOS com o número
 * de uma loja, que espera pela aprovação da aplicação (KAM-102).
 */

import { coexistenteDaSincronizacao, type MetricasDaCoexistencia } from "../coexistencia/index.ts";
import type { ClienteSql, Passo } from "../coexistencia/contrato.ts";
import { linhas } from "../inscricao/sql.ts";
import type { Logger } from "../logger/index.ts";
import { ANFITRIAO_DA_GRAPH, ESPERA_MAXIMA_MS, VERSAO_DA_GRAPH } from "../outbound/cliente.ts";
import { codigoDe } from "./conferencia.ts";

/** Quantas lojas uma volta pede, no máximo, ao mesmo tempo. *Proposta*. */
export const SINCRONIZACOES_POR_VOLTA = 10;

/** Quanto espera um pedido recusado até ao seguinte. *Proposta*. */
export const MINUTOS_ENTRE_PEDIDOS = 10;

/** O `sync_type` de cada passo, na forma da Meta. */
const TIPO_DO_PASSO: Readonly<Record<Passo, string>> = { contactos: "smb_app_state_sync", historico: "history" };

/** Um guia à espera da sincronização, de uma loja que não encerrou, e o canal **dele**. */
const A_ESPERA = `platform.onboarding_guia g
  JOIN platform.onboarding_case c ON c.id = g.onboarding_id
  JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id AND k.waba_id = g.waba_id
   AND k.channel_mode = 'coexistencia' AND k.estado <> 'encerrado'`;
const EM_ABERTO = `g.numero_ligado_at IS NOT NULL
   AND c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado')
   AND NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = c.tenant_id AND t.estado = 'encerrado')
   AND NOT EXISTS (SELECT 1 FROM platform.offboarding_run r WHERE r.tenant_id = c.tenant_id AND r.estado <> 'cancelada')`;
const VIVO = `g.estado IN ('subscrito', 'a_sincronizar') AND NOT g.sincronizado AND ${EM_ABERTO}`;

/** A hora da ligação, como o Node a guarda: ao milissegundo. Sem isto, a mesma ligação parecia sempre mais nova. */
const LIGADO_EM = "date_trunc('milliseconds', g.numero_ligado_at)";

/**
 * Falta um pedido: nem a Meta o aceitou, nem chegou um aviso que prove que o aceitou. **Um aviso só prova depois de se
 * tentar pedir**: a Meta também avisa quando o dono muda um contacto.
 */
const FALTAM_OS_CONTACTOS = "(x.pedido_tentado_em IS NULL OR NOT 'contactos' = ANY (x.passos_feitos))";
const FALTA_O_HISTORICO = `(x.historico_pedido_em IS NULL
        AND (x.pedido_tentado_em IS NULL OR (x.mensagens_vistas = 0 AND NOT 'historico' = ANY (x.passos_feitos))))`;
const POR_PEDIR = `x.estado = 'a_sincronizar' AND (${FALTAM_OS_CONTACTOS} OR ${FALTA_O_HISTORICO})`;

/** As ligações que ainda não têm sincronização aberta, ou têm a da ligação anterior. */
export const SQL_LIGACOES_POR_ABRIR = `
  SELECT k.tenant_id::text AS tenant_id, k.id::text AS channel_id, ${LIGADO_EM} AS ligado_em
    FROM ${A_ESPERA}
    LEFT JOIN platform.channel_coexistence x ON x.tenant_id = k.tenant_id AND x.channel_id = k.id
   WHERE ${VIVO} AND (x.id IS NULL OR x.iniciado_em < ${LIGADO_EM})
   ORDER BY g.numero_ligado_at LIMIT 100`;

/** Reclama as que têm um pedido por fazer e escreve a hora **antes** de falar com a Meta, como na conferência do número. */
export const SQL_RECLAMAR_POR_PEDIR = `
UPDATE platform.channel_coexistence y SET pedido_tentado_em = $1
  FROM (SELECT x.id, k.waba_id, k.phone_number_id, ${FALTAM_OS_CONTACTOS} AS contactos, ${FALTA_O_HISTORICO} AS historico
          FROM ${A_ESPERA}
          JOIN platform.channel_coexistence x ON x.tenant_id = k.tenant_id AND x.channel_id = k.id
         WHERE ${VIVO} AND g.numero_confirmado AND k.estado <> 'desligado'
           AND x.prazo_em > $1 AND x.iniciado_em >= ${LIGADO_EM} AND ${POR_PEDIR}
           AND (x.pedido_tentado_em IS NULL OR x.pedido_tentado_em <= $1::timestamptz - make_interval(mins => $3))
         ORDER BY x.pedido_tentado_em NULLS FIRST, x.prazo_em
         LIMIT $2
           FOR UPDATE OF x SKIP LOCKED) p
 WHERE y.id = p.id
RETURNING y.tenant_id::text AS tenant_id, y.channel_id::text AS channel_id, y.iniciado_em, p.waba_id, p.phone_number_id,
          p.contactos, p.historico`;

/**
 * O guia de uma loja por abrir segue o canal: cai com ele para `desligado`, de onde o dono liga outra vez, e volta se a
 * Meta o repuser sozinha. Vale também num número novo. Uma loja aberta não passa por aqui: reabre pelo painel, com o
 * código (KAM-207), e só cai a que estava a meio de uma religação.
 */
export const SQL_SEGUIR_O_CANAL = `
UPDATE platform.onboarding_guia y
   SET estado = CASE WHEN NOT d.vivo THEN 'desligado' WHEN y.numero_confirmado AND y.sincronizado THEN 'verificado' ELSE 'subscrito' END,
       motivo = NULL, actualizado_at = now()
  FROM (SELECT g.onboarding_id, k.estado <> 'desligado' AS vivo
          FROM platform.onboarding_guia g
          JOIN platform.onboarding_case c ON c.id = g.onboarding_id
          JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id AND k.waba_id = g.waba_id
           AND k.estado <> 'encerrado'
         WHERE ${EM_ABERTO}
           AND CASE WHEN g.estado = 'desligado' THEN k.estado <> 'desligado' AND c.fase <> 'activo'
                    WHEN k.estado = 'desligado' THEN g.estado IN ('subscrito', 'a_sincronizar')
                      OR (g.estado IN ('verificado', 'pronto') AND c.fase <> 'activo') END
           FOR UPDATE OF g SKIP LOCKED) d
 WHERE y.onboarding_id = d.onboarding_id
RETURNING y.estado`;

/**
 * Põe o guia igual ao que a sincronização diz, e só onde difere. Com o número por confirmar fica em `a_sincronizar` já
 * `sincronizado`, e é a conferência que o passa a `verificado`.
 *
 * **Uma loja aberta não falha por isto.** O número dela funciona, e o histórico não se usa: mandar o dono desligá-lo era
 * parar uma loja que vende. A `channel_coexistence` guarda que falhou.
 */
export const SQL_DERIVAR_GUIA = `
UPDATE platform.onboarding_guia y
   SET sincronizado = NOT d.falhou AND d.acabou, actualizado_at = now(),
       estado = CASE WHEN d.falhou THEN 'falhado' WHEN d.acabou AND y.numero_confirmado THEN 'verificado' ELSE 'a_sincronizar' END,
       motivo = CASE WHEN d.falhou THEN 'sincronizacao_vencida' ELSE y.motivo END
  FROM (SELECT g.onboarding_id, x.estado = 'falhado' AND c.fase <> 'activo' AS falhou, x.estado <> 'a_sincronizar' AS acabou
          FROM ${A_ESPERA}
          JOIN platform.channel_coexistence x ON x.tenant_id = k.tenant_id AND x.channel_id = k.id
         WHERE ${VIVO} AND x.iniciado_em >= ${LIGADO_EM} AND k.estado <> 'desligado'
           AND (x.estado <> 'a_sincronizar' OR g.estado = 'subscrito')
           FOR UPDATE OF g SKIP LOCKED) d
 WHERE y.onboarding_id = d.onboarding_id
RETURNING y.estado, y.sincronizado`;

/** Há quanto tempo espera a ligação mais antiga com o número confirmado e um pedido por aceitar; 0 sem nenhuma. */
export const SQL_SINCRONIZACAO_POR_PEDIR = `
  SELECT coalesce(max(extract(epoch FROM now() - g.numero_ligado_at)), 0)::float8 AS valor
    FROM ${A_ESPERA}
    LEFT JOIN platform.channel_coexistence x ON x.tenant_id = k.tenant_id AND x.channel_id = k.id AND x.iniciado_em >= ${LIGADO_EM}
   WHERE ${VIVO} AND g.numero_confirmado AND k.estado <> 'desligado' AND (x.id IS NULL OR ${POR_PEDIR})`;

/**
 * Há quanto tempo espera a sincronização mais antiga por acabar; 0 sem nenhuma. Conta também a que ninguém abriu, e a que
 * passou do prazo até o dono ligar outra vez.
 */
export const SQL_SINCRONIZACAO_POR_ACABAR = `
  SELECT coalesce(max(extract(epoch FROM now() - g.numero_ligado_at)), 0)::float8 AS valor
    FROM ${A_ESPERA}
   WHERE (${VIVO}) OR (g.estado = 'falhado' AND g.motivo = 'sincronizacao_vencida' AND ${EM_ABERTO})`;

/** Porque é que a Meta não aceitou um pedido: um código, nunca o corpo nem o endereço, que levam o número. */
export class PedidoDeSincronizacaoError extends Error {
  override readonly name = "PedidoDeSincronizacaoError";
  readonly motivo: string;

  constructor(motivo: string) {
    super(`a Meta nao aceitou o pedido de sincronizacao: ${motivo}`);
    this.motivo = motivo;
  }
}

export interface PedidoDeSincronizacao {
  readonly token: string;
  readonly phoneNumberId: string;
  readonly passo: Passo;
  readonly base?: string;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
}

/**
 * O pedido já tinha sido aceite: a Meta só aceita um de cada, e a resposta do primeiro perdeu-se. CONFIRMADO na lista de
 * códigos dela, tal como o 2593108, que recusa por já terem passado as 24 h.
 */
const JA_PEDIDO = "2593107";
const FORA_DAS_24H = "2593108";

/** Pede um passo. Devolve o `request_id`, ou `null` se a Meta aceitou sem o dizer, ou já o tinha aceitado. Levanta se ela recusar. */
export async function pedirSincronizacaoAMeta(o: PedidoDeSincronizacao): Promise<string | null> {
  const url = `${o.base ?? ANFITRIAO_DA_GRAPH}/${o.versao ?? VERSAO_DA_GRAPH}/${encodeURIComponent(o.phoneNumberId)}/smb_app_data`;
  const resposta = await (o.buscar ?? fetch)(url, {
    method: "POST",
    headers: { authorization: `Bearer ${o.token}`, "content-type": "application/json" },
    body: JSON.stringify({ messaging_product: "whatsapp", sync_type: TIPO_DO_PASSO[o.passo] }),
    signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
  });
  const corpo = (await resposta.json().catch(() => null)) as { request_id?: unknown; error?: { code?: unknown } } | null;
  if (!resposta.ok) {
    // O código da Meta diz mais do que o HTTP. O registo só leva até seis algarismos.
    const codigo = String(corpo?.error?.code ?? "");
    if (codigo === JA_PEDIDO) return null;
    if (codigo === FORA_DAS_24H) throw new PedidoDeSincronizacaoError("fora_das_24h");
    throw new PedidoDeSincronizacaoError(/^\d{1,6}$/.test(codigo) ? codigo : `recusada_${resposta.status}`);
  }
  const id = corpo?.request_id;
  return typeof id === "string" && /^[\w.:=-]{1,128}$/.test(id) ? id : null;
}

export interface OpcoesDaSincronizacao {
  readonly lote: ClienteSql;
  /** O *token* que **aquela loja** tem para o WABA, pelo cofre (`tokenDoWabaPeloCofre`). Levanta sem ele. */
  readonly tokenDoWaba: (wabaId: string, tenantId: string) => Promise<string>;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
  readonly limite?: number;
  readonly agora?: () => Date;
  readonly log?: Logger;
  readonly metricas?: MetricasDaCoexistencia;
}

export interface VoltaDaSincronizacao {
  /** Os pedidos que a Meta aceitou nesta volta. */
  readonly pedidos: number;
  readonly alertadas: number;
  /** Fecharam no prazo sem a Meta dizer que acabou. */
  readonly fechadas: number;
  readonly falhadas: number;
  /** Os guias que passaram a `verificado`. */
  readonly verificados: number;
  /** Uma por pedido recusado ou passo que a base recusou: o código dela. */
  readonly falhas: readonly string[];
}

/** Uma volta. Não levanta: um passo que falha diz-se em `falhas`, e os outros correm na mesma. */
export async function sincronizarLojas(o: OpcoesDaSincronizacao): Promise<VoltaDaSincronizacao> {
  const agora = o.agora ?? ((): Date => new Date());
  const coex = coexistenteDaSincronizacao({ ...o, agora });
  const falhas: string[] = [];
  const passo = async <T>(fazer: () => Promise<T>, senao: T): Promise<T> => {
    try {
      return await fazer();
    } catch (erro) {
      falhas.push(codigoDe(erro));
      return senao;
    }
  };

  await passo(() => linhas(o.lote, SQL_SEGUIR_O_CANAL, []), []);
  await passo(async () => {
    for (const l of await linhas(o.lote, SQL_LIGACOES_POR_ABRIR, [])) {
      const canal = { channelId: String(l["channel_id"]), channelMode: "coexistencia" as const };
      await coex.abrir(o.lote, String(l["tenant_id"]), canal, l["ligado_em"] as Date);
    }
  }, undefined);

  const reclamadas = await passo(
    () => linhas(o.lote, SQL_RECLAMAR_POR_PEDIR, [agora(), o.limite ?? SINCRONIZACOES_POR_VOLTA, MINUTOS_ENTRE_PEDIDOS]), [],
  );
  const pedidos = await Promise.all(
    reclamadas.map(async (l) => {
      let aceites = 0;
      const [tenantId, channelId, phoneNumberId] = [String(l["tenant_id"]), String(l["channel_id"]), String(l["phone_number_id"])];
      const token = await passo(() => o.tokenDoWaba(String(l["waba_id"]), tenantId), null);
      if (token === null) return 0;
      // Os contactos primeiro, como a Meta manda. Um recusado não prende o outro: cada um só tem 24 horas.
      for (const qual of ["contactos", "historico"] as const) {
        if (l[qual] !== true) continue;
        await passo(async () => {
          const requestId = await pedirSincronizacaoAMeta({
            token, phoneNumberId, passo: qual,
            ...(o.versao === undefined ? {} : { versao: o.versao }),
            ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
          });
          if (await coex.pedidoAceite(o.lote, tenantId, channelId, qual, l["iniciado_em"] as Date, requestId)) aceites += 1;
        }, undefined);
      }
      return aceites;
    }),
  );

  const prazos = await passo(() => coex.varrerPrazos(o.lote), { alertados: [], fechados: [], falhados: [], offboards: [] });
  const derivados = await passo(() => linhas(o.lote, SQL_DERIVAR_GUIA, []), []);
  return {
    pedidos: pedidos.reduce((a, b) => a + b, 0),
    alertadas: prazos.alertados.length,
    fechadas: prazos.fechados.length,
    falhadas: prazos.falhados.length,
    verificados: derivados.filter((l) => l["estado"] === "verificado").length,
    falhas,
  };
}
