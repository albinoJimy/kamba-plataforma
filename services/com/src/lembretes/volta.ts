/**
 * Uma volta do *job* `lembretes` (KAM-438).
 *
 * ```text
 * kamba_batch   SQL_VENCIDOS   os vencidos, de todos os tenants
 * kamba_app     um a um, no tenant dele, cada um na sua transacção
 * ```
 *
 * ## Adiar é a regra, e saltar é a excepção
 *
 * O que trava um lembrete muda quase sempre sozinho: o cliente escreve e a janela
 * abre, o dono larga a conversa, a Meta aprova o *template*. Por isso um travado
 * fica `pendente`, com o motivo à vista, e a volta torna a olhar um quarto de hora
 * depois. Só se fecha quando o que se ia lembrar deixou de existir, ou quando a hora
 * passa — e aí o motivo que fica é o que o travou.
 *
 * O adiamento anda com a `proxima_at`, também quando o tratamento falhou: nem um
 * travado nem um estragado ficam à cabeça do lote. E a volta lê lotes até acabarem os
 * vencidos, para os travados de umas lojas não atrasarem os das outras.
 *
 * ## A segurança a dois
 *
 * A leitura não tranca. Quem decide é o `FOR UPDATE` da linha, que volta a exigir
 * `pendente` e vencida: de duas voltas ao mesmo tempo, a segunda não encontra nada.
 */

import {
  SQL_ADIADO,
  SQL_EMITIDO,
  SQL_SALTADO,
  SQL_TRANCAR_LEMBRETE,
  SQL_VENCIDOS,
} from "./consultas.ts";
import {
  FALHA_TECNICA,
  FORA_DE_TEMPO,
  type ClienteSql,
  type Desfecho,
  type LembreteVencido,
  type TipoDeLembrete,
  type Tratador,
} from "./contrato.ts";

/** Quantos se lêem de cada vez. **100, *proposta***, como no prazo do dono. */
export const LOTE_DOS_LEMBRETES = 100;

/** Quanto espera um travado. **Quinze minutos, *proposta*.** */
export const ADIAMENTO_MS = 15 * 60_000;

/** A partir daqui a volta não lê outro lote: abaixo do `prazo_s` do *job* (240 s). */
export const DURACAO_DA_VOLTA_MS = 180_000;

/** O que a leitura do lote devolve. */
export interface Vencido {
  readonly reminderId: string;
  readonly tenantId: string;
  readonly tipo: TipoDeLembrete;
  readonly referenciaId: string;
}

export type DesfechoDaVolta = Desfecho["tipo"] | "de_outra_volta" | "falhado";

/** O que aconteceu a um lembrete, para o registo. */
export interface Observacao {
  readonly desfecho: DesfechoDaVolta;
  readonly motivo?: string;
  /** Só num falhado. */
  readonly erro?: unknown;
  /** Quanto depois da hora marcada. Só num emitido: é o atraso do processo parado. */
  readonly atrasoMs?: number;
}

export interface PortaDaVolta {
  /** Lê como `kamba_batch`, sem filtro de tenant. */
  readonly semTenant: (
    sql: string,
    params: readonly unknown[],
  ) => Promise<readonly Readonly<Record<string, unknown>>[]>;
  /** Uma transacção do `kamba_app` no tenant do lembrete. */
  readonly noTenant: <T>(tenantId: string, trabalho: (cliente: ClienteSql) => Promise<T>) => Promise<T>;
  readonly tratadores: Partial<Record<TipoDeLembrete, Tratador>>;
  readonly agora: () => Date;
  readonly observar?: (v: Vencido, o: Observacao) => void;
}

export interface ResultadoDaVolta {
  readonly lidos: number;
  readonly emitidos: number;
  readonly falhados: number;
}

const data = (v: unknown): Date => (v instanceof Date ? v : new Date(String(v)));

