/**
 * As zonas onde a loja entrega, e o preço de cada uma (KAM-396).
 *
 * ```text
 * listar(ctx, {todas, destino})   as activas; com `todas`, só ao dono, também as desligadas
 * gravar(ctx, pedido)             uma zona nova, ou outra versão da que existe; só o dono
 * ```
 *
 * A forma das `definicoes`: o COM é o único que escreve, só pelo dono, e quem altera
 * diz a versão que leu. A base volta a recusar o que tem forma errada, conta as dez
 * activas sob tranca e escreve o `audit_log` (revisão das zonas de entrega).
 *
 * Uma zona **não se apaga, desliga-se**: há encomendas que a apontam.
 */

import {
  type ClienteSql,
  type ComTenant,
  conflito,
  type Ctx,
  erro,
  eUuid,
  exigirCtx,
  ok,
  type Resultado,
} from "../port/index.ts";
import { casarDestino, chaveDoLugar, type ResultadoDoDestino } from "./destino.ts";

/** Uma zona, como a base a tem. Sem bairros, é o município inteiro. */
export interface ZonaDeEntrega {
  readonly id: string;
  readonly nome: string;
  readonly provincia: string;
  readonly municipio: string;
  readonly bairros: readonly string[];
  readonly precoMinor: bigint;
  readonly currency: string;
  readonly activa: boolean;
  readonly versao: number;
}

/** O que o dono grava. Sem `id`, é uma zona nova e a `versao` é 0. */
export interface GravacaoDeZona {
  readonly id: string | null;
  readonly versao: number;
  readonly nome: string;
  readonly provincia: string;
  readonly municipio: string;
  readonly bairros: readonly string[];
  readonly precoMinor: bigint;
  readonly activa: boolean;
}

export interface PedidoDeZonas {
  readonly todas: boolean;
  /** Onde o cliente quer receber, como ele escreveu. Não se guarda nem se regista. */
  readonly destino: string | null;
}

export interface ListaDeZonas {
  readonly zonas: readonly ZonaDeEntrega[];
  /** Só quando veio um destino. Casa com as activas, mesmo que a lista traga todas. */
  readonly destino?: ResultadoDoDestino;
}

export interface OperacoesDasZonas {
  listar(ctx: Ctx, pedido: PedidoDeZonas): Promise<Resultado<ListaDeZonas>>;
  gravar(ctx: Ctx, zona: GravacaoDeZona): Promise<Resultado<ZonaDeEntrega>>;
}

/** Os limites da base (`CHECK` da `delivery_zones`), para recusar antes de lá ir. */
export const LIMITES_DA_ZONA = { nome: 24, lugar: 40, bairros: 50, activas: 10 } as const;

