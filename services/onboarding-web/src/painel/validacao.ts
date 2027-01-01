/**
 * A validação do pedido de gravação do painel (KAM-099, critério 5).
 *
 * «Preço inteiro em Kz ≥ 0 e ≤ um máximo configurável; alteração de preço
 * > ±50% (*proposta*) pede confirmação extra; stock ≥ 0.»
 *
 * ## O stock grava-se com a `COM_STOCK_DO_DONO` ligada (KAM-390)
 *
 * Com ela desligada, o `ajustarStock` do COM audita e não escreve a quantidade, e
 * um «gravado» deixava o dono pôr 0 e o bot continuar a vender. Por isso, sem a
 * bandeira, um `stock` no corpo é **400** `stock_por_ligar`.
 *
 * Com ela, um corpo com `stock` e **sem** `preco_tipo` muda só o stock: o preço
 * que lá está pode ter cêntimos, que este formulário não escreve. O mesmo vale para o
 * `codigo_barras`, com a `COM_CODIGO_DE_BARRAS` (KAM-385): vazio tira o que lá está.
 *
 * Funções puras: nenhuma vai à rede, e todas correm **antes** de o painel
 * chamar o COM. O COM repete a parte que é dele (o par modo/preço, `≥ 0`,
 * inteiros), e isso não é duplicar a regra: é a mesma barreira em quem a
 * recebe sem passar por aqui.
 *
 * ## É `preco_tipo`, e não `preco_modo`
 *
 * O bloco escreve `preco_modo` no corpo do `PATCH`. O dicionário §3.3 põe
 * `preco_modo` na coluna «Substitui» desde a emenda 1.12, e o COM resolveu a
 * mesma divergência a favor do dicionário (`services/com/src/port/contrato.ts`).
 * O corpo usa `preco_tipo`; a divergência fica registada na verificação do
 * bloco.
 *
 * ## O preço viaja em unidade menor, e tem de ser Kz inteiros
 *
 * O corpo leva `preco_minor`, como todo o dinheiro desta casa (dicionário §3.3:
 * o `preco_kz` está na coluna «Substitui»). O dono escreve Kz na página, e é o
 * guião que acrescenta os dois zeros; aqui recusa-se o que não for múltiplo de
 * 100, porque o critério 5 pede «preço inteiro em Kz».
 */

import { lerCodigoDeBarras } from "@kamba/core-ts/trust";

import { PRECO_TIPOS, type PrecoTipo } from "./comercio.ts";

/** Unidades menores por kwanza. */
export const CENTIMOS_POR_KZ = 100n;

/**
 * O preço máximo por omissão, em Kz. ***Proposta***: 100 000 000 Kz.
 *
 * Configurável por `PAINEL_PRECO_MAXIMO_KZ` (critério 5). O número não é um
 * limite de negócio: é o que separa um preço de um engano de teclado com zeros
 * a mais.
 */
export const PRECO_MAXIMO_KZ_POR_OMISSAO = 100_000_000n;

/** A variação a partir da qual se pede confirmação, em pontos percentuais. ***Proposta***: 50. */
export const VARIACAO_QUE_PEDE_CONFIRMACAO = 50n;

/**
 * O tecto da quantidade. ***Proposta***: 1 000 000, o `STOCK_MAXIMO_DA_FOLHA` do
 * COM, que o ensaio confronta.
 */
export const STOCK_MAXIMO = 1_000_000;

/** O pedido já validado, e o que falta saber dele. */
export interface PedidoValido {
  /** `null` quer dizer «o preço fica como está» (KAM-390). */
  readonly preco: { readonly tipo: PrecoTipo; readonly minor: bigint | null } | null;
  readonly stock: number | null;
  /** Ausente quer dizer «o código fica como está», e `null` tira-o (KAM-385). */
  readonly codigoBarras?: string | null;
  readonly versao: string;
  readonly confirmarVariacao: boolean;
}

export type Leitura = { readonly tipo: "ok"; readonly pedido: PedidoValido } | { readonly tipo: "erro"; readonly campo: string };

/**
 * Um valor em Kz como o painel o mostra (KAM-644): «1500», «1 500», «1.500», «1.500,00», com ou sem «Kz» no fim.
 * Os milhares são de três em três, com o mesmo separador. «1.5», «1,500» e «15.00» podiam ser duas quantias, e não passam.
 * É texto porque o guião da página do produto usa a mesma.
 */
export const FORMA_DE_KZ = "^([0-9]{1,15}|[0-9]{1,3}([ .])[0-9]{3}(?:\\2[0-9]{3}){0,3})(?:,([0-9]{2}))?(?: ?kz)?$";
const VALOR_EM_KZ = new RegExp(FORMA_DE_KZ, "i");

/** O valor sem separadores, com os cêntimos à parte, ou `null` se não se percebe. */
export function lerKz(texto: string): { readonly kz: string; readonly centimos: string } | null {
  const m = VALOR_EM_KZ.exec(texto.replace(/\s+/g, " ").trim());
  return m === null ? null : { kz: m[1]!.replace(/[ .]/g, ""), centimos: m[3] ?? "00" };
}

