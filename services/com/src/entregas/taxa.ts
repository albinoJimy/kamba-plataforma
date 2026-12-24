/**
 * A taxa de entrega de uma encomenda (KAM-396): validar a zona e somar o preço dela.
 *
 * ```text
 * taxaDoRascunho(l, rascunho, zonas)   a taxa de agora, ou a recusa com as zonas activas
 * comEntrega(proposta, taxa)           o subtotal, a entrega e o total, somados aqui
 * ```
 *
 * A taxa **nunca vem de quem chama**: lê-se da `delivery_zones`, como o preço se lê da
 * `offer_terms`. Quem chama diz a zona e, ao confirmar, a taxa que o cliente viu.
 *
 * ## Uma recusa diz o que o cliente pode escolher
 *
 * O código continua a ser um dos do §3.27. O `motivo` diz o que falta fazer, e as
 * `zonas` são as que a loja serve agora: quem fala com o cliente não volta a perguntar.
 *
 * ## O prazo é de uma instrução, e não da operação
 *
 * A leitura corre dentro da transacção que confirma, e uma tranca na tabela das zonas
 * segurava a encomenda até ao tecto da classe `money`. O `statement_timeout` põe-se sob
 * um *savepoint*, e voltar a ele repõe o que valia: o resto da saga não o herda.
 */

import type { Erro } from "../port/index.ts";
import { comoZona, SQL_ZONAS_ACTIVAS, type ZonaDeEntrega } from "./zonas.ts";

/** Porque é que a entrega não se confirmou. Lista **fechada** (dicionário §3.94). */
export const MOTIVOS_DA_ENTREGA = [
  "zona_em_falta",
  "zona_indisponivel",
  "loja_sem_zonas",
  "taxa_mudada",
  "prazo",
] as const;
export type MotivoDaEntrega = (typeof MOTIVOS_DA_ENTREGA)[number];

/** O que acompanha a recusa. Sem zonas no `prazo`, que é não as ter conseguido ler. */
export interface RecusaDaEntrega {
  readonly motivo: MotivoDaEntrega;
  readonly zonas: readonly ZonaDeEntrega[];
}

export interface ErroDaEntrega {
  readonly tipo: "erro";
  readonly erro: Extract<Erro, "VALIDATION_ERROR" | "PRICE_CHANGED" | "UPSTREAM_TIMEOUT">;
  readonly entrega: RecusaDaEntrega;
}

/** A zona aceite e o preço dela no instante da leitura. */
export interface TaxaDaEntrega {
  readonly zonaId: string;
  readonly zonaNome: string;
  readonly precoMinor: bigint;
}

/** O que a leitura precisa da transacção: consultas de tenant e as cadeias de controlo. */
export interface LeituraDaTaxa {
  readonly repo: {
    noTenant(sql: string, valores?: readonly unknown[]): Promise<readonly Record<string, unknown>[]>;
  };
  readonly emitir: { query(sql: string): Promise<unknown> };
}

/** Quanto se espera pela leitura das zonas, ou dos pontos. ***Proposta***, a calibrar em `staging`. */
export const PRAZO_DAS_ZONAS_MS = 1_000;

export const SQL_ABRIR_ZONA = `SAVEPOINT com_zona`;
export const SQL_PRAZO_DA_ZONA = `SELECT set_config('statement_timeout', '${PRAZO_DAS_ZONAS_MS}', true)`;
export const SQL_REPOR_ZONA = `ROLLBACK TO SAVEPOINT com_zona`;
export const SQL_FECHAR_ZONA = `RELEASE SAVEPOINT com_zona`;

/** `query_canceled`: o `statement_timeout` cortou a leitura. */
const SQLSTATE_CANCELADA = "57014";

function recusar(
  erro: ErroDaEntrega["erro"],
  motivo: MotivoDaEntrega,
  zonas: readonly ZonaDeEntrega[] = [],
): ErroDaEntrega {
  return { tipo: "erro", erro, entrega: { motivo, zonas } };
}