const FORMA_DO_NOME = /^[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .'’()ºª&-]*$/;

/** Um nome que pode chegar ao cliente: comprimento, letras de nome, e nunca um telefone. */
function nomeAceite(nome: string, maximo: number): boolean {
  return (
    nome.length <= maximo &&
    FORMA_DO_NOME.test(nome) &&
    !/ {2}| $/.test(nome) &&
    nome.replace(/\D/g, "").length <= 5
  );
}

const COLUNAS = "id, nome, provincia, municipio, bairros, preco_minor, currency, activa, versao";

/** As activas da loja, pela ordem do nome. É o que o cliente pode escolher. */
export const SQL_ZONAS_ACTIVAS = `
  SELECT ${COLUNAS}
    FROM platform.delivery_zones
   WHERE tenant_id = $1 AND activa
   ORDER BY lower(nome), id
`;

/** Todas, com as desligadas no fim. É a página do dono. */
export const SQL_ZONAS_DA_LOJA = `
  SELECT ${COLUNAS}
    FROM platform.delivery_zones
   WHERE tenant_id = $1
   ORDER BY activa DESC, lower(nome), id
`;

/** Zero linhas: outra zona activa já tem este nome. */
export const SQL_CRIAR_ZONA = `
  INSERT INTO platform.delivery_zones
         (tenant_id, nome, provincia, municipio, bairros, preco_minor, activa, actor_type, actor_id)
  VALUES ($1, $2, $3, $4, $5::text[], $6::bigint, $7::boolean, 'owner', $8)
  ON CONFLICT (tenant_id, lower(nome)) WHERE activa DO NOTHING
  RETURNING ${COLUNAS}
`;

/** O CAS: zero linhas quando a versão já é outra. Quem a conta é a base. */
export const SQL_ALTERAR_ZONA = `
  UPDATE platform.delivery_zones
     SET nome = $4, provincia = $5, municipio = $6, bairros = $7::text[], preco_minor = $8::bigint,
         activa = $9::boolean, actor_type = 'owner', actor_id = $10
   WHERE tenant_id = $1 AND id = $2 AND versao = $3
  RETURNING ${COLUNAS}
`;

/** Uma linha da base na forma da zona. */
export function comoZona(linha: Readonly<Record<string, unknown>>): ZonaDeEntrega {
  return {
    id: String(linha["id"]),
    nome: String(linha["nome"]),
    provincia: String(linha["provincia"]),
    municipio: String(linha["municipio"]),
    bairros: (linha["bairros"] as readonly unknown[]).map(String),
    precoMinor: BigInt(String(linha["preco_minor"])),
    currency: String(linha["currency"]),
    activa: linha["activa"] === true,
    versao: Number(linha["versao"]),
  };
}

function mesma(a: ZonaDeEntrega, b: GravacaoDeZona): boolean {
  return (
    a.nome === b.nome &&
    a.provincia === b.provincia &&
    a.municipio === b.municipio &&
    a.bairros.join(",") === b.bairros.join(",") &&
    a.precoMinor === b.precoMinor &&
    a.activa === b.activa
  );
}

/** O pedido com os espaços arrumados, ou `null` se não serve. */
function arrumar(z: GravacaoDeZona): GravacaoDeZona | null {
  const limpo = (texto: string): string => texto.normalize("NFC").trim().replace(/\s+/g, " ");
  const vistos = new Set<string>();
  const bairros = z.bairros.map(limpo).filter((b) => {
    const chave = chaveDoLugar(b);
    return b !== "" && !vistos.has(chave) && vistos.add(chave) !== undefined;
  });
  const zona = { ...z, nome: limpo(z.nome), provincia: limpo(z.provincia), municipio: limpo(z.municipio), bairros };
  const aceite =
    nomeAceite(zona.nome, LIMITES_DA_ZONA.nome) &&
    nomeAceite(zona.provincia, LIMITES_DA_ZONA.lugar) &&
    nomeAceite(zona.municipio, LIMITES_DA_ZONA.lugar) &&
    bairros.length <= LIMITES_DA_ZONA.bairros &&
    bairros.every((b) => nomeAceite(b, LIMITES_DA_ZONA.nome)) &&
    zona.precoMinor >= 0n &&
    zona.precoMinor <= BigInt(Number.MAX_SAFE_INTEGER) &&
    (zona.id === null ? zona.versao === 0 : eUuid(zona.id) && zona.versao >= 1);
  return aceite ? zona : null;
}

/** A restrição da base que uma escrita violou, se foi uma. */
function restricaoDe(excepcao: unknown): string | null {
  const nome = (excepcao as { constraint?: unknown } | null)?.constraint;
  return typeof nome === "string" ? nome : null;
}

async function gravarUma(
  cliente: ClienteSql,
  tenantId: string,
  autor: string,
  zona: GravacaoDeZona,
): Promise<Resultado<ZonaDeEntrega>> {
  const todas = (await cliente.query(SQL_ZONAS_DA_LOJA, [tenantId])).rows.map(comoZona);
  const antes = zona.id === null ? undefined : todas.find((z) => z.id === zona.id?.toLowerCase());
  if (zona.id !== null && antes === undefined) return erro("NOT_FOUND");
  if (antes !== undefined && antes.versao !== zona.versao) {
    // A mesma gravação outra vez, com a resposta da primeira perdida, não é um conflito.
    return antes.versao === zona.versao + 1 && mesma(antes, zona) ? ok(antes) : conflito(antes);
  }
  if (antes !== undefined && mesma(antes, zona)) return ok(antes);
  // A criação outra vez, com a resposta da primeira perdida. Também a de uma desligada, que
  // nenhuma restrição da base apanhava, e uma zona a mais não se apaga.
  const repetida = antes === undefined ? todas.find((z) => mesma(z, zona)) : undefined;
  if (repetida !== undefined) return ok(repetida);
  if (zona.activa) {
    // Dois nomes que o cliente lê como o mesmo davam sempre «várias». A base só dobra maiúsculas.
    const homonima = todas.find(
      (z) => z.activa && z.id !== antes?.id && chaveDoLugar(z.nome) === chaveDoLugar(zona.nome),
    );
    if (homonima !== undefined) return conflito(homonima);
  }
  const campos = [zona.nome, zona.provincia, zona.municipio, [...zona.bairros], zona.precoMinor.toString(), zona.activa, autor];
  const { rows } =
    antes === undefined
      ? await cliente.query(SQL_CRIAR_ZONA, [tenantId, ...campos])
      : await cliente.query(SQL_ALTERAR_ZONA, [tenantId, antes.id, antes.versao, ...campos]);
  const [gravada] = rows;
  if (gravada !== undefined) return ok(comoZona(gravada));
  // Outra gravação chegou primeiro: responde-se com o que ela deixou.
  const agora = (await cliente.query(SQL_ZONAS_DA_LOJA, [tenantId])).rows.map(comoZona);
  const dela =
    antes === undefined
      ? agora.find((z) => z.activa && z.nome.toLowerCase() === zona.nome.toLowerCase())
      : agora.find((z) => z.id === antes.id);
  return dela === undefined ? erro("UPSTREAM_DOWN") : conflito(dela);
}

/** As operações, sobre a transacção de tenant de quem as monta. */
export function operacoesDasZonas(comTenant: ComTenant): OperacoesDasZonas {
  return {
    async listar(ctx, { todas, destino }) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (todas && actor.kind !== "dono") return erro("VALIDATION_ERROR");
      const { rows } = await comTenant(tenantId, (cliente) =>
        cliente.query(todas ? SQL_ZONAS_DA_LOJA : SQL_ZONAS_ACTIVAS, [tenantId]),
      );
      const zonas = rows.map(comoZona);
      return ok(
        destino === null ? { zonas } : { zonas, destino: casarDestino(destino, zonas.filter((z) => z.activa)) },
      );
    },

    async gravar(ctx, pedido) {
      const { tenantId, actor } = exigirCtx(ctx);
      const zona = arrumar(pedido);
      if (actor.kind !== "dono" || zona === null) return erro("VALIDATION_ERROR");
      const correr = () => comTenant(tenantId, (cliente) => gravarUma(cliente, tenantId, actor.id, zona));
      try {
        return await correr();
      } catch (excepcao) {
        const restricao = restricaoDe(excepcao);
        if (restricao === "delivery_zones_dez_activas") return erro("LIMIT_EXCEEDED");
        // Duas gravações deram o mesmo nome ao mesmo tempo: a segunda volta já o vê.
        if (restricao === "delivery_zones_nome_uq") return await correr();
        throw excepcao;
      }
    },
  };
}
