/**
 * A reconciliação das encomendas com as reservas e o stock (§10.3, critério 7 do KAM-044).
 *
 * ```text
 * 3 divergencia_de_linhas   as reservas não são as linhas        -> vence o `lines_snapshot`
 *                           o total não é a soma das linhas      -> só alerta
 * 4 reserva_sem_encomenda   reserva activa sem encomenda aberta  -> liberta-se, ou consome-se se já está paga
 *                           à espera de pagamento sem reserva    -> reserva-se outra vez
 *                           o contador é menos do que as reservas -> sobe até elas
 *                           o contador é mais do que as reservas  -> só alerta
 * 5 estado_divergente       o estado não é o do último registo   -> só alerta: vence `orders_mirror`
 * ```
 *
 * ## A 1 e a 2 não têm objecto
 *
 * Comparavam o espelho com um Registo de fora. Desde o KAM-417 a `orders_mirror` **é** a encomenda, e o que a saga
 * escreve (encomenda, reserva e recibo fechado) entra na mesma transacção: não há encomenda de um lado sem o outro. Um
 * recibo que ficou `em_curso` não tem encomenda nem stock, e é o toque seguinte do cliente que o retoma. A base
 * continua a aceitar os dois tipos, que ninguém escreve.
 *
 * ## Fotografa-se, decide-se, e corrige-se depois de tornar a ler
 *
 * `reconciliar` é pura. Quem corrige abre outra transacção, tranca, **torna a fotografar** e só mexe no que ainda lá
 * estiver: entre a fotografia e a correcção pode ter entrado um pagamento. Uma correcção que falha desfaz-se inteira e
 * a divergência fica aberta, para o alerta (`com_divergencias_abertas_age_seconds`).
 *
 * ## O contador só sobe
 *
 * Descê-lo põe unidades à venda, e a soma das reservas não chega para saber se existem: antes da `0094` um consumo não
 * descia nem o contador nem a quantidade, e o que está a mais no contador são unidades já vendidas e pagas.
 *
 * ## Nunca muda o estado de uma encomenda
 *
 * O estado é o da encomenda, e `paga` só vem do PAY (ADR-013). Por isso não há linha no `order_state_log`: a causa
 * `reconciliacao` e o que se fez ficam no `detalhe` da divergência.
 */

import { CAUSA_DA_RECONCILIACAO, type LinhaDaEncomenda, type OrderState } from "./contrato.ts";
import { totalDaLinha } from "./cart.ts";
import { SQL_DIVERGENCIAS_ABERTAS, SQL_FECHAR_DIVERGENCIA, SQL_TRANCAR_ENCOMENDA } from "./consultas.ts";
import type { Encomendas } from "./transition.ts";
import { FOLGA_MS, TTL_OMISSAO_MS } from "../reservations/contrato.ts";
import { fixarPrazo } from "../reservations/consumers.ts";
import { SQL_TRANCAR_A_TROCA } from "../gestao/consultas.ts";
import { commitReservation, lerReservas, releaseReservation, reserveStock } from "../reservations/reserve.ts";

/** **Qualificada pelo esquema**: ver o `TABELA_DO_REGISTO` do `transition.ts` (KAM-178). */
export const TABELA_DAS_DIVERGENCIAS = "platform.order_reconciliation_issues";

/** Os tipos que se escrevem, pela ordem do §10.3. */
export const TIPOS_DE_DIVERGENCIA = ["divergencia_de_linhas", "reserva_sem_encomenda", "estado_divergente"] as const;
export type TipoDeDivergencia = (typeof TIPOS_DE_DIVERGENCIA)[number];

/** O que se faz a cada uma. `null` é só alerta: não há lado certo que o COM possa repor sozinho. */
export type Correccao = "libertar" | "consumir" | "refazer" | "acertar_contador" | null;

