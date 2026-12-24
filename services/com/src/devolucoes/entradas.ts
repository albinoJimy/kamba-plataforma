/**
 * As entradas do extracto do banco, e a que encomenda pertence cada uma (KAM-404).
 *
 * **Uma entrada nunca paga uma encomenda** (ADR-013): associar diz de quem é o dinheiro
 * de uma encomenda que já está paga, cancelada ou expirada. Quem confirma um pagamento é o dono,
 * pelo caminho da confirmação manual.
 *
 * ```text
 * por_associar ── pagamento   o dinheiro que pagou a encomenda; um por encomenda. Se passa do
 *              │              total, a diferença vai a devolução
 *              ├─ excedente   todo ele a mais: abre um caso de devolução, ou junta-se ao que já há
 *              └─ fora        não é de uma encomenda da loja
 * ```
 *
 * Desfaz-se sempre para `por_associar`, e cada passo fica no `audit_log`.
 */

import {
  EMISSOES,
  emitir,
  ESTADOS_JA_PAGOS,
  payloadDeReembolsoPedido,
  type MotivoDeReembolso,
} from "../orders/index.ts";
import type { ClienteSql, OrderState } from "../orders/contrato.ts";
import type { Ctx } from "../port/index.ts";
import { decidirCaso, MOTIVOS_DE_EXCEDENTE } from "./casos.ts";
import type { EntradaLida } from "./extracto.ts";

export const DESTINOS_DA_ENTRADA = ["pagamento", "excedente", "fora", "por_associar"] as const;
export type DestinoDaEntrada = (typeof DESTINOS_DA_ENTRADA)[number];

/** Quantas entradas por associar se mostram, e quantas das já tratadas. */
export const ENTRADAS_POR_PAGINA = { porAssociar: 200, tratadas: 100 } as const;

export interface EntradaDoBanco {
  readonly id: string;
  /** `AAAA-MM-DD`. */
  readonly data: string;
  readonly valorMinor: bigint;
  readonly currency: string;
  readonly referencia: string;
  readonly origem: "extracto" | "escrita";
  readonly estado: DestinoDaEntrada;
  readonly numeroPublico: string | null;
  /** A devolução desta entrada. `por_abrir`: o PAY ainda não leu o pedido. `null`: não pediu nenhuma. */
  readonly caso: "por_abrir" | "por_resolver" | "resolvido" | null;
  readonly versao: number;
}

export interface ListaDeEntradas {
  readonly entradas: readonly EntradaDoBanco[];
  /** Todas as por associar, mesmo as que a lista não traz. */
  readonly porAssociar: number;
}

export interface PedidoDeAssociacao {
  readonly entradaId: string;
  readonly versao: number;
  readonly destino: DestinoDaEntrada;
  /** O número da encomenda, no `pagamento` e no `excedente`. */
  readonly numeroPublico: string | null;
  /**
   * A resposta do dono ao `caso_ja_decidido`: esta entrada é o dinheiro que a loja já devolveu
   * (`true`), ou outro (`false`). `null` enquanto ninguém lho perguntou.
   */
  readonly mesmoDinheiro: boolean | null;
}

export type RecusaDaAssociacao =
  | "entrada_desconhecida"
  | "entrada_mudou"
  | "encomenda_desconhecida"
  | "encomenda_por_pagar"
  | "valor_diferente"
  | "encomenda_ja_tem_entrada"
  | "caso_por_abrir"
  | "caso_ja_decidido"
  | "caso_ja_resolvido";

export type RespostaDaAssociacao =
  /** `juntou`: ficou numa devolução que já havia, em vez de abrir outra. */
  | { readonly feito: true; readonly entrada: EntradaDoBanco; readonly juntou: boolean }
  | { readonly feito: false; readonly motivo: RecusaDaAssociacao };

const ENTRADAS = `
  SELECT b.id, b.data_movimento::text AS data_movimento, b.valor_minor, b.currency, b.referencia, b.origem,
         b.estado, b.versao, b.order_id, b.pedido_evento_id, b.abriu_caso, m.numero_publico,
         CASE WHEN b.pedido_evento_id IS NULL THEN NULL
              WHEN r.id IS NULL THEN 'por_abrir'
              WHEN d.id IS NULL THEN 'por_resolver'
              ELSE 'resolvido' END AS caso
    FROM platform.bank_entries b
    LEFT JOIN platform.orders_mirror m ON m.tenant_id = b.tenant_id AND m.id = b.order_id
    LEFT JOIN platform.refund_cases r
           ON r.tenant_id = b.tenant_id AND r.pedido_evento_id = b.pedido_evento_id
    LEFT JOIN platform.refund_decisions d
           ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id AND d.desfecho <> 'falhou'
   WHERE b.tenant_id = $1
`;