/** As linhas de uma leitura, ou `null` se passou o prazo. O KAM-397 lê os pontos por aqui. */
export async function lerComPrazo(
  l: LeituraDaTaxa,
  sql: string,
  valores?: readonly unknown[],
): Promise<readonly Record<string, unknown>[] | null> {
  await l.emitir.query(SQL_ABRIR_ZONA);
  try {
    await l.emitir.query(SQL_PRAZO_DA_ZONA);
    return await l.repo.noTenant(sql, valores);
  } catch (excepcao) {
    if ((excepcao as { code?: unknown } | null)?.code !== SQLSTATE_CANCELADA) throw excepcao;
    return null;
  } finally {
    // Também depois de uma leitura boa: é o que devolve o `statement_timeout` de antes.
    // Com a ligação perdida estas duas falham com o mesmo erro que já ia a subir.
    await l.emitir.query(SQL_REPOR_ZONA);
    await l.emitir.query(SQL_FECHAR_ZONA);
  }
}

/** O que se lê do rascunho. */
interface EntregaDoRascunho {
  readonly entregaModo: "levantamento" | "entrega";
  readonly entregaZonaId?: string | undefined;
}

export type ResultadoDaTaxa =
  | { readonly tipo: "ok"; readonly taxa: TaxaDaEntrega | null; readonly zonas: readonly ZonaDeEntrega[] }
  | { readonly tipo: "erro"; readonly erro: "VALIDATION_ERROR" }
  | ErroDaEntrega;

/**
 * A taxa que esta entrega paga agora. `null` no levantamento.
 *
 * Sem as zonas ligadas (`COM_ZONAS_DE_ENTREGA`) vale o de antes: a entrega não tem taxa
 * no COM, e um rascunho que traga uma zona é recusado em vez de a perder em silêncio.
 */
export async function taxaDoRascunho(
  l: LeituraDaTaxa,
  rascunho: EntregaDoRascunho,
  ligadas: boolean,
): Promise<ResultadoDaTaxa> {
  const { entregaModo, entregaZonaId } = rascunho;
  if (!ligadas || entregaModo === "levantamento") {
    return entregaZonaId === undefined ? { tipo: "ok", taxa: null, zonas: [] } : { tipo: "erro", erro: "VALIDATION_ERROR" };
  }
  const linhas = await lerComPrazo(l, SQL_ZONAS_ACTIVAS);
  if (linhas === null) return recusar("UPSTREAM_TIMEOUT", "prazo");
  const zonas = linhas.map(comoZona);
  if (zonas.length === 0) return recusar("VALIDATION_ERROR", "loja_sem_zonas");
  if (entregaZonaId === undefined) return recusar("VALIDATION_ERROR", "zona_em_falta", zonas);
  // A de outra loja não aparece na leitura: a resposta é a mesma da desligada, e não diz que existe.
  const zona = zonas.find((z) => z.id === entregaZonaId.toLowerCase());
  if (zona === undefined) return recusar("VALIDATION_ERROR", "zona_indisponivel", zonas);
  return { tipo: "ok", taxa: { zonaId: zona.id, zonaNome: zona.nome, precoMinor: zona.precoMinor }, zonas };
}

/**
 * A mesma leitura, a exigir a taxa que o cliente aceitou.
 *
 * **Compara-se a taxa e não só o total**: uma subida da entrega compensada por uma descida
 * do produto dava o mesmo número com outra conta por trás.
 */
export async function taxaAceite(
  l: LeituraDaTaxa,
  rascunho: EntregaDoRascunho,
  ligadas: boolean,
  aceiteMinor: bigint | undefined,
): Promise<ResultadoDaTaxa> {
  const agora = await taxaDoRascunho(l, rascunho, ligadas);
  if (agora.tipo === "erro") return agora;
  if ((agora.taxa === null) !== (aceiteMinor === undefined)) return { tipo: "erro", erro: "VALIDATION_ERROR" };
  if (agora.taxa === null || agora.taxa.precoMinor === aceiteMinor) return agora;
  return recusar("PRICE_CHANGED", "taxa_mudada", agora.zonas);
}

interface ComTotal {
  readonly subtotalMinor: bigint;
  readonly totalMinor: bigint;
  readonly entrega: TaxaDaEntrega | null;
  readonly linhas: readonly unknown[];
}

/** A proposta com a entrega somada. Sem linhas não há o que entregar, nem taxa. */
export function comEntrega<P extends ComTotal>(proposta: P, taxa: TaxaDaEntrega | null): P {
  if (taxa === null || proposta.linhas.length === 0) return proposta;
  return { ...proposta, entrega: taxa, totalMinor: proposta.subtotalMinor + taxa.precoMinor };
}
