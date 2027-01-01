/**
 * As variantes de um produto: os eixos («Cor», «Tamanho») e as combinações que se vendem (KAM-389).
 *
 * ```text
 * ler(ctx, sku)      os eixos e as combinações; ao dono, com os números de cada uma
 * gravar(ctx, ...)   só o dono, tudo de uma vez, com a versão que leu
 * ```
 *
 * **Uma combinação é uma oferta com `sku` próprio** (a `0153`): vende-se, reserva-se e cobra-se como
 * qualquer outra. O produto não se vende. O `sku` dela é o do produto com os valores na forma simples
 * (`polo-azul-m`), e por isso a mesma combinação é sempre a mesma linha: tirada fica `arquivado`, reposta
 * volta com o histórico dela.
 *
 * **Os textos passam pelo `screen` uma vez**, o nome e os eixos juntos, e só entram se se pudessem
 * publicar. As regras correm depois sobre o nome de cada combinação, com o veredicto dessa leitura: cada
 * uma fica com a decisão que a base lhe pede para a pôr à venda. Na dúvida não se grava nada, e o dono
 * muda os textos: um caso de revisão por cada combinação era cem casos e cem avisos.
 *
 * **As trancas** (KAM-501): primeiro o produto, depois as combinações pelos bytes do `sku`. O do produto é
 * o começo do delas, e por isso a ordem é a mesma das reservas.
 */

import { createHash } from "node:crypto";

import {
  EscritorSql,
  FINALIDADE_DO_CATALOGO,
  politicaCorrente,
  REGRA_CLASSIFICADOR_INDISPONIVEL,
  screen,
  SQL_CATEGORIA_DO_TENANT,
} from "@kamba/core-ts/screening";

import { type ClienteSql, type ComTenant, conflito, type Ctx, erro, exigirCtx, ok, type Resultado } from "../port/index.ts";
import type { PedidoDeScreen, ResultadoDoScreenDoCom } from "../screening/index.ts";
import { auditarPreco, auditarStock } from "./auditoria.ts";
import { SQL_ARTIGO_REPARTIDO, SQL_AUDITAR, SQL_DECLARAR_STOCK, SQL_PUBLICAR } from "./consultas.ts";
import { ACTOR_AUDITADO, ENTIDADE_AUDITADA, type EstadoDaOferta, MOEDA, type PrecoTipo } from "./contrato.ts";
import { emitirPrecoAlterado, emitirProdutoAlterado, emitirStockAjustado } from "./eventos.ts";

/** Um nome e a forma simples dele, que vai nos `sku` e nos ids das listas do cliente. */
export interface Nomeado {
  readonly nome: string;
  readonly chave: string;
}
export interface Eixo extends Nomeado {
  readonly valores: readonly Nomeado[];
}

/** `valores` leva a forma simples de um valor por eixo, pela ordem dos eixos. */
export interface Combinacao {
  readonly sku: string;
  readonly nome: string;
  readonly valores: readonly string[];
  /** Se há alguma por vender. Uma sem número declarado vende-se, menos em `garantido`. */
  readonly comStock: boolean;
  readonly publicada: boolean;
}
export interface CombinacaoDoDono extends Combinacao {
  readonly precoTipo: PrecoTipo;
  readonly precoMinor: bigint | null;
  readonly stockQuantidade: number | null;
  readonly stockReservada: number;
  /** O stock diz-se por ponto (KAM-391), na secção própria. */
  readonly repartido: boolean;
}

/** O `sku` é o do produto, também quando se perguntou por uma combinação. Sem eixos, não tem variantes. */
export interface Variantes<C extends Combinacao = Combinacao> {
  readonly sku: string;
  readonly nome: string;
  readonly eixos: readonly Eixo[];
  readonly combinacoes: readonly C[];
}
/** A `versao` não muda com uma reserva: uma venda não recusa ao dono o que ele está a escrever. */
export interface VariantesDoDono extends Variantes<CombinacaoDoDono> {
  readonly versao: string;
}