async function tratar(porta: PortaDaVolta, cliente: ClienteSql, v: Vencido): Promise<Observacao> {
  const tratador = porta.tratadores[v.tipo] as Tratador;
  const agora = porta.agora();
  await tratador.trancar(cliente, v.tenantId, v.referenciaId);
  const { rows } = await cliente.query(SQL_TRANCAR_LEMBRETE, [v.tenantId, v.reminderId, agora.toISOString()]);
  const linha = rows[0];
  if (linha === undefined) return { desfecho: "de_outra_volta" };
  const lembrete: LembreteVencido = {
    ...v,
    contactId: String(linha["contact_id"]),
    enviarAt: data(linha["enviar_at"]),
    validadeAte: data(linha["validade_ate"]),
    motivo: linha["motivo"] === null ? null : String(linha["motivo"]),
  };

  const d: Desfecho =
    lembrete.validadeAte.getTime() <= agora.getTime()
      ? { tipo: "saltado", motivo: lembrete.motivo ?? FORA_DE_TEMPO }
      : await tratador.tratar(cliente, lembrete, agora);

  if (d.tipo === "emitido") {
    await cliente.query(SQL_EMITIDO, [v.tenantId, v.reminderId, d.chave]);
    return { desfecho: "emitido", atrasoMs: agora.getTime() - lembrete.enviarAt.getTime() };
  }
  if (d.tipo === "saltado") {
    await cliente.query(SQL_SALTADO, [v.tenantId, v.reminderId, d.motivo]);
  } else {
    // Nunca para lá da validade: a volta que lá chegar fecha-o.
    const proxima = new Date(Math.min(agora.getTime() + ADIAMENTO_MS, lembrete.validadeAte.getTime()));
    await cliente.query(SQL_ADIADO, [v.tenantId, v.reminderId, d.motivo, proxima.toISOString()]);
  }
  return { desfecho: d.tipo, motivo: d.motivo };
}

/** A transacção do lembrete desfez-se: adia-se noutra, ou voltava a ser o primeiro da fila. */
async function adiarFalhado(porta: PortaDaVolta, v: Vencido): Promise<void> {
  const proxima = new Date(porta.agora().getTime() + ADIAMENTO_MS);
  await porta.noTenant(v.tenantId, (cliente) =>
    cliente.query(SQL_ADIADO, [v.tenantId, v.reminderId, FALHA_TECNICA, proxima.toISOString()]),
  );
}

/** Um lembrete que falha não pára a volta: conta, e o processo sai com 1. */
export async function darVolta(porta: PortaDaVolta, lote: number = LOTE_DOS_LEMBRETES): Promise<ResultadoDaVolta> {
  const fim = porta.agora().getTime() + DURACAO_DA_VOLTA_MS;
  const r = { lidos: 0, emitidos: 0, falhados: 0 };
  let linhas: readonly Readonly<Record<string, unknown>>[];
  do {
    linhas = await porta.semTenant(SQL_VENCIDOS, [porta.agora().toISOString(), Object.keys(porta.tratadores), lote]);
    for (const l of linhas) {
      const v: Vencido = {
        reminderId: String(l["reminder_id"]),
        tenantId: String(l["tenant_id"]),
        tipo: String(l["tipo"]) as TipoDeLembrete,
        referenciaId: String(l["referencia_id"]),
      };
      let o: Observacao;
      try {
        o = await porta.noTenant(v.tenantId, (cliente) => tratar(porta, cliente, v));
      } catch (erro) {
        o = { desfecho: "falhado", erro };
        // Se nem isto grava, a base está em baixo: a volta seguinte repete-o.
        await adiarFalhado(porta, v).catch(() => {});
      }
      r.lidos += 1;
      if (o.desfecho === "emitido") r.emitidos += 1;
      if (o.desfecho === "falhado") r.falhados += 1;
      porta.observar?.(v, o);
    }
  } while (linhas.length === lote && porta.agora().getTime() < fim);
  return r;
}
