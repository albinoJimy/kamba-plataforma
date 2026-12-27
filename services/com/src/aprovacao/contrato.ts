/**
 * A loja aceita ou recusa uma encomenda antes de o cliente a pagar (KAM-432): o vocabulário.
 *
 *     consultas.ts   o SQL
 *     prazo.ts       se a encomenda que nasce espera pela loja, e até quando
 *     decidir.ts     a resposta, na transacção de quem chama
 *     index.ts       as operações, com quem as pode pedir
 *
 * O ciclo continua a ser a coluna `orders_mirror.confirmacao_dono` (KAM-046), com o varrimento do
 * KAM-280 a tratar de quem não responde. Aqui entra o que faltava: quem responde, a reserva e o
 * evento que deixa cobrar.
 */

/**
 * A flag, no `com` e no `onboarding-web`. Só `1` a liga. **Decide só se uma encomenda nasce à espera da
 * loja**: responder às que já esperam pode-se sempre, para que desligá-la não deixe nenhuma presa. O AGR
 * segue o que o COM lhe responde.
 */
export const BANDEIRA_DA_APROVACAO = "COM_APROVACAO_DO_DONO";

export const aprovacaoLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DA_APROVACAO]?.trim() === "1";

/**
 * Porque a loja recusa. Lista fechada: o cliente lê uma frase nossa, e nunca texto do dono. `outro`
 * é recusar sem dizer porquê.
 */
export const MOTIVOS_DA_RECUSA = ["sem_stock", "loja_fechada", "entrega", "outro"] as const;
export type MotivoDaRecusa = (typeof MOTIVOS_DA_RECUSA)[number];

export const eMotivoDaRecusa = (valor: unknown): valor is MotivoDaRecusa =>
  (MOTIVOS_DA_RECUSA as readonly unknown[]).includes(valor);

/**
 * A `causa` do registo, que é o `motivo` do `order.cancelled`: é por ela que o AGR escolhe a frase
 * ao cliente. A `dono_recusa` é a do KAM-046, e continua a ser a de quem não diz porquê.
 */
export const CAUSA_POR_MOTIVO: Readonly<Record<MotivoDaRecusa, string>> = {
  sem_stock: "dono_recusa_sem_stock",
  loja_fechada: "dono_recusa_loja_fechada",
  entrega: "dono_recusa_entrega",
  outro: "dono_recusa",
};

/** A loja aceitou, e um artigo já não chegava: cancela-se sem cobrar. */
export const CAUSA_ACEITE_SEM_STOCK = "aceite_sem_stock";

/**
 * Como a encomenda ficou:
 *
 * ```text
 * aceite      reservada, e a cobrança vem a caminho
 * sem_stock   a loja aceitou e já não havia: cancelada, sem cobrança
 * recusada    a loja disse que não
 * expirada    ninguém respondeu a tempo
 * cancelada   já não vale por outra razão: o cliente desistiu, ou não a pagou a tempo
 * ```
 */
export const DESFECHOS_DA_APROVACAO = ["aceite", "sem_stock", "recusada", "expirada", "cancelada"] as const;
export type DesfechoDaAprovacao = (typeof DESFECHOS_DA_APROVACAO)[number];

/**
 * `mudou` é `false` quando a resposta já estava dada: o mesmo botão outra vez, ou o painel e o
 * WhatsApp ao mesmo tempo. O `desfecho` é sempre o que ficou.
 */
export interface RespostaDaAprovacao {
  readonly numeroPublico: string;
  readonly desfecho: DesfechoDaAprovacao;
  readonly mudou: boolean;
}

/** Uma encomenda à espera da loja. */
export interface PorAprovar {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly totalMinor: bigint;
  readonly currency: string;
  readonly entregaModo: string;
  readonly linhas: readonly { readonly nome: string; readonly qty: number }[];
  readonly criadoAt: string;
  /** Até quando se responde, em ISO UTC. */
  readonly ate: string;
}

/** Levanta para desfazer a transacção: ou se faz tudo, ou nada. */
export class AprovacaoPorFazer extends Error {
  constructor(orderId: string, porque: string) {
    super(`a resposta da loja a encomenda ${orderId} nao se gravou (${porque})`);
    this.name = "AprovacaoPorFazer";
  }
}
