/**
 * Os pontos onde o cliente levanta a encomenda (KAM-397).
 *
 * ```text
 * listar(ctx, {todos})   os activos; com `todos`, só ao dono, também os desligados
 * gravar(ctx, pedido)    um ponto novo, ou outra versão do que existe; só o dono
 * ```
 *
 * A forma é a das zonas de entrega (`../entregas/zonas.ts`): só o dono escreve, quem
 * altera diz a versão que leu, e um ponto não se apaga, desliga-se. A base volta a
 * recusar o que tem forma errada, conta os dez activos e escreve o `audit_log`.
 *
 * **O endereço e o contacto são os que a loja publica.** Chegam ao cliente tal e qual.
 */

import { chaveDoLugar } from "../entregas/destino.ts";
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
import { horarioValido } from "./horario.ts";

/** Um ponto, como a base o tem. O horário são sete textos, de segunda a domingo. */
export interface PontoDeLevantamento {
  readonly id: string;
  readonly nome: string;
  readonly endereco: string;
  readonly contactoPublico: string | null;
  readonly horario: readonly string[];
  readonly preparacaoMin: number;
  readonly activo: boolean;
  readonly versao: number;
}

/** O que o dono grava. Sem `id`, é um ponto novo e a `versao` é 0. */
export type GravacaoDePonto = Omit<PontoDeLevantamento, "id"> & { readonly id: string | null };

export interface OperacoesDosPontos {
  listar(ctx: Ctx, pedido: { readonly todos: boolean }): Promise<Resultado<{ readonly pontos: readonly PontoDeLevantamento[] }>>;
  gravar(ctx: Ctx, ponto: GravacaoDePonto): Promise<Resultado<PontoDeLevantamento>>;
}

/** Os limites da base (`CHECK` da `pickup_points`), para recusar antes de lá ir. */
export const LIMITES_DO_PONTO = { nome: 24, endereco: 120, activos: 10, preparacaoMin: 2_880 } as const;

const LETRAS = "0-9A-Za-zÀ-ÖØ-öø-ÿ";
const FORMA_DO_NOME = new RegExp(`^[${LETRAS}][${LETRAS} .'’()ºª&-]{0,23}$`);
const FORMA_DO_ENDERECO = new RegExp(`^[${LETRAS}][${LETRAS} .,/'’()ºª&-]{4,119}$`);
const FORMA_DO_CONTACTO = /^\+244[29][0-9]{8}$/;
/** O que o endereço nunca leva: um preço, ou um ponto colado que o telemóvel lê como ligação. */
const NUNCA_NO_ENDERECO =
  /\/\/|[0-9A-Za-zÀ-ÖØ-öø-ÿ]\.[a-z]|(?<![A-Za-zÀ-ÖØ-öø-ÿ])(?:kzs?|akz|aoa|usd|eur|kwanzas?)(?![A-Za-zÀ-ÖØ-öø-ÿ])/i;

const digitos = (texto: string): number => texto.replace(/\D/g, "").length;

const COLUNAS = "id, nome, endereco, contacto_publico, horario, preparacao_min, activo, versao";

/** Os activos da loja, pela ordem do nome. É o que o cliente pode escolher. */
export const SQL_PONTOS_ACTIVOS = `
  SELECT ${COLUNAS}
    FROM platform.pickup_points
   WHERE tenant_id = $1 AND activo
   ORDER BY lower(nome), id
`;

/** Todos, com os desligados no fim. É a página do dono. */
export const SQL_PONTOS_DA_LOJA = `
  SELECT ${COLUNAS}
    FROM platform.pickup_points
   WHERE tenant_id = $1
   ORDER BY activo DESC, lower(nome), id
`;

/** O de uma encomenda já criada, **mesmo desligado**: é lá que ela está. */
export const SQL_PONTO_DA_ENCOMENDA = `
  SELECT ${COLUNAS}
    FROM platform.pickup_points
   WHERE tenant_id = $1 AND id = $2
`;