export interface EixoEscrito {
  readonly nome: string;
  readonly valores: readonly string[];
}
export interface GravacaoDeVariantes {
  readonly sku: string;
  readonly nome: string;
  /** Vazio: o produto volta a ser simples, com stock zero. */
  readonly eixos: readonly EixoEscrito[];
  /** As que se vendem. As outras saem da venda. */
  readonly combinacoes: readonly {
    readonly valores: readonly string[];
    readonly stock: number;
    /** `null`: o preço do produto. */
    readonly precoMinor: bigint | null;
  }[];
  readonly versao: string;
}

/** O que não serve no que o dono escreveu. */
export type CampoDasVariantes = "nome" | "eixos" | "valores" | "combinacoes" | "stock" | "preco" | "sku";
/**
 * ```text
 * textos            os textos não passam na política de conteúdos
 * sem_categoria     sem categoria nada se põe à venda
 * sem_preco         a combinação não tem preço, e o produto não tem um preço fixo
 * reservado         tira-se uma combinação, ou o produto simples, com unidades reservadas
 * repartido         o stock do produto, ou de uma combinação que se tira, está repartido por pontos: juntá-lo primeiro
 * stock_por_ponto   o stock desta combinação diz-se por ponto
 * abaixo            menos stock do que o reservado
 * sku_ocupado       o código que a combinação teria é de outro produto
 * ```
 */
export type RecusaDasVariantes =
  | "textos"
  | "sem_categoria"
  | "sem_preco"
  | "reservado"
  | "repartido"
  | "stock_por_ponto"
  | "abaixo"
  | "sku_ocupado";
export type DesfechoDasVariantes =
  | { readonly desfecho: "gravada" | "mudou"; readonly variantes: VariantesDoDono }
  | { readonly desfecho: "invalida"; readonly campo: CampoDasVariantes }
  /** `qual`: o nome da combinação, quando a recusa é de uma. */
  | { readonly desfecho: "recusada"; readonly motivo: RecusaDasVariantes; readonly qual: string | null };

export interface OperacoesDasVariantes {
  ler(ctx: Ctx, sku: string): Promise<Resultado<Variantes | VariantesDoDono>>;
  /** Ausente com a `COM_VARIANTES` desligada: lê-se, e não se cria. */
  gravar?(ctx: Ctx, pedido: GravacaoDeVariantes): Promise<Resultado<DesfechoDasVariantes>>;
}

/** *Proposta*. Vinte letras cabem no título de uma linha de lista do WhatsApp; o `sku` é o do id das listas. */
export const LIMITES_DAS_VARIANTES = { eixos: 3, valores: 30, combinacoes: 100, letras: 20, nome: 100, sku: 64 } as const;

/** Cabe no tecto do painel para esta rota, como o da ficha. *Proposta*. */
const PRAZO_DO_SCREEN_MS = 6_000;

const LETRAS = "0-9A-Za-zÀ-ÖØ-öø-ÿ";
/** Sem vírgula nem dois pontos, que separam os valores no painel, nem parênteses, que os juntam no nome. */
const FORMA_DO_VALOR = new RegExp(`^[${LETRAS}][${LETRAS} ./ºª°&%+"'’½-]*$`);
const FORMA_DO_SKU = new RegExp(`^[A-Za-z0-9][A-Za-z0-9._-]{0,${LIMITES_DAS_VARIANTES.sku - 1}}$`);
/** O que a resposta ao cliente recusaria como preço escrito à mão: quatro algarismos seguidos, milhares ou moeda. */
const PARECE_PRECO = /\d{4,}|\d[ .,]\d{3}(?!\d)|(?<![A-Za-z])(?:kzs?|akz|aoa|usd|eur|euros?|kwanzas?)(?![A-Za-z])/i;

const limpo = (texto: string): string => texto.normalize("NFC").replaceAll("×", "x").trim().replace(/\s+/g, " ");