export const SQL_ENTRADAS_POR_ASSOCIAR = `${ENTRADAS} AND b.estado = 'por_associar'
   ORDER BY b.data_movimento DESC, b.id LIMIT $2
`;

/** As que têm a devolução por resolver primeiro: são as que o dono ainda pode ter de desfazer. */
export const SQL_ENTRADAS_TRATADAS = `${ENTRADAS} AND b.estado <> 'por_associar'
   ORDER BY (b.pedido_evento_id IS NOT NULL AND d.id IS NULL) DESC, b.atualizado_at DESC, b.id LIMIT $2
`;

export const SQL_ENTRADA = `${ENTRADAS} AND b.id = $2`;

export const SQL_CONTAR_POR_ASSOCIAR = `
  SELECT count(*)::int AS total FROM platform.bank_entries
   WHERE tenant_id = $1 AND estado = 'por_associar'
`;

/** Tranca a entrada: a segunda associação espera, e lê o que a primeira deixou. */
export const SQL_TRANCAR_ENTRADA = `
  SELECT id FROM platform.bank_entries WHERE tenant_id = $1 AND id = $2 FOR UPDATE
`;

/** As linhas do ficheiro de uma vez. As que já lá estavam não entram. */
export const SQL_GRAVAR_ENTRADAS = `
  INSERT INTO platform.bank_entries
         (tenant_id, data_movimento, valor_minor, referencia, ordem, origem, actor_type, actor_id)
  SELECT $1::uuid, l.data, l.valor, l.referencia, l.ordem, $6::text, 'owner', $7::text
    FROM unnest($2::date[], $3::bigint[], $4::text[], $5::int[]) AS l(data, valor, referencia, ordem)
  ON CONFLICT (tenant_id, data_movimento, valor_minor, referencia, ordem) DO NOTHING
  RETURNING id
`;

/** A posição a seguir às entradas iguais que já lá estão. */
export const SQL_ORDEM_SEGUINTE = `
  SELECT coalesce(max(ordem), 0) + 1 AS ordem FROM platform.bank_entries
   WHERE tenant_id = $1 AND data_movimento = $2::date AND valor_minor = $3::bigint AND referencia = $4
`;

/**
 * Associa sozinho só o que não deixa dúvida: a referência traz o número de uma encomenda
 * já paga, o valor é o total dela, e ela ainda não tem entrada. A segunda igual fica por
 * associar, porque pode ser o pagamento repetido.
 */
export const SQL_ASSOCIAR_PELO_NUMERO = `
  UPDATE platform.bank_entries b
     SET estado = 'pagamento', order_id = c.order_id, actor_type = 'owner', actor_id = $4
    FROM (
      SELECT DISTINCT ON (m.id) m.id AS order_id, e.id AS entrada_id
        FROM platform.bank_entries e
        JOIN platform.orders_mirror m
          ON m.tenant_id = e.tenant_id AND m.total_minor = e.valor_minor AND m.currency = e.currency
         AND m.numero_publico = ANY (regexp_split_to_array(e.referencia, '[^0-9A-Z]+'))
       WHERE e.tenant_id = $1 AND e.id = ANY ($2::uuid[]) AND e.estado = 'por_associar'
         AND m.deleted_at IS NULL AND m.estado = ANY ($3::text[])
         AND NOT EXISTS (SELECT 1 FROM platform.bank_entries p
                          WHERE p.tenant_id = e.tenant_id AND p.order_id = m.id AND p.estado = 'pagamento')
       ORDER BY m.id, e.data_movimento, e.ordem, e.id) c
   WHERE b.tenant_id = $1 AND b.id = c.entrada_id
  RETURNING b.id
`;

export const SQL_ENCOMENDA_PELO_NUMERO = `
  SELECT id, estado, total_minor, currency FROM platform.orders_mirror
   WHERE tenant_id = $1 AND numero_publico = $2 AND deleted_at IS NULL
`;