/** Zero linhas: outro ponto activo já tem este nome. */
export const SQL_CRIAR_PONTO = `
  INSERT INTO platform.pickup_points
         (tenant_id, nome, endereco, contacto_publico, horario, preparacao_min, activo, actor_type, actor_id)
  VALUES ($1, $2, $3, $4, $5::text[], $6::integer, $7::boolean, 'owner', $8)
  ON CONFLICT (tenant_id, lower(nome)) WHERE activo DO NOTHING
  RETURNING ${COLUNAS}
`;

/** O CAS: zero linhas quando a versão já é outra. Quem a conta é a base. */
export const SQL_ALTERAR_PONTO = `
  UPDATE platform.pickup_points
     SET nome = $4, endereco = $5, contacto_publico = $6, horario = $7::text[], preparacao_min = $8::integer,
         activo = $9::boolean, actor_type = 'owner', actor_id = $10
   WHERE tenant_id = $1 AND id = $2 AND versao = $3
  RETURNING ${COLUNAS}
`;

/** Uma linha da base na forma do ponto. */
export function comoPonto(linha: Readonly<Record<string, unknown>>): PontoDeLevantamento {
  const contacto = linha["contacto_publico"] ?? null;
  return {
    id: String(linha["id"]),
    nome: String(linha["nome"]),
    endereco: String(linha["endereco"]),
    contactoPublico: contacto === null ? null : String(contacto),
    horario: (linha["horario"] as readonly unknown[]).map(String),
    preparacaoMin: Number(linha["preparacao_min"]),
    activo: linha["activo"] === true,
    versao: Number(linha["versao"]),
  };
}

function mesmo(a: PontoDeLevantamento, b: GravacaoDePonto): boolean {
  return (
    a.nome === b.nome &&
    a.endereco === b.endereco &&
    a.contactoPublico === b.contactoPublico &&
    a.horario.join(";") === b.horario.join(";") &&
    a.preparacaoMin === b.preparacaoMin &&
    a.activo === b.activo
  );
}

/** O pedido com os espaços arrumados, ou `null` se não serve. */
function arrumar(p: GravacaoDePonto): GravacaoDePonto | null {
  const limpo = (texto: string): string => texto.normalize("NFC").trim().replace(/\s+/g, " ");
  const contacto = p.contactoPublico === null ? "" : p.contactoPublico.replace(/[\s.-]/g, "");
  const ponto: GravacaoDePonto = {
    ...p,
    nome: limpo(p.nome),
    endereco: limpo(p.endereco),
    // O dono escreve «923 456 789»; guarda-se com o indicativo.
    contactoPublico: contacto === "" ? null : /^[29][0-9]{8}$/.test(contacto) ? `+244${contacto}` : contacto,
  };
  const aceite =
    FORMA_DO_NOME.test(ponto.nome) &&
    digitos(ponto.nome) <= 5 &&
    FORMA_DO_ENDERECO.test(ponto.endereco) &&
    digitos(ponto.endereco) <= 8 &&
    !NUNCA_NO_ENDERECO.test(ponto.endereco) &&
    (ponto.contactoPublico === null || FORMA_DO_CONTACTO.test(ponto.contactoPublico)) &&
    horarioValido(ponto.horario) &&
    Number.isInteger(ponto.preparacaoMin) &&
    ponto.preparacaoMin >= 0 &&
    ponto.preparacaoMin <= LIMITES_DO_PONTO.preparacaoMin &&
    (ponto.id === null ? ponto.versao === 0 : eUuid(ponto.id) && ponto.versao >= 1);
  return aceite ? ponto : null;
}

/** A restrição da base que uma escrita violou, se foi uma. */
function restricaoDe(excepcao: unknown): string | null {
  const nome = (excepcao as { constraint?: unknown } | null)?.constraint;
  return typeof nome === "string" ? nome : null;
}