/** «Azul-Céu» e «azul céu» dão `azul-ceu`; «P+» dá `p-mais`, para não ser o «P». */
export function chaveSimples(texto: string): string {
  return texto
    .replaceAll("½", " 1 2")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .replaceAll("+", " mais")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

export interface VariantesArrumadas {
  readonly nome: string;
  readonly eixos: readonly Eixo[];
  readonly combinacoes: readonly {
    readonly sku: string;
    readonly nome: string;
    readonly valores: readonly string[];
    readonly stock: number;
    readonly precoMinor: bigint | null;
  }[];
}

const repetidas = (chaves: readonly string[]): boolean => new Set(chaves).size < chaves.length;

/** O pedido arrumado, ou o campo que não serve. */
export function arrumarVariantes(p: GravacaoDeVariantes): VariantesArrumadas | CampoDasVariantes {
  const L = LIMITES_DAS_VARIANTES;
  const nome = limpo(p.nome);
  if (nome === "" || nome.length > L.nome || /[\p{Cc}\p{Cf}]/u.test(nome)) return "nome";
  const nomeado = (bruto: string): Nomeado | null => {
    const texto = limpo(bruto);
    const chave = chaveSimples(texto);
    return texto.length <= L.letras && FORMA_DO_VALOR.test(texto) && !PARECE_PRECO.test(texto) && chave !== ""
      ? { nome: texto, chave }
      : null;
  };
  if (p.eixos.length > L.eixos) return "eixos";
  const eixos: Eixo[] = [];
  for (const bruto of p.eixos) {
    const eixo = nomeado(bruto.nome);
    if (eixo === null) return "eixos";
    const valores = bruto.valores.map(nomeado);
    if (valores.length === 0 || valores.length > L.valores || !valores.every((v) => v !== null)) return "valores";
    if (repetidas(valores.map((v) => v.chave))) return "valores";
    eixos.push({ ...eixo, valores });
  }
  if (repetidas(eixos.map((e) => e.chave))) return "eixos";
  if (p.combinacoes.length > L.combinacoes || (eixos.length === 0) !== (p.combinacoes.length === 0)) return "combinacoes";
  const combinacoes: VariantesArrumadas["combinacoes"][number][] = [];
  for (const c of p.combinacoes) {
    if (c.valores.length !== eixos.length) return "combinacoes";
    const valores = eixos.map((e, i) => e.valores.find((v) => v.chave === chaveSimples(c.valores[i]!)));
    if (!valores.every((v) => v !== undefined)) return "combinacoes";
    if (!Number.isSafeInteger(c.stock) || c.stock < 0) return "stock";
    if (c.precoMinor !== null && c.precoMinor <= 0n) return "preco";
    const chaves = valores.map((v) => v.chave);
    const sku = [p.sku, ...chaves].join("-");
    if (!FORMA_DO_SKU.test(sku)) return "sku";
    combinacoes.push({
      sku,
      // Entre parênteses: um nome acabado em algarismos lia-se como um preço na resposta ao cliente.
      nome: nomeDaCombinacao(nome, valores.map((v) => v.nome)),
      valores: chaves,
      stock: c.stock,
      precoMinor: c.precoMinor,
    });
  }
  // «a-b» com «c» e «a» com «b-c» davam o mesmo código.
  if (repetidas(combinacoes.map((c) => c.sku))) return "sku";
  return { nome, eixos, combinacoes };
}

const nomeDaCombinacao = (nome: string, valores: readonly string[]): string => `${nome} (${valores.join(", ")})`;

/** O que se dá a ler ao classificador: o nome, e um texto por eixo. */
const textosDasVariantes = (v: Pick<VariantesArrumadas, "nome" | "eixos">): string[] => [
  v.nome,
  ...v.eixos.map((e) => `${e.nome}: ${e.valores.map((x) => x.nome).join(", ")}`),
];

// ------------------------------------------------------------------ a base

const COLUNAS = `o.sku, o.nome, o.estado, o.preco_tipo, o.preco_minor, o.preco_valido_ate, o.stock_modo, o.stock_quantidade,
         o.stock_reservada, o.categoria, o.categoria_restrita, o.eixos, o.variante_de, o.variante_valores, o.deleted_at`;

/** O produto, pelo código dele ou pelo de uma combinação. */
export const SQL_PRODUTO_DAS_VARIANTES = `
  SELECT ${COLUNAS}
    FROM platform.offer_terms o
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL AND o.estado <> 'arquivado'
     AND o.sku = (SELECT coalesce(f.variante_de, f.sku) FROM platform.offer_terms f
                   WHERE f.tenant_id = o.tenant_id AND f.sku = $2 AND f.deleted_at IS NULL)
`;

export const SQL_COMBINACOES = `
  SELECT ${COLUNAS},
         EXISTS (SELECT 1 FROM platform.stock_levels n WHERE n.tenant_id = o.tenant_id AND n.sku = o.sku) AS repartido
    FROM platform.offer_terms o
   WHERE o.tenant_id = $1 AND o.variante_de = $2 AND o.deleted_at IS NULL AND o.estado <> 'arquivado'
   ORDER BY o.sku COLLATE "C"
`;

export const SQL_TRANCAR_PRODUTO = `
  SELECT ${COLUNAS}
    FROM platform.offer_terms o
   WHERE o.tenant_id = $1 AND o.sku = $2 AND o.deleted_at IS NULL AND o.estado <> 'arquivado' AND o.variante_de IS NULL
     FOR UPDATE
`;

/** As combinações do produto, com as arquivadas, e quem já tiver um dos códigos pedidos. */
export const SQL_TRANCAR_COMBINACOES = `
  SELECT ${COLUNAS}
    FROM platform.offer_terms o
   WHERE o.tenant_id = $1 AND (o.variante_de = $2 OR o.sku = ANY ($3::text[]))
   ORDER BY o.sku COLLATE "C"
     FOR UPDATE
`;

export const SQL_ARQUIVAR_COMBINACAO = `
  UPDATE platform.offer_terms SET estado = 'arquivado', atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
`;

export const SQL_DEFINIR_EIXOS = `
  SELECT platform.variantes_definir(o.sku, $3::jsonb) AS desfecho
    FROM platform.offer_terms o WHERE o.tenant_id = $1 AND o.sku = $2
`;

export const SQL_MUDAR_NOME = `
  UPDATE platform.offer_terms SET nome = $3, atualizado_at = clock_timestamp() WHERE tenant_id = $1 AND sku = $2
`;

/** Nasce em rascunho e sem número: o stock escreve-o a `stock_declarar`, e quem a põe à venda é o `SQL_PUBLICAR`. */
export const SQL_CRIAR_COMBINACAO = `
  INSERT INTO platform.offer_terms
         (tenant_id, sku, nome, variante_de, variante_valores, preco_tipo, preco_minor, preco_atualizado_at, stock_modo, categoria)
  SELECT p.tenant_id, $3, $4, p.sku, $5::text[], $6, $7, now(), p.stock_modo, p.categoria
    FROM platform.offer_terms p
   WHERE p.tenant_id = $1 AND p.sku = $2
`;

/** Uma arquivada volta em rascunho: uma arquivada não se publica. */
export const SQL_ESCREVER_COMBINACAO = `
  UPDATE platform.offer_terms
     SET nome = $3, variante_valores = $4::text[], preco_tipo = $5, preco_minor = $6, preco_valido_ate = NULL,
         preco_atualizado_at = now(), estado = CASE estado WHEN 'arquivado' THEN 'rascunho' ELSE estado END,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
`;

/** Os que a base ainda não deixa pôr à venda com este nome. */
export const SQL_POR_DECIDIR = `
  SELECT d.sku
    FROM (SELECT unnest($2::text[]) AS sku, unnest($3::text[]) AS nome) d
   WHERE platform.oferta_publicavel($1::uuid, d.sku, d.nome) IS NOT NULL
`;

type Linha = Readonly<Record<string, unknown>>;

const minor = (valor: unknown): bigint | null => (valor === null || valor === undefined ? null : BigInt(String(valor)));

function lerEixos(linha: Linha): readonly Eixo[] {
  const bruto = linha["eixos"];
  const eixos = (typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? [])) as readonly EixoEscrito[];
  return eixos.map((e) => ({
    nome: e.nome,
    chave: chaveSimples(e.nome),
    valores: e.valores.map((v) => ({ nome: v, chave: chaveSimples(v) })),
  }));
}