/** Uma linha: a encomenda já tem a entrada que a pagou. */
export const SQL_ENTRADA_QUE_PAGOU = `
  SELECT id FROM platform.bank_entries
   WHERE tenant_id = $1 AND order_id = $2 AND estado = 'pagamento'
`;

/**
 * Um caso que já conta este dinheiro: o mesmo excedente, confirmado antes de o extracto
 * chegar. Sem isto a loja devolvia duas vezes. Os por resolver primeiro; um já decidido não
 * se junta sem perguntar, porque pode ser outra transferência do mesmo valor.
 */
export const SQL_CASO_SEM_ENTRADA = `
  SELECT r.pedido_evento_id, d.desfecho IS NOT NULL AS decidido
    FROM platform.refund_cases r
    LEFT JOIN platform.refund_decisions d
           ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id AND d.desfecho <> 'falhou'
   WHERE r.tenant_id = $1 AND r.order_id = $2 AND r.valor_minor = $3::bigint AND r.motivo = ANY ($4::text[])
     AND r.pedido_evento_id IS NOT NULL AND r.estado <> 'recusado' AND d.desfecho IS DISTINCT FROM 'engano'
     AND NOT EXISTS (SELECT 1 FROM platform.bank_entries b
                      WHERE b.tenant_id = r.tenant_id AND b.pedido_evento_id = r.pedido_evento_id)
   ORDER BY (d.desfecho IS NOT NULL), r.criado_at, r.id LIMIT 1
`;

/**
 * Uma linha: um pedido de devolução do mesmo valor que ainda não é caso, porque o PAY não o
 * leu. Abrir outro agora contava o mesmo dinheiro duas vezes. O que uma entrada pediu é o
 * dinheiro dela, e não este.
 */
export const SQL_PEDIDO_POR_ABRIR = `
  SELECT o.event_id FROM platform.events_outbox o
   WHERE o.tenant_id = $1 AND o.tipo = $2 AND o.agregado_tipo = 'order' AND o.agregado_id = $3
     AND o.envelope -> 'payload' ->> 'valor_minor' = $4
     AND NOT EXISTS (SELECT 1 FROM platform.refund_cases r
                      WHERE r.tenant_id = o.tenant_id AND r.pedido_evento_id = o.event_id)
     AND NOT EXISTS (SELECT 1 FROM platform.bank_entries b
                      WHERE b.tenant_id = o.tenant_id AND b.pedido_evento_id = o.event_id)
   LIMIT 1
`;

export const SQL_CASO_DO_PEDIDO = `
  SELECT r.id, r.order_id, d.desfecho
    FROM platform.refund_cases r
    LEFT JOIN platform.refund_decisions d
           ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id AND d.desfecho <> 'falhou'
   WHERE r.tenant_id = $1 AND r.pedido_evento_id = $2
`;

/** O CAS: zero linhas quando a versão já é outra. */
export const SQL_ASSOCIAR = `
  UPDATE platform.bank_entries
     SET estado = $4, order_id = $5, pedido_evento_id = $6, abriu_caso = $7, actor_type = 'owner', actor_id = $8
   WHERE tenant_id = $1 AND id = $2 AND versao = $3
  RETURNING id
`;

function comoEntrada(linha: Readonly<Record<string, unknown>>): EntradaDoBanco {
  return {
    id: String(linha["id"]),
    data: String(linha["data_movimento"]),
    valorMinor: BigInt(String(linha["valor_minor"])),
    currency: String(linha["currency"]),
    referencia: String(linha["referencia"]),
    origem: String(linha["origem"]) as EntradaDoBanco["origem"],
    estado: String(linha["estado"]) as DestinoDaEntrada,
    numeroPublico: linha["numero_publico"] == null ? null : String(linha["numero_publico"]),
    caso: (linha["caso"] ?? null) as EntradaDoBanco["caso"],
    versao: Number(linha["versao"]),
  };
}

export async function listarEntradas(cliente: ClienteSql, tenantId: string): Promise<ListaDeEntradas> {
  const porAssociar = await cliente.query(SQL_ENTRADAS_POR_ASSOCIAR, [tenantId, ENTRADAS_POR_PAGINA.porAssociar]);
  const tratadas = await cliente.query(SQL_ENTRADAS_TRATADAS, [tenantId, ENTRADAS_POR_PAGINA.tratadas]);
  const total = await cliente.query(SQL_CONTAR_POR_ASSOCIAR, [tenantId]);
  return {
    entradas: [...porAssociar.rows, ...tratadas.rows].map(comoEntrada),
    porAssociar: Number(total.rows[0]?.["total"] ?? 0),
  };
}