async function gravarUm(
  cliente: ClienteSql,
  tenantId: string,
  autor: string,
  ponto: GravacaoDePonto,
): Promise<Resultado<PontoDeLevantamento>> {
  const todos = (await cliente.query(SQL_PONTOS_DA_LOJA, [tenantId])).rows.map(comoPonto);
  const antes = ponto.id === null ? undefined : todos.find((p) => p.id === ponto.id?.toLowerCase());
  if (ponto.id !== null && antes === undefined) return erro("NOT_FOUND");
  if (antes !== undefined && antes.versao !== ponto.versao) {
    // A mesma gravação outra vez, com a resposta da primeira perdida, não é um conflito.
    return antes.versao === ponto.versao + 1 && mesmo(antes, ponto) ? ok(antes) : conflito(antes);
  }
  if (antes !== undefined && mesmo(antes, ponto)) return ok(antes);
  // A criação outra vez: um ponto a mais não se apaga.
  const repetido = antes === undefined ? todos.find((p) => mesmo(p, ponto)) : undefined;
  if (repetido !== undefined) return ok(repetido);
  if (ponto.activo) {
    // Dois nomes que o cliente lê como o mesmo não se distinguem na lista. A base só dobra maiúsculas.
    const homonimo = todos.find(
      (p) => p.activo && p.id !== antes?.id && chaveDoLugar(p.nome) === chaveDoLugar(ponto.nome),
    );
    if (homonimo !== undefined) return conflito(homonimo);
  }
  const campos = [
    ponto.nome, ponto.endereco, ponto.contactoPublico, [...ponto.horario], ponto.preparacaoMin, ponto.activo, autor,
  ];
  const { rows } =
    antes === undefined
      ? await cliente.query(SQL_CRIAR_PONTO, [tenantId, ...campos])
      : await cliente.query(SQL_ALTERAR_PONTO, [tenantId, antes.id, antes.versao, ...campos]);
  const [gravado] = rows;
  if (gravado !== undefined) return ok(comoPonto(gravado));
  // Outra gravação chegou primeiro: responde-se com o que ela deixou.
  const agora = (await cliente.query(SQL_PONTOS_DA_LOJA, [tenantId])).rows.map(comoPonto);
  const dela =
    antes === undefined
      ? agora.find((p) => p.activo && p.nome.toLowerCase() === ponto.nome.toLowerCase())
      : agora.find((p) => p.id === antes.id);
  return dela === undefined ? erro("UPSTREAM_DOWN") : conflito(dela);
}

/** As operações, sobre a transacção de tenant de quem as monta. */
export function operacoesDosPontos(comTenant: ComTenant): OperacoesDosPontos {
  return {
    async listar(ctx, { todos }) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (todos && actor.kind !== "dono") return erro("VALIDATION_ERROR");
      const { rows } = await comTenant(tenantId, (cliente) =>
        cliente.query(todos ? SQL_PONTOS_DA_LOJA : SQL_PONTOS_ACTIVOS, [tenantId]),
      );
      return ok({ pontos: rows.map(comoPonto) });
    },

    async gravar(ctx, pedido) {
      const { tenantId, actor } = exigirCtx(ctx);
      const ponto = arrumar(pedido);
      if (actor.kind !== "dono" || ponto === null) return erro("VALIDATION_ERROR");
      const correr = () => comTenant(tenantId, (cliente) => gravarUm(cliente, tenantId, actor.id, ponto));
      try {
        return await correr();
      } catch (excepcao) {
        const restricao = restricaoDe(excepcao);
        if (restricao === "pickup_points_dez_activos") return erro("LIMIT_EXCEEDED");
        // Duas gravações deram o mesmo nome ao mesmo tempo: a segunda volta já o vê.
        if (restricao === "pickup_points_nome_uq") return await correr();
        throw excepcao;
      }
    },
  };
}