const valoresDe = (linha: Linha): readonly string[] => (linha["variante_valores"] as readonly string[]).map(chaveSimples);

function comoCombinacao(linha: Linha): CombinacaoDoDono {
  const quantidade = minor(linha["stock_quantidade"]);
  const reservada = minor(linha["stock_reservada"]) ?? 0n;
  return {
    sku: String(linha["sku"]),
    nome: String(linha["nome"]),
    valores: valoresDe(linha),
    comStock: quantidade === null ? linha["stock_modo"] !== "garantido" : quantidade > reservada,
    publicada: linha["estado"] === "publicado" && linha["categoria_restrita"] === null,
    precoTipo: linha["preco_tipo"] as PrecoTipo,
    precoMinor: minor(linha["preco_minor"]),
    stockQuantidade: quantidade === null ? null : Number(quantidade),
    stockReservada: Number(reservada),
    repartido: linha["repartido"] === true,
  };
}

function comoVariantes(pai: Linha, filhas: readonly Linha[]): VariantesDoDono {
  const eixos = lerEixos(pai);
  const combinacoes = filhas.map(comoCombinacao);
  const lido = [
    String(pai["nome"]),
    JSON.stringify(eixos),
    ...combinacoes.map((c) => [c.sku, c.nome, c.publicada, c.precoTipo, c.precoMinor, c.stockQuantidade].join("\u001f")),
  ];
  const versao = createHash("sha256").update(lido.join("\u001e")).digest("hex").slice(0, 32);
  return { sku: String(pai["sku"]), nome: String(pai["nome"]), eixos, combinacoes, versao };
}