/** Uma encomenda, com o que a base diz dela em três sítios. */
export interface EncomendaFotografada {
  readonly orderId: string;
  readonly estado: OrderState;
  readonly totalMinor: bigint;
  readonly entregaMinor: bigint;
  /** `null` se alguma não se lê: uma encomenda estragada não esconde as outras da loja. */
  readonly linhas: readonly Pick<LinhaDaEncomenda, "sku" | "qty" | "precoMinor" | "origemPreco">[] | null;
  /** Só as `ativa`. Uma linha pode sair de dois pontos de stock, em duas partes (KAM-391). */
  readonly activas: readonly { readonly lineNo: number; readonly sku: string; readonly qty: number }[];
  /** O `para` da última linha do `order_state_log`; `null` se nunca transitou. */
  readonly ultimoEstado: OrderState | null;
}

/** Um artigo cujo `stock_reservada` não é a soma das reservas activas dele. */
export interface ContadorDivergente {
  readonly sku: string;
  readonly contador: number;
  readonly reservas: number;
}

export interface Fotografia {
  readonly encomendas: readonly EncomendaFotografada[];
  readonly contadores: readonly ContadorDivergente[];
}

export interface Divergencia {
  readonly tipo: TipoDeDivergencia;
  /** `null` no contador, que é do artigo. */
  readonly orderId: string | null;
  /** O que divergia. **Sem PII**: SKU, quantidades, totais e estados. */
  readonly detalhe: Readonly<Record<string, unknown>> & { readonly sentido: string; readonly correccao: Correccao };
}

/** À espera de pagamento: têm de ter o stock guardado. São os dois do índice parcial da `0030`. */
const COM_RESERVA: readonly OrderState[] = ["aguarda_pagamento", "pendente_confirmacao"];
/** Podem tê-lo. Uma `criada` já o tem desde o KAM-279, menos a que espera pela loja. */
const PODE_TER_RESERVA: readonly OrderState[] = ["criada", ...COM_RESERVA];
const SEM_DINHEIRO: readonly OrderState[] = ["cancelada", "expirada"];

const assinatura = (linhas: Iterable<readonly [number, string, number]>): string =>
  [...linhas].sort((a, b) => a[0] - b[0] || (a[1] < b[1] ? -1 : 1)).map((l) => l.join(":")).join("|");

function linhasDasReservas(o: EncomendaFotografada): string {
  const somas = new Map<string, [number, string, number]>();
  for (const r of o.activas) {
    const chave = `${r.lineNo}:${r.sku}`;
    somas.set(chave, [r.lineNo, r.sku, (somas.get(chave)?.[2] ?? 0) + r.qty]);
  }
  return assinatura(somas.values());
}

/** As regras, sobre a fotografia. Função pura. Os contadores primeiro: um errado trava as outras correcções. */
export function reconciliar(foto: Fotografia): readonly Divergencia[] {
  const achadas: Divergencia[] = [];
  const anotar = (tipo: TipoDeDivergencia, orderId: string | null, sentido: string, correccao: Correccao, mais: object): void => {
    achadas.push({ tipo, orderId, detalhe: { sentido, correccao, causa: CAUSA_DA_RECONCILIACAO, ...mais } });
  };
  for (const c of foto.contadores) {
    anotar("reserva_sem_encomenda", null, "contador", c.contador < c.reservas ? "acertar_contador" : null, { sku: c.sku, contador: c.contador, reservas: c.reservas });
  }
  for (const o of foto.encomendas) {
    const { orderId, estado } = o;
    const soma = o.linhas?.reduce((total, l) => total + totalDaLinha(l), o.entregaMinor);
    // As linhas e o total não se mudam depois de criada: a saída é cancelar a encomenda, e a de uma cancelada já não interessa.
    if (soma === undefined) {
      if (!SEM_DINHEIRO.includes(estado)) anotar("divergencia_de_linhas", orderId, "linhas_ilegiveis", null, { estado });
    } else if (soma !== o.totalMinor && !SEM_DINHEIRO.includes(estado)) {
      anotar("divergencia_de_linhas", orderId, "total", null, { estado, total: `${o.totalMinor}`, soma: `${soma}` });
    }
    const reservadas = linhasDasReservas(o);
    if (o.activas.length > 0 && !PODE_TER_RESERVA.includes(estado)) {
      anotar("reserva_sem_encomenda", orderId, "reserva_sem_estado", SEM_DINHEIRO.includes(estado) ? "libertar" : "consumir", { estado, reservadas });
    } else if (o.activas.length === 0 && COM_RESERVA.includes(estado)) {
      anotar("reserva_sem_encomenda", orderId, "estado_sem_reserva", o.linhas === null ? null : "refazer", { estado });
    } else if (o.activas.length > 0 && o.linhas !== null) {
      const pedidas = assinatura(o.linhas.map((l, i) => [i, l.sku, l.qty] as const));
      if (reservadas !== pedidas) anotar("divergencia_de_linhas", orderId, "reservas", "refazer", { estado, pedidas, reservadas });
    }
    if ((o.ultimoEstado ?? "criada") !== estado) {
      anotar("estado_divergente", orderId, "registo", null, { estado, registo: o.ultimoEstado });
    }
  }
  return achadas;
}