/** O preço máximo em Kz, de uma variável de ambiente, ou a omissão. Lança se ilegível. */
export function precoMaximoKz(bruto: string | undefined): bigint {
  const limpo = (bruto ?? "").trim();
  if (limpo === "") return PRECO_MAXIMO_KZ_POR_OMISSAO;
  if (!/^[0-9]{1,15}$/.test(limpo) || BigInt(limpo) === 0n) {
    throw new Error("PAINEL_PRECO_MAXIMO_KZ invalida");
  }
  return BigInt(limpo);
}

/**
 * O corpo do `PATCH`, validado. Devolve o **campo** que falhou, e não o valor.
 *
 * `preco_minor` é cadeia de dígitos ou inteiro seguro, múltiplo de 100 (Kz
 * inteiros). Ausente ou `null` para `sob_consulta`, e obrigatório nos outros dois.
 */
export function lerPedido(corpo: Record<string, unknown>, maximoKz: bigint, stockDoDono = false, codigoDeBarras = false): Leitura {
  const stock = corpo["stock"];
  const codigo = corpo["codigo_barras"];
  const semPreco =
    ((stockDoDono && stock !== undefined) || (codigoDeBarras && codigo !== undefined)) &&
    corpo["preco_tipo"] === undefined &&
    corpo["preco_minor"] === undefined;
  let preco: PedidoValido["preco"] = null;
  if (!semPreco) {
    const lido = lerPreco(corpo, maximoKz);
    if (typeof lido === "string") return { tipo: "erro", campo: lido };
    preco = lido;
  }
  if (stock !== undefined && !stockDoDono) return { tipo: "erro", campo: "stock_por_ligar" };
  if (stock !== undefined && (!Number.isSafeInteger(stock) || (stock as number) < 0 || (stock as number) > STOCK_MAXIMO)) {
    return { tipo: "erro", campo: "stock" };
  }
  if (codigo !== undefined && !codigoDeBarras) return { tipo: "erro", campo: "codigo_barras_por_ligar" };
  const tiraOCodigo = codigo === null || (typeof codigo === "string" && codigo.trim() === "");
  const codigoBarras = typeof codigo === "string" ? lerCodigoDeBarras(codigo) : null;
  if (codigo !== undefined && !tiraOCodigo && codigoBarras === null) return { tipo: "erro", campo: "codigo_barras" };
  const versao = corpo["versao"];
  if (typeof versao !== "string" || versao.length === 0 || versao.length > 40) {
    return { tipo: "erro", campo: "versao" };
  }
  const confirmar = corpo["confirmar_variacao"];
  if (confirmar !== undefined && typeof confirmar !== "boolean") return { tipo: "erro", campo: "confirmar_variacao" };
  return {
    tipo: "ok",
    pedido: {
      preco,
      stock: stock === undefined ? null : (stock as number),
      ...(codigo === undefined ? {} : { codigoBarras }),
      versao,
      confirmarVariacao: confirmar === true,
    },
  };
}

/** O par modo e preço, ou o nome do campo que falhou. */
function lerPreco(corpo: Record<string, unknown>, maximoKz: bigint): NonNullable<PedidoValido["preco"]> | string {
  const precoTipo = corpo["preco_tipo"];
  if (typeof precoTipo !== "string" || !(PRECO_TIPOS as readonly string[]).includes(precoTipo)) {
    return "preco_tipo";
  }
  const bruto = corpo["preco_minor"];
  let precoMinor: bigint | null = null;
  if (precoTipo === "sob_consulta") {
    if (bruto !== undefined && bruto !== null) return "preco_minor";
  } else {
    let minor: bigint | null = null;
    if (typeof bruto === "string" && /^[0-9]{1,17}$/.test(bruto)) minor = BigInt(bruto);
    if (typeof bruto === "number" && Number.isSafeInteger(bruto) && bruto >= 0) minor = BigInt(bruto);
    // KAM-630: zero não é um preço. Quem não o quer dizer escolhe «Sob consulta».
    if (minor === null || minor === 0n || minor % CENTIMOS_POR_KZ !== 0n || minor > maximoKz * CENTIMOS_POR_KZ) {
      return "preco_minor";
    }
    precoMinor = minor;
  }
  return { tipo: precoTipo as PrecoTipo, minor: precoMinor };
}

/**
 * A variação do preço, em pontos percentuais inteiros arredondados para cima,
 * ou `null` quando não se compara.
 *
 * Não se compara quando um dos dois lados não tem número (`sob_consulta`, ou um
 * preço anterior nulo): passar de «sob consulta» a um preço não é uma variação,
 * é o primeiro preço. Um preço anterior **zero** que passa a positivo é
 * variação infinita, e devolve-se o tecto que pede sempre confirmação.
 */
export function variacaoPct(antes: bigint | null, depois: bigint | null): bigint | null {
  if (antes === null || depois === null) return null;
  if (antes === 0n) return depois === 0n ? 0n : 1_000_000n;
  const diferenca = depois > antes ? depois - antes : antes - depois;
  return (diferenca * 100n + antes - 1n) / antes;
}

/** A gravação precisa de confirmação extra? */
export function pedeConfirmacao(antes: bigint | null, depois: bigint | null): boolean {
  const v = variacaoPct(antes, depois);
  return v !== null && v > VARIACAO_QUE_PEDE_CONFIRMACAO;
}