async function lerVariantes(cliente: ClienteSql, tenantId: string, sku: string): Promise<[Linha, VariantesDoDono] | null> {
  const [pai] = (await cliente.query(SQL_PRODUTO_DAS_VARIANTES, [tenantId, sku])).rows;
  if (pai === undefined) return null;
  const filhas = pai["eixos"] === null ? [] : (await cliente.query(SQL_COMBINACOES, [tenantId, pai["sku"]])).rows;
  return [pai, comoVariantes(pai, filhas)];
}

/** Desfaz a transacção e responde com a recusa. */
class RecusadaError extends Error {
  readonly motivo: RecusaDasVariantes;
  readonly qual: string | null;
  constructor(motivo: RecusaDasVariantes, qual: string | null = null) {
    super(motivo);
    this.motivo = motivo;
    this.qual = qual;
  }
}

/** Dá a cada nome a decisão que a base pede, com o veredicto já dado aos textos todos. */
async function decidirNomes(
  cliente: ClienteSql,
  tenantId: string,
  nomes: readonly { readonly sku: string; readonly nome: string }[],
  confianca: number,
): Promise<void> {
  const porDecidir = async (): Promise<Set<string>> => {
    const { rows } = await cliente.query(SQL_POR_DECIDIR, [tenantId, nomes.map((n) => n.sku), nomes.map((n) => n.nome)]);
    return new Set(rows.map((l) => String(l["sku"])));
  };
  const faltam = await porDecidir();
  if (faltam.size === 0) return;
  const [declarada] = (await cliente.query(SQL_CATEGORIA_DO_TENANT, [tenantId])).rows;
  const categoria = String(declarada?.["sujeito_ref"] ?? "");
  const dependencias = {
    politica: politicaCorrente(),
    classificador: { classificar: async () => ({ decisao: "permitida" as const, confianca }) },
    escritor: new EscritorSql(cliente as unknown as ConstructorParameters<typeof EscritorSql>[0]),
  };
  for (const { sku, nome } of nomes) {
    if (!faltam.has(sku)) continue;
    const entrada = { categoria_declarada: categoria, textos: [nome] };
    await screen({ tenantId, sujeitoTipo: "produto", sujeitoRef: sku }, entrada, dependencias);
  }
  // Uma decisão antiga, do motor ou de uma pessoa, pode continuar a recusar.
  const recusados = await porDecidir();
  const recusado = nomes.find((n) => recusados.has(n.sku));
  if (recusado !== undefined) throw new RecusadaError("textos", recusado.nome);
}

