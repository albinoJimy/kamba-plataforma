/**
 * A gestão das vendas pelo dono (KAM-411): o vocabulário.
 *
 *     consultas.ts    o SQL
 *     encomenda.ts    a encomenda trancada, e porque não se lhe mexe
 *     reservas.ts     as reservas activas: listar, libertar e prolongar
 *     proposta.ts     o que a loja quer mudar, com as linhas, a entrega e o total conferidos
 *     correccoes.ts   propor, retirar, responder, e o reembolso parcial
 *     listas.ts       as vendas perdidas, os carrinhos parados e a ficha do cliente
 *     index.ts        as operações, com quem as pode pedir
 *
 * Uma encomenda não se altera: as linhas e o total dela ficam presos desde que o cliente a confirmou.
 * Corrigir é propor outra, e só vale quando o cliente a aceita. Depois de paga, só se devolve uma
 * parte (KAM-404), e quem devolve é a loja (ADR-004).
 */

/** A flag, no `com` e no `onboarding-web`. Só `1` a liga. O AGR segue o que o COM lhe responde. */
export const BANDEIRA_DO_PAINEL_DE_GESTAO = "COM_PAINEL_DE_GESTAO";

export const gestaoLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DO_PAINEL_DE_GESTAO]?.trim() === "1";

/** A loja libertou a reserva: a encomenda cancela-se, e o AGR di-lo ao cliente. */
export const CAUSA_DA_LOJA = "loja_liberta";
/** O cliente aceitou a versão nova: a antiga cancela-se, e o cliente só ouve falar da nova. */
export const CAUSA_DA_CORRECCAO = "correccao_aceite";

/** Porque a loja corrige. O `CHECK` da `order_corrections`. */
export const MOTIVOS_DA_CORRECCAO = ["pedido_do_cliente", "erro_no_pedido", "sem_stock", "outro"] as const;
export type MotivoDaCorreccao = (typeof MOTIVOS_DA_CORRECCAO)[number];

export const eMotivoDaCorreccao = (valor: unknown): valor is MotivoDaCorreccao =>
  (MOTIVOS_DA_CORRECCAO as readonly unknown[]).includes(valor);

/** Quantas linhas mostra cada lista. *Proposta*. */
export const LINHAS_DA_LISTA = 100;
/** Até quando para trás vão as vendas perdidas, em dias. *Proposta*. */
export const DIAS_DAS_PERDIDAS = 30;
/** Um carrinho está parado quando o cliente não lhe mexe há estas horas. *Proposta*. */
export const HORAS_DO_CARRINHO_PARADO = 1;
/** Quantas encomendas e quantas conversas passadas a uma pessoa mostra a ficha. *Proposta*. */
export const LINHAS_DA_FICHA = 50;

/** Porque não se mexe numa encomenda por pagar. Serve a libertar, a prolongar e a corrigir. */
export type RecusaPorEstado =
  | "ja_paga"
  | "em_verificacao"
  | "com_recebido"
  | "em_entrega"
  | "ja_fechada";

export type RecusaDeLibertar = RecusaPorEstado | "sem_reserva";
/**
 * ```text
 * sem_cobranca    ainda não há dados de pagamento: não há prazo a prolongar
 * por_referencia  o prazo da referência é do facilitador, e a loja não o muda
 * no_limite       já vai nas 72 h desde a reserva (KAM-398)
 * mudou           o prazo já não é o que a página mostrava: alguém o mudou, ou o pedido repetiu-se
 * ```
 */
export type RecusaDeProlongar = RecusaDeLibertar | "sem_cobranca" | "por_referencia" | "no_limite" | "mudou";

export type RecusaDeCorrigir =
  | RecusaPorEstado
  /** KAM-432: espera que a loja a aceite. A proposta não parava esse prazo, e o cliente perdia as duas. */
  | "por_aceitar"
  | "sem_mudanca"
  /** Um artigo que não se vende agora, ou que não tem unidades que cheguem. */
  | "artigo_indisponivel"
  | "sem_stock"
  /** O preço da linha foi combinado para aquela quantidade: não se sabe o de outra. */
  | "preco_combinado"
  | "sem_morada"
  | "zona_indisponivel"
  | "ponto_indisponivel"
  | "meio_indisponivel"
  | "acima_do_limite";

interface Feita {
  readonly feito: true;
  readonly numeroPublico: string;
}
interface PorFazer<M> {
  readonly feito: false;
  readonly motivo: M;
  /** O artigo de que se fala, quando é um. */
  readonly sku?: string;
}

export type RespostaDeLibertar = Feita | PorFazer<RecusaDeLibertar>;
export type RespostaDeProlongar = (Feita & { readonly ate: string }) | PorFazer<RecusaDeProlongar>;
export type RespostaDeCorrigir =
  | (Feita & { readonly correccaoId: string; readonly totalMinor: bigint; readonly currency: string })
  | PorFazer<RecusaDeCorrigir>;
export type RespostaDeRetirar = { readonly feito: boolean };

/**
 * O que o cliente ouve quando responde. `ja_nao_vale` se a loja retirou a proposta, se a encomenda
 * mudou de estado ou se já não se consegue fazer; `sem_stock` se um artigo se esgotou entretanto.
 */
export type RespostaAoCliente =
  | {
      readonly feito: true;
      readonly aceite: boolean;
      /** O da encomenda nova, ou o de sempre se o cliente recusou. */
      readonly numeroPublico: string;
    }
  | { readonly feito: false; readonly motivo: "ja_nao_vale" | "sem_stock"; readonly numeroPublico: string };

export type RespostaDoReembolso =
  | (Feita & { readonly valorMinor: bigint; readonly currency: string })
  | { readonly feito: false; readonly motivo: "por_pagar" | "ja_em_reembolso" | "mudou" }
  | {
      readonly feito: false;
      readonly motivo: "valor_a_mais";
      /** O mais que ainda se pode devolver por aqui. */
      readonly maximoMinor: bigint;
      readonly currency: string;
    };

/** O que a loja pede. Uma linha que falte deixa a encomenda. */
export interface PedidoDeCorreccao {
  readonly motivo: MotivoDaCorreccao;
  readonly linhas: readonly { readonly sku: string; readonly qty: number }[];
  /** Ausente, a entrega fica como está. */
  readonly entrega?:
    | { readonly modo: "levantamento"; readonly pontoId?: string | undefined }
    | { readonly modo: "entrega"; readonly zonaId: string }
    | undefined;
}