// ------------------------------------------------------------------ as leituras

const FOTOGRAFIA = `
  SELECT o.id, o.estado, o.total_minor, o.entrega_minor, o.lines_snapshot, o.expira_at,
         (SELECT l.para FROM platform.order_state_log l
           WHERE l.tenant_id = o.tenant_id AND l.order_id = o.id ORDER BY l.version DESC LIMIT 1) AS ultimo_estado,
         (SELECT coalesce(jsonb_agg(jsonb_build_object('line_no', r.line_no, 'sku', r.sku, 'qty', r.qty)), '[]'::jsonb)
            FROM platform.stock_reservations r
           WHERE r.tenant_id = o.tenant_id AND r.order_id = o.id AND r.estado = 'ativa') AS activas
    FROM platform.orders_mirror o`;

/**
 * As encomendas que podem divergir: as que esperam por pagamento, as mexidas no último dia, qualquer uma com stock
 * guardado, e as que têm uma divergência aberta, senão fechava-se ao fim de um dia sem ninguém lhe tocar. Numa só
 * instrução: o que se lê é do mesmo instante, e uma transacção a meio não se vê.
 */
export const SQL_FOTOGRAFIA = `${FOTOGRAFIA}
   WHERE o.tenant_id = $1
     AND (o.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao')
          OR o.atualizado_at > now() - interval '1 day'
          OR o.id IN (SELECT a.order_id FROM platform.stock_reservations a WHERE a.tenant_id = o.tenant_id AND a.estado = 'ativa')
          OR o.id IN (SELECT d.order_id FROM platform.order_reconciliation_issues d WHERE d.tenant_id = o.tenant_id AND d.estado = 'aberta'))`;

export const SQL_FOTOGRAFIA_DE_UMA = `${FOTOGRAFIA}
   WHERE o.tenant_id = $1 AND o.id = $2`;

export const SQL_CONTADORES_DIVERGENTES = `
  SELECT c.sku, c.contador, c.reservas
    FROM (SELECT t.sku, t.stock_reservada AS contador,
                 (SELECT coalesce(sum(r.qty), 0) FROM platform.stock_reservations r
                   WHERE r.tenant_id = t.tenant_id AND r.sku = t.sku AND r.estado = 'ativa') AS reservas
            FROM platform.offer_terms t
           WHERE t.tenant_id = $1) c
   WHERE c.contador <> c.reservas
   ORDER BY c.sku COLLATE "C"`;

/** Tranca a oferta: quem reserva, consome ou liberta tranca-a também. */
export const SQL_TRANCAR_OFERTA = `
  SELECT sku FROM platform.offer_terms WHERE tenant_id = $1 AND sku = $2 FOR UPDATE`;

/**
 * **Noutra instrução, depois da tranca**: na mesma, a soma era a do instante em que se começou a esperar por ela.
 */
export const SQL_ACERTAR_CONTADOR = `
  UPDATE platform.offer_terms t
     SET stock_reservada = (SELECT coalesce(sum(r.qty), 0) FROM platform.stock_reservations r
                             WHERE r.tenant_id = t.tenant_id AND r.sku = t.sku AND r.estado = 'ativa'),
         atualizado_at = clock_timestamp()
   WHERE t.tenant_id = $1 AND t.sku = $2
     AND (SELECT coalesce(sum(r.qty), 0) FROM platform.stock_reservations r
           WHERE r.tenant_id = t.tenant_id AND r.sku = t.sku AND r.estado = 'ativa')
         BETWEEN t.stock_reservada + 1 AND coalesce(t.stock_quantidade, 9223372036854775807)
  RETURNING t.sku`;