async function gravarTudo(
  cliente: ClienteSql,
  { tenantId, actor }: Ctx,
  pedido: GravacaoDeVariantes,
  novas: VariantesArrumadas,
  confianca: number | null,
): Promise<Resultado<DesfechoDasVariantes>> {
  const { sku } = pedido;
  const [pai] = (await cliente.query(SQL_TRANCAR_PRODUTO, [tenantId, sku])).rows;
  if (pai === undefined) return erro("NOT_FOUND");
  const presas = (await cliente.query(SQL_TRANCAR_COMBINACOES, [tenantId, sku, novas.combinacoes.map((c) => c.sku)])).rows;
  const antes = await lerVariantes(cliente, tenantId, sku);
  if (antes === null) throw new Error("um produto trancado deixou de se poder ler");
  const [, vistas] = antes;
  if (vistas.versao !== pedido.versao) return conflito({ desfecho: "mudou", variantes: vistas });
  // O que se deu a ler já não é o que se vai gravar: outra política, ou uma decisão nova pelo meio.
  if (confianca === null && precisaDeLer(vistas, novas)) return conflito({ desfecho: "mudou", variantes: vistas });

  const daqui = new Map(presas.map((l) => [String(l["sku"]), l]));
  const pedidas = new Set(novas.combinacoes.map((c) => c.sku));
  // Só um preço fixo se cobra: com o produto «a partir de», cada combinação tem de trazer o dela.
  const precoDoPai = pai["preco_tipo"] === "fixo" ? minor(pai["preco_minor"]) : null;
  if (novas.combinacoes.length > 0 && pai["categoria"] === null) throw new RecusadaError("sem_categoria");

  // Com outro número de eixos nenhuma antiga serve, mesmo que a nova fique com o código dela: sai, e volta com os
  // valores novos. A `variantes_definir` recusa-se a correr com combinações vivas do tamanho antigo.
  const outroTamanho = vistas.eixos.length !== novas.eixos.length;
  for (const linha of presas) {
    const filha = String(linha["sku"]);
    if (pedidas.has(filha) && (linha["variante_de"] !== sku || linha["deleted_at"] !== null)) throw new RecusadaError("sku_ocupado", filha);
    if (linha["variante_de"] !== sku || linha["estado"] === "arquivado" || linha["deleted_at"] !== null) continue;
    if (pedidas.has(filha)) {
      if (!outroTamanho) continue;
      daqui.set(filha, { ...linha, estado: "arquivado" });
    } else {
      if ((minor(linha["stock_reservada"]) ?? 0n) > 0n) throw new RecusadaError("reservado", String(linha["nome"]));
      // Uma arquivada não tem página onde se junte o stock, e ao voltar não se lhe podia escrever o número.
      if ((await cliente.query(SQL_ARTIGO_REPARTIDO, [tenantId, filha])).rows.length > 0) {
        throw new RecusadaError("repartido", String(linha["nome"]));
      }
    }
    await cliente.query(SQL_ARQUIVAR_COMBINACAO, [tenantId, filha]);
  }

  const escritos: readonly EixoEscrito[] = novas.eixos.map((e) => ({ nome: e.nome, valores: e.valores.map((v) => v.nome) }));
  const eixos = escritos.length === 0 ? null : JSON.stringify(escritos);
  const [definida] = (await cliente.query(SQL_DEFINIR_EIXOS, [tenantId, sku, eixos])).rows;
  const desfecho = definida?.["desfecho"];
  if (desfecho === "reservado" || desfecho === "repartido") throw new RecusadaError(desfecho);
  if (desfecho !== "definido") throw new Error(`variantes_definir respondeu ${String(desfecho)} a um produto trancado`);

  await decidirNomes(
    cliente,
    tenantId,
    [
      ...(pai["nome"] === novas.nome ? [] : [{ sku, nome: novas.nome }]),
      ...novas.combinacoes.filter((c) => daqui.get(c.sku)?.["nome"] !== c.nome || daqui.get(c.sku)?.["estado"] !== "publicado"),
    ],
    confianca ?? 0,
  );
  if (pai["nome"] !== novas.nome) await cliente.query(SQL_MUDAR_NOME, [tenantId, sku, novas.nome]);

  const nomesDosValores = novas.eixos.map((e) => new Map(e.valores.map((v) => [v.chave, v.nome])));
  for (const c of novas.combinacoes) {
    const linha = daqui.get(c.sku);
    const tipo: PrecoTipo = "fixo";
    const preco = c.precoMinor ?? precoDoPai;
    if (preco === null || preco <= 0n) throw new RecusadaError("sem_preco", c.nome);
    const valores = c.valores.map((chave, i) => nomesDosValores[i]!.get(chave)!);
    const mudouOPreco =
      linha === undefined || linha["preco_tipo"] !== tipo || minor(linha["preco_minor"]) !== preco || linha["preco_valido_ate"] !== null;
    const mudou =
      mudouOPreco ||
      linha["nome"] !== c.nome ||
      linha["estado"] === "arquivado" ||
      JSON.stringify(linha["variante_valores"]) !== JSON.stringify(valores);
    if (linha === undefined) {
      await cliente.query(SQL_CRIAR_COMBINACAO, [tenantId, sku, c.sku, c.nome, valores, tipo, preco]);
    } else if (mudou) {
      await cliente.query(SQL_ESCREVER_COMBINACAO, [tenantId, c.sku, c.nome, valores, tipo, preco]);
    }
    if (mudouOPreco) {
      const doAntes = linha === undefined ? {} : { preco_tipo: String(linha["preco_tipo"]), preco_minor: minor(linha["preco_minor"]) };
      await auditarPreco(cliente, tenantId, actor, c.sku, doAntes, { preco_tipo: tipo, preco_minor: preco }, "painel_do_dono");
    }
    await acertarStock(cliente, tenantId, actor, c, linha);
    if (linha?.["estado"] !== "publicado") {
      const publicada = await cliente.query(SQL_PUBLICAR, [tenantId, c.sku]);
      if (publicada.rows.length === 0) throw new RecusadaError("textos", c.nome);
    }
    if (mudouOPreco) await emitirPrecoAlterado(cliente, tenantId, c.sku, tipo, preco, MOEDA);
  }

  const depois = await lerVariantes(cliente, tenantId, sku);
  if (depois === null) throw new Error("um produto trancado deixou de se poder ler");
  const [paiDepois, agora] = depois;
  if (agora.versao !== vistas.versao) {
    // O resumo do antes e do depois, e nunca os textos, como na ficha.
    await cliente.query(SQL_AUDITAR, [
      tenantId, ACTOR_AUDITADO[actor.kind], actor.id, "settings.update", ENTIDADE_AUDITADA, sku, null,
      [sku, vistas.versao, agora.versao].join("\u001f"),
    ]);
    // Um só, com o código do produto: é dele o documento da pesquisa, que leva os valores.
    await emitirProdutoAlterado(cliente, tenantId, sku, paiDepois["estado"] as EstadoDaOferta);
  }
  return ok({ desfecho: "gravada", variantes: agora });
}