/** A posição de uma transferência igual a outra que já cá está, e que o dono diz ser outra. */
export async function ordemSeguinte(cliente: ClienteSql, tenantId: string, e: EntradaLida): Promise<number> {
  const { rows } = await cliente.query(SQL_ORDEM_SEGUINTE, [tenantId, e.data, e.valorMinor.toString(), e.referencia]);
  return Number(rows[0]?.["ordem"] ?? 1);
}

/** Grava as entradas novas e associa as que não deixam dúvida. */
export async function gravarEntradas(
  cliente: ClienteSql,
  ctx: Ctx,
  entradas: readonly EntradaLida[],
  origem: EntradaDoBanco["origem"],
): Promise<{ readonly novas: number; readonly associadas: number }> {
  const { rows } = await cliente.query(SQL_GRAVAR_ENTRADAS, [
    ctx.tenantId,
    entradas.map((e) => e.data),
    entradas.map((e) => e.valorMinor.toString()),
    entradas.map((e) => e.referencia),
    entradas.map((e) => e.ordem),
    origem,
    ctx.actor.id,
  ]);
  if (rows.length === 0) return { novas: 0, associadas: 0 };
  const associadas = await cliente.query(SQL_ASSOCIAR_PELO_NUMERO, [
    ctx.tenantId,
    rows.map((l) => String(l["id"])),
    [...ESTADOS_JA_PAGOS],
    ctx.actor.id,
  ]);
  return { novas: rows.length, associadas: associadas.rows.length };
}

function feita(linha: Readonly<Record<string, unknown>>): RespostaDaAssociacao {
  const juntou = linha["pedido_evento_id"] != null && linha["abriu_caso"] !== true;
  return { feito: true, entrada: comoEntrada(linha), juntou };
}

const recusar = (motivo: RecusaDaAssociacao): RespostaDaAssociacao => ({ feito: false, motivo });

/** O que a entrada passa a ter, ou porque não pode. */
type Passo =
  | { readonly orderId: string | null; readonly pedido: string | null; readonly abriu: boolean }
  | RecusaDaAssociacao;

/** Na transacção de quem chama, que tem de a desfazer se isto lançar. */
export async function associarEntrada(
  cliente: ClienteSql,
  ctx: Ctx,
  pedido: PedidoDeAssociacao,
): Promise<RespostaDaAssociacao> {
  const { tenantId } = ctx;
  const { entradaId, destino, versao } = pedido;
  await cliente.query(SQL_TRANCAR_ENTRADA, [tenantId, entradaId]);
  const ler = async () => (await cliente.query(SQL_ENTRADA, [tenantId, entradaId])).rows[0];
  const linha = await ler();
  if (linha === undefined) return recusar("entrada_desconhecida");
  const antes = comoEntrada(linha);
  const numero = pedido.numeroPublico?.toUpperCase() ?? null;
  if (antes.versao !== versao) {
    // O mesmo pedido outra vez, com a resposta da primeira perdida.
    const mesma = antes.versao === versao + 1 && antes.estado === destino && antes.numeroPublico === numero;
    return mesma ? feita(linha) : recusar("entrada_mudou");
  }
  if ((antes.estado === "por_associar") === (destino === "por_associar")) return recusar("entrada_mudou");

  const passo =
    destino === "por_associar"
      ? await desfazer(cliente, ctx, linha)
      : destino === "fora"
        ? { orderId: null, pedido: null, abriu: false }
        : await atribuir(cliente, ctx, antes, destino, numero ?? "", pedido.mesmoDinheiro);
  if (typeof passo === "string") return recusar(passo);

  const { rows } = await cliente.query(SQL_ASSOCIAR, [
    tenantId, entradaId, versao, destino, passo.orderId, passo.pedido, passo.abriu, ctx.actor.id,
  ]);
  const depois = await ler();
  // Com a linha trancada, a versão não muda a meio: lança, e o pedido de devolução desfaz-se.
  if (rows.length === 0 || depois === undefined) throw new Error("a entrada trancada mudou de versao");
  return feita(depois);
}

