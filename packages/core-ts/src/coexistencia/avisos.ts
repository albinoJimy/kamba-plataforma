/**
 * Um aviso da sincronização, do que a entrada pôs na fila até à base (KAM-543). É o braço `ingestao` da entrada.
 *
 * O `Coexistente` do KAM-017 decide; aqui acha-se o canal e dá-se-lhe a transacção. O guia da loja não se toca: quem
 * o acerta é a volta do `onboarding-lote`, a partir da `channel_coexistence`.
 */

import { SQL_CANAIS_DO_WABA } from "../avisos_meta/consultas.ts";
import type { Logger } from "../logger/index.ts";
import { Coexistente } from "./coexistencia.ts";
import type { ClienteSql } from "./contrato.ts";
import { eDeSincronizacao, type KindDeSincronizacao, type Sincronizacao } from "./leitura.ts";
import type { MetricasDaCoexistencia } from "./metricas.ts";

/** O aviso como vai na fila: identificadores nossos e da Meta, e contagens. */
export interface AvisoDeSincronizacao {
  readonly kind: KindDeSincronizacao;
  readonly wabaId: string;
  readonly phoneNumberId: string;
  readonly sincronizacao: Sincronizacao;
}

/** `atrasado`: é de uma ligação anterior. `sem_efeito`: já tinha acabado, ou o canal não sincroniza. */
export type DesfechoDaSincronizacao = "aplicado" | "sem_efeito" | "atrasado" | "sem_canal";

/** Um aviso mais velho do que a ligação é de outra: a Meta repete-os até sete dias. A folga é para relógios diferentes. */
const FOLGA_MS = 60_000;

const contagem = (v: unknown): boolean => Number.isSafeInteger(v) && (v as number) >= 0;

/** O aviso de uma carga. Uma sem a forma é um defeito nosso, e levanta. */
export function avisoDeSincronizacao(carga: unknown): AvisoDeSincronizacao {
  const c = (carga ?? {}) as Partial<AvisoDeSincronizacao>;
  const s = c.sincronizacao;
  const inteiro =
    typeof c.kind === "string" && eDeSincronizacao(c.kind) && typeof c.wabaId === "string" && typeof c.phoneNumberId === "string" &&
    contagem(s?.contactos) && contagem(s?.mensagens) && typeof s?.completo === "boolean" && Array.isArray(s.erros) &&
    (s.ocorridoEm === null || !Number.isNaN(Date.parse(s.ocorridoEm)));
  if (!inteiro) throw new TypeError("wa-gestao: o job nao leva um aviso de sincronizacao");
  return c as AvisoDeSincronizacao;
}

export interface DependenciasDaSincronizacao {
  /** Como `kamba_resolver`: acha o canal. */
  readonly resolvedor: ClienteSql;
  /** Uma transacção como `kamba_app`, no contexto da loja. */
  readonly naLoja: <T>(tenantId: string, trabalho: (bd: ClienteSql) => Promise<T>) => Promise<T>;
  readonly log?: Logger;
  readonly metricas?: MetricasDaCoexistencia;
  readonly agora?: () => Date;
}

/** Um `Coexistente` que só trata da sincronização: não resolve contactos nem conversas, e não emite nada. */
export function coexistenteDaSincronizacao(o: Pick<DependenciasDaSincronizacao, "log" | "metricas" | "agora">): Coexistente {
  const semUso = async (): Promise<never> => {
    throw new Error("a sincronizacao nao resolve contactos nem conversas, e nao emite");
  };
  return new Coexistente({
    emitirCanalActualizado: semUso,
    emitirAviso: semUso,
    contacto: semUso,
    conversa: semUso,
    transitar: semUso,
    ...(o.metricas === undefined ? {} : { metricas: o.metricas }),
    ...(o.log === undefined ? {} : { log: o.log }),
    ...(o.agora === undefined ? {} : { agora: o.agora }),
  });
}

/**
 * Trata um aviso. Levanta se a base falhar, e a fila repete.
 *
 * shortcut: um processo que morra entre o `COMMIT` e o fim do job soma a contagem outra vez; rever se a contagem
 * passar a servir para mais do que saber se chegou alguma coisa.
 */
export async function tratarSincronizacao(d: DependenciasDaSincronizacao, aviso: AvisoDeSincronizacao): Promise<DesfechoDaSincronizacao> {
  const { rows } = await d.resolvedor.query<Record<string, unknown>>(SQL_CANAIS_DO_WABA, [aviso.wabaId]);
  const canal = rows.find((l) => l["phone_number_id"] === aviso.phoneNumberId);
  if (canal === undefined) return "sem_canal";
  const [tenantId, channelId] = [String(canal["tenant_id"]), String(canal["channel_id"])];
  const coex = coexistenteDaSincronizacao(d);
  const s = aviso.sincronizacao;
  return d.naLoja(tenantId, async (bd) => {
    const actual = await coex.ler(bd, tenantId, channelId);
    if (actual === null) return "sem_efeito";
    if (s.ocorridoEm !== null && Date.parse(s.ocorridoEm) < actual.iniciadoEm.getTime() - FOLGA_MS) return "atrasado";
    const r =
      aviso.kind === "history"
        ? await coex.ingerirHistorico(bd, tenantId, channelId, s)
        : await coex.ingerirStateSync(bd, tenantId, channelId, s.contactos);
    return r.entrou ? "aplicado" : "sem_efeito";
  });
}