/**
 * Escreve o número da combinação, se mudou.
 *
 * Sem o aviso de stock baixo do `ajustarStock`: o dono acabou de escrever os números de todas, e um aviso por
 * cada tamanho com duas unidades não lhe dizia nada.
 */
async function acertarStock(
  cliente: ClienteSql,
  tenantId: string,
  actor: Ctx["actor"],
  { sku, nome, stock }: VariantesArrumadas["combinacoes"][number],
  linha: Linha | undefined,
): Promise<void> {
  const antes = linha === undefined ? null : minor(linha["stock_quantidade"]);
  if (antes === BigInt(stock)) return;
  if (linha !== undefined) {
    if (BigInt(stock) < (minor(linha["stock_reservada"]) ?? 0n)) throw new RecusadaError("abaixo", nome);
    if ((await cliente.query(SQL_ARTIGO_REPARTIDO, [tenantId, sku])).rows.length > 0) throw new RecusadaError("stock_por_ponto", nome);
  }
  await cliente.query(SQL_DECLARAR_STOCK, [tenantId, sku, stock]);
  await auditarStock(cliente, tenantId, actor, sku, { qty: antes }, { qty: stock }, "ajuste_de_stock");
  await emitirStockAjustado(cliente, tenantId, sku, stock, "ajuste_do_dono");
}