async function atribuir(
  cliente: ClienteSql,
  ctx: Ctx,
  entrada: EntradaDoBanco,
  destino: "pagamento" | "excedente",
  numero: string,
  mesmoDinheiro: boolean | null,
): Promise<Passo> {
  const [encomenda] = (await cliente.query(SQL_ENCOMENDA_PELO_NUMERO, [ctx.tenantId, numero])).rows;
  if (encomenda === undefined) return "encomenda_desconhecida";
  if (encomenda["currency"] !== entrada.currency) return "valor_diferente";
  const orderId = String(encomenda["id"]);
  const estado = String(encomenda["estado"]) as OrderState;
  const paga = ESTADOS_JA_PAGOS.includes(estado);

  if (destino === "pagamento") {
    if (!paga) return "encomenda_por_pagar";
    const aMais = entrada.valorMinor - BigInt(String(encomenda["total_minor"]));
    if (aMais < 0n) return "valor_diferente";
    const jaTem = (await cliente.query(SQL_ENTRADA_QUE_PAGOU, [ctx.tenantId, orderId])).rows.length > 0;
    if (jaTem) return "encomenda_ja_tem_entrada";
    // Só a diferença é para devolver: o resto pagou a encomenda.
    return aMais === 0n
      ? { orderId, pedido: null, abriu: false }
      : await pedirDevolucao(cliente, ctx, orderId, "pagamento_duplicado", aMais, entrada.currency, mesmoDinheiro);
  }

  // Só há dinheiro a mais numa encomenda que já não o espera.
  if (!paga && estado !== "cancelada" && estado !== "expirada") return "encomenda_por_pagar";
  const motivo = paga ? "pagamento_duplicado" : "pagamento_apos_cancelamento";
  return await pedirDevolucao(cliente, ctx, orderId, motivo, entrada.valorMinor, entrada.currency, mesmoDinheiro);
}

/** Junta-se à devolução que já conta este dinheiro, ou pede uma. */
async function pedirDevolucao(
  cliente: ClienteSql,
  ctx: Ctx,
  orderId: string,
  motivo: MotivoDeReembolso,
  valorMinor: bigint,
  currency: string,
  mesmoDinheiro: boolean | null,
): Promise<Passo> {
  const valor = valorMinor.toString();
  const [existente] = (
    await cliente.query(SQL_CASO_SEM_ENTRADA, [ctx.tenantId, orderId, valor, [...MOTIVOS_DE_EXCEDENTE]])
  ).rows;
  if (existente !== undefined && (existente["decidido"] !== true || mesmoDinheiro === true)) {
    return { orderId, pedido: String(existente["pedido_evento_id"]), abriu: false };
  }
  if (existente !== undefined && mesmoDinheiro === null) return "caso_ja_decidido";
  const porAbrir = await cliente.query(SQL_PEDIDO_POR_ABRIR, [ctx.tenantId, EMISSOES.reembolso.tipo, orderId, valor]);
  if (porAbrir.rows.length > 0) return "caso_por_abrir";
  const evento = await emitir(cliente, ctx.tenantId, {
    ...EMISSOES.reembolso,
    orderId,
    payload: payloadDeReembolsoPedido(orderId, motivo, valorMinor, currency),
  });
  return { orderId, pedido: evento, abriu: true };
}

/** Voltar atrás. Um caso que esta entrada abriu anula-se com ela, se ninguém o resolveu. */
async function desfazer(cliente: ClienteSql, ctx: Ctx, linha: Readonly<Record<string, unknown>>): Promise<Passo> {
  const limpa = { orderId: null, pedido: null, abriu: false };
  if (linha["abriu_caso"] !== true) return limpa;
  const [caso] = (await cliente.query(SQL_CASO_DO_PEDIDO, [ctx.tenantId, linha["pedido_evento_id"]])).rows;
  // O PAY ainda não leu o pedido. Desfazer agora deixava-o abrir um caso sem dono.
  if (caso === undefined) return "caso_por_abrir";
  // Um caso que o dono já deu por engano não prende a entrada: não houve dinheiro devolvido.
  if (caso["desfecho"] === "engano") return limpa;
  const anulado = await decidirCaso(cliente, ctx, { id: String(caso["id"]), orderId: String(caso["order_id"]) }, "engano", null);
  return anulado ? limpa : "caso_ja_resolvido";
}
