/**
 * O carrinho guardado (KAM-393): o vocabulário.
 *
 *     consultas.ts   o SQL
 *     guardados.ts   guardar, ler e largar, e o fecho quando a encomenda nasce
 *     lembrete.ts    quando se lembra, e o que a volta do *job* confere antes
 *
 * Quem guarda é o AGR, depois de cada turno que mudou o carrinho, e **só guarda**: o
 * preço e o stock voltam a conferir-se no `propose-cart` antes de o carrinho se oferecer.
 */

import type { Ambiente } from "../lembretes/contrato.ts";
import type { Ctx, Resultado } from "../port/index.ts";

/** A flag dos carrinhos guardados, no COM e no AGR. Desligada, as rotas dão 501. */
export const VARIAVEL_DO_CARRINHO_GUARDADO = "KAMBA_CARRINHO_GUARDADO";

/**
 * A flag do lembrete de carrinho, no COM (que o marca) e no *job* (que o escreve).
 *
 * **Não é a `KAMBA_LEMBRETES`**: essa, no COM, passava também a prometer o aviso das
 * marcações, que ainda não se pode cumprir (KAM-435 e KAM-436).
 */
export const VARIAVEL_DO_LEMBRETE_DO_CARRINHO = "KAMBA_LEMBRETE_DO_CARRINHO";

const ligada = (valor: string | undefined): boolean => (valor ?? "").trim() === "ligada";

export const carrinhosGuardados = (ambiente: Ambiente): boolean => ligada(ambiente[VARIAVEL_DO_CARRINHO_GUARDADO]);

/** Só com as duas: sem carrinho guardado não há o que lembrar. */
export const lembreteDoCarrinhoLigado = (ambiente: Ambiente): boolean =>
  carrinhosGuardados(ambiente) && ligada(ambiente[VARIAVEL_DO_LEMBRETE_DO_CARRINHO]);

/** As linhas de um carrinho, no máximo. O `MAXIMO_DE_LINHAS_DO_CARRINHO` do AGR, e o `CHECK` da base. */
export const LINHAS_DO_CARRINHO = 10;

export interface LinhaAGuardar {
  readonly sku: string;
  readonly qty: number;
  /** O preço que o cliente viu, ou `null` (uma cotação). Só para lhe dizer que mudou. */
  readonly precoMinor: bigint | null;
}

export interface CarrinhoAGuardar {
  readonly contactId: string;
  /** O carrinho guardado de que este é a continuação, ou `null`. */
  readonly guardadoId: string | null;
  readonly draftId: string;
  readonly linhas: readonly LinhaAGuardar[];
  readonly totalMinor: bigint;
}

/** Uma linha como se lê: com o nome e o tipo de preço de agora, mesmo de um artigo já despublicado. */
export interface LinhaGuardada extends LinhaAGuardar {
  readonly nome: string;
  readonly precoTipo: string;
}

export interface CarrinhoGuardado {
  readonly guardadoId: string;
  readonly totalMinor: bigint;
  readonly mexidoAt: string;
  readonly expiraAt: string;
  readonly linhas: readonly LinhaGuardada[];
  /** Quantas linhas ficaram de fora por a loja ter apagado o artigo. */
  readonly apagadas: number;
  /** O lembrete deste carrinho foi a última coisa que se disse ao cliente. */
  readonly lembrado: boolean;
}

export interface Guardado {
  /** O que ficou aberto, ou `null` se deste rascunho já nasceu uma encomenda. */
  readonly guardadoId: string | null;
  /** Fechou-se outro que o cliente ainda podia retomar. Diz-se-lhe. */
  readonly substituiu: boolean;
}

export interface OperacoesDosCarrinhos {
  guardar(ctx: Ctx, carrinho: CarrinhoAGuardar): Promise<Resultado<Guardado>>;
  /** O aberto e dentro do prazo, ou `null`. */
  ler(ctx: Ctx, contactId: string): Promise<Resultado<{ readonly carrinho: CarrinhoGuardado | null }>>;
  /** Com `guardadoId`, só larga esse: um botão antigo não esvazia um carrinho novo. */
  largar(ctx: Ctx, contactId: string, guardadoId: string | null): Promise<Resultado<{ readonly largado: boolean }>>;
}