/** Se há textos que o cliente ainda não lia: o nome, um eixo, um valor, ou uma combinação que volta à venda. */
function precisaDeLer(antes: VariantesDoDono, novas: VariantesArrumadas): boolean {
  if (novas.eixos.length === 0) return antes.nome !== novas.nome;
  if (textosDasVariantes(antes).join("\n") !== textosDasVariantes(novas).join("\n")) return true;
  const publicadas = new Set(antes.combinacoes.filter((c) => c.publicada).map((c) => c.sku));
  return novas.combinacoes.some((c) => !publicadas.has(c.sku));
}

/** As operações, sobre a transacção de tenant e o `screen` de quem as monta. */
export function operacoesDasVariantes(
  comTenant: ComTenant,
  screenDoTexto: (ctx: Ctx, pedido: PedidoDeScreen) => Promise<Resultado<ResultadoDoScreenDoCom>>,
  /** A `COM_VARIANTES`. */
  gravam: boolean,
): OperacoesDasVariantes {
  const ler: OperacoesDasVariantes["ler"] = async (ctx, sku) => {
    const { tenantId, actor } = exigirCtx(ctx);
    const lidas = await comTenant(tenantId, (cliente) => lerVariantes(cliente, tenantId, sku));
    if (lidas === null) return erro("NOT_FOUND");
    const [pai, variantes] = lidas;
    if (actor.kind === "dono") return ok(variantes);
    if (pai["estado"] !== "publicado" || pai["categoria_restrita"] !== null) return erro("NOT_FOUND");
    // Ao assistente só o que está à venda, e sem os números: o preço dá-lho a `offer-view`.
    return ok({
      sku: variantes.sku,
      nome: variantes.nome,
      eixos: variantes.eixos,
      combinacoes: variantes.combinacoes
        .filter((c) => c.publicada)
        .map(({ sku: filha, nome, valores, comStock, publicada }) => ({ sku: filha, nome, valores, comStock, publicada })),
    });
  };
  if (!gravam) return { ler };
  return {
    ler,
    async gravar(ctx, pedido) {
      const validado = exigirCtx(ctx);
      const { tenantId, actor } = validado;
      if (actor.kind !== "dono") return erro("VALIDATION_ERROR");
      const novas = arrumarVariantes(pedido);
      if (typeof novas === "string") return ok({ desfecho: "invalida", campo: novas });
      const lidas = await comTenant(tenantId, (cliente) => lerVariantes(cliente, tenantId, pedido.sku));
      if (lidas === null || lidas[1].sku !== pedido.sku) return erro("NOT_FOUND");
      if (lidas[1].versao !== pedido.versao) return conflito({ desfecho: "mudou", variantes: lidas[1] });
      let confianca: number | null = null;
      if (precisaDeLer(lidas[1], novas)) {
        // Fora de qualquer transacção: o classificador é uma chamada à rede.
        const visto = await screenDoTexto(ctx, {
          sujeitoTipo: "produto",
          sujeitoRef: pedido.sku,
          categoriaDeclarada: null,
          textos: textosDasVariantes(novas),
          finalidade: FINALIDADE_DO_CATALOGO,
          prazoMs: PRAZO_DO_SCREEN_MS,
          soComVeredicto: true,
        });
        if (visto.tipo !== "ok") return erro(visto.tipo === "erro" ? visto.erro : "UPSTREAM_DOWN");
        if (visto.valor.publicavel !== true) {
          if (visto.valor.regras.includes(REGRA_CLASSIFICADOR_INDISPONIVEL)) return erro("UPSTREAM_DOWN");
          return ok({ desfecho: "recusada", motivo: "textos", qual: null });
        }
        confianca = visto.valor.confianca;
      }
      try {
        return await comTenant(tenantId, (cliente) => gravarTudo(cliente, validado, pedido, novas, confianca));
      } catch (excepcao) {
        if (excepcao instanceof RecusadaError) return ok({ desfecho: "recusada", motivo: excepcao.motivo, qual: excepcao.qual });
        throw excepcao;
      }
    },
  };
}