type Linha = Readonly<Record<string, unknown>>;
const deJson = (valor: unknown): readonly Linha[] => (typeof valor === "string" ? JSON.parse(valor) : valor) as readonly Linha[];

/** A base só exige que as linhas sejam uma lista. */
function lerLinhas(valor: unknown): EncomendaFotografada["linhas"] {
  const linhas = deJson(valor);
  if (!linhas.every((x) => typeof x?.["sku"] === "string" && Number.isSafeInteger(x["qty"]) && /^\d+$/.test(String(x["preco_minor"])))) return null;
  return linhas.map((x) => ({
    sku: String(x["sku"]),
    qty: Number(x["qty"]),
    precoMinor: BigInt(String(x["preco_minor"])),
    origemPreco: x["origem_preco"] as LinhaDaEncomenda["origemPreco"],
  }));
}

function comoEncomenda(l: Linha): EncomendaFotografada {
  return {
    orderId: String(l["id"]),
    estado: String(l["estado"]) as OrderState,
    totalMinor: BigInt(String(l["total_minor"])),
    entregaMinor: BigInt(String(l["entrega_minor"] ?? 0)),
    linhas: lerLinhas(l["lines_snapshot"]),
    activas: deJson(l["activas"]).map((r) => ({ lineNo: Number(r["line_no"]), sku: String(r["sku"]), qty: Number(r["qty"]) })),
    ultimoEstado: l["ultimo_estado"] === null ? null : (String(l["ultimo_estado"]) as OrderState),
  };
}

export async function fotografar(e: Encomendas): Promise<Fotografia> {
  const encomendas = await e.repo.noTenant(SQL_FOTOGRAFIA, []);
  const contadores = await e.repo.noTenant(SQL_CONTADORES_DIVERGENTES, []);
  return {
    encomendas: encomendas.map(comoEncomenda),
    contadores: contadores.map((c) => ({ sku: String(c["sku"]), contador: Number(c["contador"]), reservas: Number(c["reservas"]) })),
  };
}

// ------------------------------------------------------------------ o registo

/** Uma divergência com linha na tabela. */
export interface Aberta extends Divergencia {
  readonly issueId: string;
}

const chave = (d: Divergencia): string => [d.tipo, d.orderId ?? "", d.detalhe.sentido, d.detalhe["sku"] ?? ""].join(" ");

/** As divergências abertas de um tenant, as mais antigas primeiro. */
export async function abertas(e: Encomendas): Promise<readonly Aberta[]> {
  const linhas = await e.repo.noTenant(SQL_DIVERGENCIAS_ABERTAS, []);
  return linhas.map((l) => ({
    issueId: String(l["id"]),
    tipo: String(l["tipo"]) as TipoDeDivergencia,
    orderId: l["order_id"] === null ? null : String(l["order_id"]),
    detalhe: (typeof l["detalhe"] === "string" ? JSON.parse(l["detalhe"]) : l["detalhe"]) as Divergencia["detalhe"],
  }));
}

/** Fecha uma divergência resolvida. `false` se já estava fechada. */
export async function fechar(e: Encomendas, issueId: string): Promise<boolean> {
  const linhas = await e.repo.noTenant(SQL_FECHAR_DIVERGENCIA, [issueId]);
  return linhas.length > 0;
}

/**
 * Deixa a tabela igual à fotografia: abre as novas, fecha as que já não se vêem, e não repete as que continuam (é a
 * idade da primeira que o alerta lê). Devolve as que ficam abertas, pela ordem das regras.
 */
