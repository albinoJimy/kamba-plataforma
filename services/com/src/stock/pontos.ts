/**
 * Os pontos onde a loja tem stock, e quanto há de um artigo em cada um (KAM-391).
 *
 * ```text
 * listar(ctx, sku)       os pontos da loja e, com `sku`, o artigo repartido por eles
 * gravar(ctx, pedido)    um ponto novo, ou outra versão do que existe
 * repartir(ctx, pedido)  quanto há do artigo em cada ponto, tudo de uma vez
 * ```
 *
 * Só o dono. A forma é a dos pontos de levantamento (`../levantamento/pontos.ts`): quem altera diz
 * a versão que leu, e um ponto não se apaga, desliga-se.
 *
 * **O total de um artigo é a soma**, e quem a escreve é a `platform.stock_repartir` da `0148`. A
 * versão de uma repartição é a da oferta: uma venda entre a leitura do dono e a gravação dele dá
 * conflito, em vez de lhe repor uma unidade já vendida.
 *
 * **Com menos de dois pontos activos nenhum artigo fica repartido**: desligar o penúltimo junta
 * todos, porque com um só ponto a loja funciona como antes de os haver.
 */

import { chaveDoLugar } from "../entregas/destino.ts";
import { type ClienteSql, type ComTenant, conflito, type Ctx, erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import {
  auditarStock,
  emitirStockAjustado,
  emitirStockBaixo,
  SQL_AJUSTAR_STOCK,
  STOCK_BAIXO_LIMIAR,
} from "../produtos/index.ts";

export interface PontoDeStock {
  readonly id: string;
  readonly nome: string;
  /** O ponto de levantamento que se serve daqui. `null` é um armazém, de onde só se entrega. */
  readonly levantamentoPontoId: string | null;
  readonly activo: boolean;
  readonly versao: number;
  /** Quantos artigos têm aqui unidades. Com algum, o ponto não se desliga. */
  readonly artigos: number;
}

/** O que o dono grava. Sem `id`, é um ponto novo e a `versao` é 0. */
export type GravacaoDePontoDeStock = Omit<PontoDeStock, "id" | "artigos"> & { readonly id: string | null };

export interface StockNoPonto {
  readonly id: string;
  readonly quantidade: number;
  readonly reservada: number;
}

export interface ArtigoPorPontos {
  readonly sku: string;
  readonly versao: string;
  /** `null` enquanto o dono não a declarou. */
  readonly quantidade: number | null;
  readonly reservada: number;
  /** Vazio: um só total, sem pontos. */
  readonly pontos: readonly StockNoPonto[];
}

export interface PontosDaLoja {
  readonly pontos: readonly PontoDeStock[];
  /** Os pontos de levantamento activos, para o dono dizer qual se serve de cada ponto de stock. */
  readonly levantamento: readonly { readonly id: string; readonly nome: string }[];
  /** Quantos artigos com unidades ainda têm um só total. */
  readonly porRepartir: number;
  readonly artigo?: ArtigoPorPontos;
}

export interface Reparticao {
  readonly sku: string;
  readonly versao: string;
  /** Vazio volta a um só total, que fica como estava. */
  readonly pontos: readonly { readonly id: string; readonly quantidade: number }[];
}

/**
 * ```text
 * gravada              ficou assim (ou já estava)
 * abaixo_do_reservado  num ponto, menos do que o que as encomendas por pagar lá prendem
 * reservas_por_acertar o artigo diz mais, ou menos, reservado do que as encomendas dele
 * encomenda_por_caber  uma encomenda por pagar não cabe em nenhum ponto, ou naquele onde se levanta
 * ponto_desligado      um ponto que já não está activo, ou menos de dois activos na loja
 * mudou                vem num conflito: o artigo já não é o que o dono leu
 * ```
 */
export type DesfechoDaReparticao =
  | { readonly desfecho: "gravada" | "mudou"; readonly artigo: ArtigoPorPontos }
  | { readonly desfecho: "abaixo_do_reservado" | "encomenda_por_caber" | "reservas_por_acertar" | "ponto_desligado" };

export interface OperacoesDoStockPorPonto {
  listar(ctx: Ctx, sku: string | null): Promise<Resultado<PontosDaLoja>>;
  gravar(ctx: Ctx, pedido: GravacaoDePontoDeStock): Promise<Resultado<PontoDeStock>>;
  repartir(ctx: Ctx, pedido: Reparticao): Promise<Resultado<DesfechoDaReparticao>>;
}

/** Os da base (`0148`), para recusar antes de lá ir. *Proposta*. */
export const LIMITES_DO_PONTO_DE_STOCK = { nome: 24, activos: 10 } as const;
/** As esperas antes de repetir, quando outra escrita tem a mesma encomenda trancada. *Proposta*. */
const ESPERAS_MS = [100, 400] as const;

const LETRAS = "0-9A-Za-zÀ-ÖØ-öø-ÿ";
const FORMA_DO_NOME = new RegExp(`^[${LETRAS}][${LETRAS} .''’()ºª&-]{0,${LIMITES_DO_PONTO_DE_STOCK.nome - 1}}$`);
/** A da oferta (`FORMA_DA_VERSAO` do `../produtos/produtos.ts`). */
const FORMA_DA_VERSAO = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/;

export const SQL_PONTOS_DE_STOCK = `
  SELECT p.id, p.nome, p.levantamento_ponto_id, p.activo, p.versao,
         (SELECT count(*)::int FROM platform.stock_levels n
            JOIN platform.offer_terms o ON o.tenant_id = n.tenant_id AND o.sku = n.sku
           WHERE n.tenant_id = p.tenant_id AND n.ponto_id = p.id AND n.quantidade > 0
             AND o.deleted_at IS NULL AND o.estado <> 'arquivado') AS artigos
    FROM platform.stock_points p
   WHERE p.tenant_id = $1
   ORDER BY p.activo DESC, lower(p.nome), p.id
`;

export const SQL_LOJAS_PARA_LEVANTAR = `
  SELECT id, nome FROM platform.pickup_points WHERE tenant_id = $1 AND activo ORDER BY lower(nome), id
`;

export const SQL_POR_REPARTIR = `
  SELECT count(*)::int AS quantos
    FROM platform.offer_terms o
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL AND o.estado <> 'arquivado' AND o.stock_quantidade > 0
     AND NOT EXISTS (SELECT 1 FROM platform.stock_levels n WHERE n.tenant_id = o.tenant_id AND n.sku = o.sku)
`;

export const SQL_CRIAR_PONTO_DE_STOCK = `
  INSERT INTO platform.stock_points (tenant_id, nome, levantamento_ponto_id, activo, actor_type, actor_id)
  VALUES ($1, $2, $3::uuid, $4::boolean, 'owner', $5)
  RETURNING id
`;

/** O CAS: zero linhas quando a versão já é outra. Quem a conta é a base. */
export const SQL_ALTERAR_PONTO_DE_STOCK = `
  UPDATE platform.stock_points
     SET nome = $4, levantamento_ponto_id = $5::uuid, activo = $6::boolean, actor_type = 'owner', actor_id = $7
   WHERE tenant_id = $1 AND id = $2 AND versao = $3
  RETURNING id
`;

/** A versão é a do `SQL_OFERTA_DO_PAINEL`. Um produto com variantes (KAM-389) não tem stock: têm-no as combinações. */
export const SQL_OFERTA_POR_PONTOS = `
  SELECT sku, stock_modo, stock_quantidade, stock_reservada, stock_verificado_at,
         to_char(atualizado_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS versao
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL AND estado <> 'arquivado' AND eixos IS NULL
`;

export const SQL_TRANCAR_OFERTA_POR_PONTOS = `
  SELECT 1 FROM platform.offer_terms WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL FOR UPDATE
`;

export const SQL_STOCK_NOS_PONTOS = `
  SELECT ponto_id, quantidade, reservada
    FROM platform.stock_levels
   WHERE tenant_id = $1 AND sku = $2
   ORDER BY ponto_id
`;

export const SQL_REPARTIR = `
  SELECT sku FROM platform.stock_repartir($2::text, $3::uuid[], $4::bigint[]) WHERE tenant_id = $1
`;

/** Todos os artigos da loja voltam a um só total. */
export const SQL_JUNTAR_TODOS = `
  SELECT count(*)::int AS quantos
    FROM (SELECT sku FROM platform.stock_levels WHERE tenant_id = $1 GROUP BY sku ORDER BY sku COLLATE "C") s
   CROSS JOIN LATERAL platform.stock_repartir(s.sku, '{}'::uuid[], '{}'::bigint[])
`;

function comoPonto(linha: Readonly<Record<string, unknown>>): PontoDeStock {
  const loja = linha["levantamento_ponto_id"] ?? null;
  return {
    id: String(linha["id"]),
    nome: String(linha["nome"]),
    levantamentoPontoId: loja === null ? null : String(loja),
    activo: linha["activo"] === true,
    versao: Number(linha["versao"]),
    artigos: Number(linha["artigos"]),
  };
}

const pontosDe = async (cliente: ClienteSql, tenantId: string): Promise<readonly PontoDeStock[]> =>
  (await cliente.query(SQL_PONTOS_DE_STOCK, [tenantId])).rows.map(comoPonto);

type ArtigoLido = ArtigoPorPontos & { readonly modo: string; readonly verificadoAt: unknown };

async function lerArtigo(cliente: ClienteSql, tenantId: string, sku: string): Promise<ArtigoLido | null> {
  const [linha] = (await cliente.query(SQL_OFERTA_POR_PONTOS, [tenantId, sku])).rows;
  if (linha === undefined) return null;
  const { rows } = await cliente.query(SQL_STOCK_NOS_PONTOS, [tenantId, sku]);
  const quantidade = linha["stock_quantidade"] ?? null;
  return {
    sku: String(linha["sku"]),
    versao: String(linha["versao"]),
    quantidade: quantidade === null ? null : Number(quantidade),
    reservada: Number(linha["stock_reservada"] ?? 0),
    pontos: rows.map((n) => ({
      id: String(n["ponto_id"]),
      quantidade: Number(n["quantidade"]),
      reservada: Number(n["reservada"]),
    })),
    modo: String(linha["stock_modo"]),
    verificadoAt: linha["stock_verificado_at"] ?? null,
  };
}

const semOsInternos = ({ modo: _modo, verificadoAt: _verificadoAt, ...artigo }: ArtigoLido): ArtigoPorPontos => artigo;

function mesmo(a: PontoDeStock, b: GravacaoDePontoDeStock): boolean {
  return a.nome === b.nome && a.levantamentoPontoId === b.levantamentoPontoId && a.activo === b.activo;
}

/** O pedido com os espaços arrumados, ou `null` se não serve. */
function arrumar(p: GravacaoDePontoDeStock): GravacaoDePontoDeStock | null {
  const nome = p.nome.normalize("NFC").trim().replace(/\s+/g, " ");
  const aceite =
    FORMA_DO_NOME.test(nome) &&
    nome.replace(/\D/g, "").length <= 5 &&
    (p.levantamentoPontoId === null || eUuid(p.levantamentoPontoId)) &&
    (p.id === null ? p.versao === 0 : eUuid(p.id) && p.versao >= 1);
  const loja = p.levantamentoPontoId?.toLowerCase() ?? null;
  return aceite ? { ...p, id: p.id?.toLowerCase() ?? null, nome, levantamentoPontoId: loja } : null;
}

async function gravarUm(
  cliente: ClienteSql,
  tenantId: string,
  autor: string,
  ponto: GravacaoDePontoDeStock,
): Promise<Resultado<PontoDeStock>> {
  const todos = await pontosDe(cliente, tenantId);
  const antes = ponto.id === null ? undefined : todos.find((p) => p.id === ponto.id);
  if (ponto.id !== null && antes === undefined) return erro("NOT_FOUND");
  if (antes !== undefined && antes.versao !== ponto.versao) {
    // A mesma gravação outra vez, com a resposta da primeira perdida, não é um conflito.
    return antes.versao === ponto.versao + 1 && mesmo(antes, ponto) ? ok(antes) : conflito(antes);
  }
  if (antes !== undefined && mesmo(antes, ponto)) return ok(antes);
  // A criação outra vez: um ponto a mais não se apaga.
  const repetido = antes === undefined ? todos.find((p) => mesmo(p, ponto)) : undefined;
  if (repetido !== undefined) return ok(repetido);
  if (antes?.activo === true && !ponto.activo && antes.artigos > 0) return erro("VALIDATION_ERROR");
  if (ponto.activo) {
    const outro = todos.find(
      (p) =>
        p.activo &&
        p.id !== antes?.id &&
        (chaveDoLugar(p.nome) === chaveDoLugar(ponto.nome) ||
          (ponto.levantamentoPontoId !== null && p.levantamentoPontoId === ponto.levantamentoPontoId)),
    );
    if (outro !== undefined) return conflito(outro);
  }
  const campos = [ponto.nome, ponto.levantamentoPontoId, ponto.activo, autor];
  const [gravado] = (
    antes === undefined
      ? await cliente.query(SQL_CRIAR_PONTO_DE_STOCK, [tenantId, ...campos])
      : await cliente.query(SQL_ALTERAR_PONTO_DE_STOCK, [tenantId, antes.id, antes.versao, ...campos])
  ).rows;
  const agora = await pontosDe(cliente, tenantId);
  if (gravado === undefined) {
    // Outra gravação chegou primeiro: responde-se com o que ela deixou.
    const dela = agora.find((p) => p.id === antes?.id);
    return dela === undefined ? erro("UPSTREAM_DOWN") : conflito(dela);
  }
  if (antes?.activo === true && agora.filter((p) => p.activo).length < 2) await cliente.query(SQL_JUNTAR_TODOS, [tenantId]);
  const este = agora.find((p) => p.id === String(gravado["id"]));
  return este === undefined ? erro("UPSTREAM_DOWN") : ok(este);
}

/** O que o pedido escreve é o que já lá está? Um ponto fora do pedido fica a zero. */
function jaEstaAssim(antes: ArtigoPorPontos, pedido: Reparticao): boolean {
  if (pedido.pontos.length === 0) return antes.pontos.length === 0;
  const pedidas = new Map(pedido.pontos.map((p) => [p.id, p.quantidade]));
  return (
    pedido.pontos.every((p) => antes.pontos.some((n) => n.id === p.id)) &&
    antes.pontos.every((n) => n.quantidade === (pedidas.get(n.id) ?? 0))
  );
}

async function repartirUm(cliente: ClienteSql, ctx: Ctx, pedido: Reparticao): Promise<Resultado<DesfechoDaReparticao>> {
  const { tenantId, actor } = ctx;
  await cliente.query(SQL_TRANCAR_OFERTA_POR_PONTOS, [tenantId, pedido.sku]);
  const antes = await lerArtigo(cliente, tenantId, pedido.sku);
  if (antes === null) return erro("NOT_FOUND");
  if (jaEstaAssim(antes, pedido)) return ok({ desfecho: "gravada", artigo: semOsInternos(antes) });
  if (antes.versao !== pedido.versao) return conflito({ desfecho: "mudou", artigo: semOsInternos(antes) });
  const junta = pedido.pontos.length === 0;
  const pedidas = new Map(pedido.pontos.map((p) => [p.id, p.quantidade]));
  if (!junta && antes.pontos.some((n) => (pedidas.get(n.id) ?? 0) < n.reservada)) {
    return ok({ desfecho: "abaixo_do_reservado" });
  }
  const repartida = await cliente.query(SQL_REPARTIR, [
    tenantId, pedido.sku, pedido.pontos.map((p) => p.id), pedido.pontos.map((p) => p.quantidade),
  ]);
  if (repartida.rows.length === 0) throw new Error("um artigo trancado deixou de se poder repartir");
  // Dizer quanto há em cada ponto é conferir o artigo. Juntar não é: ninguém contou nada.
  if (!junta) await cliente.query(SQL_AJUSTAR_STOCK, [tenantId, pedido.sku, antes.modo]);
  const depois = await lerArtigo(cliente, tenantId, pedido.sku);
  if (depois === null) throw new Error("um artigo repartido deixou de se poder ler");
  const fotografia = (a: ArtigoLido) => ({
    stock_modo: a.modo,
    qty: a.quantidade,
    pontos: a.pontos.map((n) => `${n.id}=${n.quantidade}`).join(","),
  });
  await auditarStock(cliente, tenantId, actor, pedido.sku, fotografia(antes), fotografia(depois), "ajuste_de_stock");
  if (depois.quantidade !== null && depois.quantidade !== antes.quantidade) {
    await emitirStockAjustado(cliente, tenantId, pedido.sku, depois.quantidade, "ajuste_do_dono");
    const disponivel = depois.quantidade - depois.reservada;
    if (disponivel < STOCK_BAIXO_LIMIAR) await emitirStockBaixo(cliente, tenantId, pedido.sku, disponivel);
  }
  return ok({ desfecho: "gravada", artigo: semOsInternos(depois) });
}

function reparticaoValida({ sku, versao, pontos }: Reparticao): boolean {
  return (
    sku.trim().length > 0 &&
    FORMA_DA_VERSAO.test(versao) &&
    pontos.length <= LIMITES_DO_PONTO_DE_STOCK.activos &&
    pontos.every((p) => eUuid(p.id) && Number.isSafeInteger(p.quantidade) && p.quantidade >= 0) &&
    new Set(pontos.map((p) => p.id)).size === pontos.length
  );
}

/** A restrição da base que uma escrita violou, se foi uma. */
function restricaoDe(excepcao: unknown): string | null {
  const nome = (excepcao as { constraint?: unknown } | null)?.constraint;
  return typeof nome === "string" ? nome : null;
}

const DESFECHO_DA_RESTRICAO: Readonly<Record<string, Exclude<DesfechoDaReparticao["desfecho"], "gravada" | "mudou">>> = {
  stock_levels_nao_sobrevende_ck: "abaixo_do_reservado",
  stock_levels_reservas_por_caber: "encomenda_por_caber",
  stock_levels_reservas_divergem: "reservas_por_acertar",
  stock_levels_ponto_activo: "ponto_desligado",
};

/** `lock_not_available` e `deadlock_detected`: outra escrita tem o artigo, e daqui a pouco já não. */
const OCUPADO = new Set(["55P03", "40P01"]);

/**
 * Quanto se tenta, no total. Uma recusa imediata (`NOWAIT`) repete-se; quem já esgotou os 3 s de espera por uma tranca
 * (`LIMITES_DE_UM_PEDIDO`) não recomeça, porque o painel desiste aos 5 s (KAM-539). *Proposta*.
 */
const TEMPO_PARA_REPETIR_MS = 2_000;

/** Corre, e repete enquanto outra escrita tiver o que esta precisa. No fim, `UPSTREAM_DOWN`. */
async function semEsbarrar<T>(
  trabalho: () => Promise<Resultado<T>>,
  esperar: (ms: number) => Promise<void>,
): Promise<Resultado<T>> {
  const inicio = performance.now();
  for (const espera of [...ESPERAS_MS, null]) {
    try {
      return await trabalho();
    } catch (excepcao) {
      if (!OCUPADO.has(String((excepcao as { code?: unknown } | null)?.code))) throw excepcao;
      if (performance.now() - inicio > TEMPO_PARA_REPETIR_MS) break;
      if (espera !== null) await esperar(espera);
    }
  }
  return erro("UPSTREAM_DOWN");
}

/** As operações, sobre a transacção de tenant de quem as monta. */
export function operacoesDoStockPorPonto(
  comTenant: ComTenant,
  esperar: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): OperacoesDoStockPorPonto {
  return {
    async listar(ctx, sku) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (actor.kind !== "dono") return erro("VALIDATION_ERROR");
      return comTenant(tenantId, async (cliente) => {
        const artigo = sku === null ? undefined : await lerArtigo(cliente, tenantId, sku);
        if (artigo === null) return erro("NOT_FOUND");
        const pontos = await pontosDe(cliente, tenantId);
        const lojas = (await cliente.query(SQL_LOJAS_PARA_LEVANTAR, [tenantId])).rows;
        const [contados] = (await cliente.query(SQL_POR_REPARTIR, [tenantId])).rows;
        return ok({
          pontos,
          levantamento: lojas.map((l) => ({ id: String(l["id"]), nome: String(l["nome"]) })),
          porRepartir: Number(contados?.["quantos"] ?? 0),
          ...(artigo === undefined ? {} : { artigo: semOsInternos(artigo) }),
        });
      });
    },

    async gravar(ctx, pedido) {
      const { tenantId, actor } = exigirCtx(ctx);
      const ponto = arrumar(pedido);
      if (actor.kind !== "dono" || ponto === null) return erro("VALIDATION_ERROR");
      const correr = () =>
        semEsbarrar(() => comTenant(tenantId, (cliente) => gravarUm(cliente, tenantId, actor.id, ponto)), esperar);
      try {
        return await correr();
      } catch (excepcao) {
        switch (restricaoDe(excepcao)) {
          case "stock_points_dez_activos":
            return erro("LIMIT_EXCEEDED");
          // O ponto ganhou stock entretanto, ou a loja de levantamento não é desta.
          case "stock_points_com_stock":
          case "stock_points_levantamento_do_mesmo_tenant_fk":
            return erro("VALIDATION_ERROR");
          // Duas gravações ao mesmo tempo: a segunda volta já vê a primeira.
          case "stock_points_nome_uq":
          case "stock_points_levantamento_uq":
            return await correr();
          default:
            throw excepcao;
        }
      }
    },

    async repartir(ctx, bruto) {
      const validado = exigirCtx(ctx);
      const pedido = { ...bruto, pontos: bruto.pontos.map((p) => ({ ...p, id: p.id.toLowerCase() })) };
      if (validado.actor.kind !== "dono" || !reparticaoValida(pedido)) return erro("VALIDATION_ERROR");
      try {
        return await semEsbarrar(
          () => comTenant(validado.tenantId, (cliente) => repartirUm(cliente, validado, pedido)),
          esperar,
        );
      } catch (excepcao) {
        const desfecho = DESFECHO_DA_RESTRICAO[restricaoDe(excepcao) ?? ""];
        if (desfecho === undefined) throw excepcao;
        return ok({ desfecho });
      }
    },
  };
}