export async function registarDivergencias(e: Encomendas, achadas: readonly Divergencia[]): Promise<readonly Aberta[]> {
  const antigas = new Map<string, Aberta>();
  for (const a of await abertas(e)) {
    // Duas linhas da mesma: fica a mais antiga.
    if (antigas.has(chave(a))) await fechar(e, a.issueId);
    else antigas.set(chave(a), a);
  }
  const ficam: Aberta[] = [];
  for (const d of achadas) {
    const antiga = antigas.get(chave(d));
    if (antiga !== undefined) {
      antigas.delete(chave(d));
      ficam.push({ ...d, issueId: antiga.issueId });
      continue;
    }
    // Pelo `inserirNoTenant`, que é quem escreve o `tenant_id` (KAM-042).
    const linhas = await e.repo.inserirNoTenant({
      tabela: TABELA_DAS_DIVERGENCIAS,
      valores: { order_id: d.orderId, tipo: d.tipo, detalhe: JSON.stringify(d.detalhe) },
      sufixo: "RETURNING id",
    });
    ficam.push({ ...d, issueId: String(linhas[0]?.["id"]) });
  }
  for (const desaparecida of antigas.values()) await fechar(e, desaparecida.issueId);
  return ficam;
}

// ---------------------------------------------------------------- as correcções

/** Não se conseguiu, por uma razão que se entende (não há stock, por exemplo). A transacção desfaz-se. */
export class CorreccaoRecusada extends Error {
  override readonly name = "CorreccaoRecusada";
}

function exigir<T>(r: { readonly tipo: "ok"; readonly valor: T } | { readonly tipo: "erro"; readonly erro: string }, passo: string): T {
  if (r.tipo === "erro") throw new CorreccaoRecusada(`${passo}: ${r.erro}`);
  return r.valor;
}

/** Larga o que houver e reserva as linhas da encomenda, com o prazo que ela já tinha. */
async function refazer(e: Encomendas, o: EncomendaFotografada, expiraAt: unknown): Promise<void> {
  if (o.linhas === null) throw new CorreccaoRecusada("as linhas nao se leem");
  const reservas = { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) };
  const agora = (e.agora?.() ?? new Date()).getTime();
  // As ofertas todas de uma vez, pela ordem das trancas (KAM-501): as que se largam e as que se tornam a reservar.
  await e.repo.noTenant(SQL_TRANCAR_A_TROCA, [o.orderId, o.linhas.map((l) => l.sku)]);
  const prazos = (await lerReservas(reservas, o.orderId)).filter((r) => r.estado === "ativa").map((r) => new Date(r.expiraAt).getTime());
  if (prazos.length > 0) exigir(await releaseReservation(reservas, o.orderId, "expirada"), "libertar");
  else {
    const validaAte = expiraAt === null || expiraAt === undefined ? 0 : new Date(expiraAt as string | Date).getTime();
    // Já ninguém a vai largar: prendia o artigo por uma cobrança que não se paga.
    if (validaAte <= agora) throw new CorreccaoRecusada("a cobranca ja passou do prazo");
    prazos.push(validaAte + FOLGA_MS);
  }
  // Um prazo já passado só tem de caber na coluna: quem a larga é a expiração da cobrança.
  const fim = Math.max(...prazos, agora + FOLGA_MS);
  exigir(
    await reserveStock(reservas, {
      orderId: o.orderId,
      linhas: o.linhas.map((l, lineNo) => ({ lineNo, sku: l.sku, qty: l.qty })),
      ttlMs: TTL_OMISSAO_MS,
      provisoria: true,
      prazoProvisorioMs: fim - agora,
    }),
    "reservar",
  );
  // Com cobrança emitida, o prazo já está confirmado: sem isto a loja não o podia prolongar.
  if (o.estado !== "criada") {
    exigir(await fixarPrazo(reservas, { orderId: o.orderId, validaAte: new Date(fim - FOLGA_MS).toISOString() }, TTL_OMISSAO_MS), "fixar o prazo");
  }
}

/**
 * Corrige uma divergência aberta, na transacção de quem chama, e fecha-a. Só mexe se ainda lá estiver **depois da
 * tranca**; se entretanto se resolveu, fecha-a sem fazer nada (`desapareceu`).
 */
export async function corrigir(e: Encomendas, d: Aberta): Promise<"corrigida" | "desapareceu" | "so_alerta"> {
  const { correccao } = d.detalhe;
  if (correccao === null) return "so_alerta";
  if (correccao === "acertar_contador") {
    const sku = String(d.detalhe["sku"]);
    await e.repo.noTenant(SQL_TRANCAR_OFERTA, [sku]);
    const acertado = await e.repo.noTenant(SQL_ACERTAR_CONTADOR, [sku]);
    if (acertado.length === 0) {
      const ainda = (await e.repo.noTenant(SQL_CONTADORES_DIVERGENTES, [])).some((c) => c["sku"] === sku);
      if (ainda) throw new CorreccaoRecusada("as reservas nao cabem no stock");
    }
    await fechar(e, d.issueId);
    return acertado.length === 0 ? "desapareceu" : "corrigida";
  }
  const orderId = String(d.orderId);
  // A encomenda primeiro, como o cancelamento e a expiração (KAM-399).
  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const [linha] = await e.repo.noTenant(SQL_FOTOGRAFIA_DE_UMA, [orderId]);
  const encomenda = linha === undefined ? null : comoEncomenda(linha);
  const agora = encomenda === null ? undefined : reconciliar({ encomendas: [encomenda], contadores: [] }).find((x) => chave(x) === chave(d));
  if (encomenda === null || agora === undefined) {
    await fechar(e, d.issueId);
    return "desapareceu";
  }
  const reservas = { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) };
  if (agora.detalhe.correccao === "libertar") {
    exigir(await releaseReservation(reservas, orderId, encomenda.estado === "expirada" ? "expirada" : "cancelada"), "libertar");
  } else if (agora.detalhe.correccao === "consumir") {
    exigir(await commitReservation(reservas, orderId), "consumir");
  } else {
    await refazer(e, encomenda, linha?.["expira_at"]);
  }
  await fechar(e, d.issueId);
  return "corrigida";
}

// --------------------------------------------------------------------- a volta

/** As lojas por onde se passa: as mesmas dos indicadores, menos a fechada. Sem tenant, como `kamba_batch`. */
export const SQL_LOJAS_A_RECONCILIAR = `
  SELECT id::text AS id FROM platform.tenants WHERE estado <> 'encerrado' AND deleted_at IS NULL ORDER BY id`;

export interface PortaDaReconciliacao {
  /** **Uma transacção por chamada**, com o tenant posto. */
  noTenant<T>(tenantId: string, trabalho: (e: Encomendas) => Promise<T>): Promise<T>;
  /** Uma divergência que se corrigiu, ou que ficou para uma pessoa. */
  observar(tenantId: string, d: Aberta, desfecho: "corrigida" | "desapareceu" | "por_corrigir"): void;
  /** Um erro que ninguém previu. A volta segue para a seguinte. */
  falhou(tenantId: string, erro: unknown): void;
}

export interface ResultadoDaReconciliacao {
  readonly corrigidas: number;
  readonly porCorrigir: number;
  /** Lojas que não se leram e correcções que rebentaram. */
  readonly falhadas: number;
}

/** Uma volta por todas as lojas. Uma transacção para registar o que diverge, e outra por cada correcção. */
export async function darVolta(lojas: readonly string[], p: PortaDaReconciliacao): Promise<ResultadoDaReconciliacao> {
  let corrigidas = 0;
  let porCorrigir = 0;
  let falhadas = 0;
  for (const loja of lojas) {
    let achadas: readonly Aberta[];
    try {
      achadas = await p.noTenant(loja, async (e) => registarDivergencias(e, reconciliar(await fotografar(e))));
    } catch (erro) {
      falhadas += 1;
      p.falhou(loja, erro);
      continue;
    }
    for (const d of achadas) {
      try {
        const feito = await p.noTenant(loja, (e) => corrigir(e, d));
        if (feito === "corrigida") corrigidas += 1;
        if (feito === "so_alerta") porCorrigir += 1;
        p.observar(loja, d, feito === "so_alerta" ? "por_corrigir" : feito);
      } catch (erro) {
        if (erro instanceof CorreccaoRecusada) {
          porCorrigir += 1;
          p.observar(loja, d, "por_corrigir");
          continue;
        }
        falhadas += 1;
        p.falhou(loja, erro);
      }
    }
  }
  return { corrigidas, porCorrigir, falhadas };
}
