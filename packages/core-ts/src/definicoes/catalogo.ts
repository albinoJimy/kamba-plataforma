/**
 * O catálogo das definições da loja (KAM-425).
 *
 * A fonte é `policy/definicoes_da_loja.yaml`; isto é a cópia que o COM (a recusa
 * de uma escrita fora do catálogo), o painel e os leitores em TypeScript usam. O
 * `libs/py-core/tests/test_definicoes_da_loja.py` recusa esta cópia se divergir,
 * como recusa a de Python.
 *
 * **Uma definição nova** é uma entrada no YAML, outra aqui e outra em Python, com
 * o leitor dela no mesmo PR. Não pede migração, rota nem página: o COM e o painel
 * servem o que estiver no catálogo.
 */

/** A versão do catálogo, a do ficheiro da política. */
export const VERSAO_DO_CATALOGO = "1.5.0";

/** O valor de uma definição: sim ou não, um inteiro, ou o código de uma opção. */
export type ValorDaDefinicao = boolean | number | string;

export type Definicao =
  | { readonly chave: string; readonly tipo: "booleano"; readonly omissao: boolean }
  | {
      readonly chave: string;
      readonly tipo: "inteiro";
      readonly unidade: string;
      readonly omissao: number;
      readonly minimo: number;
      readonly maximo: number;
    }
  | {
      readonly chave: string;
      readonly tipo: "escolha";
      readonly omissao: string;
      readonly opcoes: readonly string[];
    };

/** Os minutos sem o dono escrever que devolvem a conversa ao Assistente (`docs/tecnica/01` §10.2). */
export const SILENCIO_DO_DONO = {
  chave: "atendimento.silencio_dono_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 30,
  minimo: 5,
  maximo: 240,
} as const satisfies Definicao;

/** Os dias que a loja dá a si própria para resolver uma devolução (KAM-404). Passados, o painel avisa. */
export const PRAZO_DA_DEVOLUCAO = {
  chave: "pagamentos.prazo_devolucao_dias",
  tipo: "inteiro",
  unidade: "dias",
  omissao: 3,
  minimo: 1,
  maximo: 30,
} as const satisfies Definicao;

/** Se a loja lembra as marcações ao cliente (KAM-438). */
export const LEMBRAR_MARCACOES = {
  chave: "lembretes.marcacao",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Quantas horas antes da marcação sai o lembrete (KAM-438). */
export const ANTECEDENCIA_DO_LEMBRETE = {
  chave: "lembretes.marcacao_antecedencia_h",
  tipo: "inteiro",
  unidade: "horas",
  omissao: 24,
  minimo: 2,
  maximo: 72,
} as const satisfies Definicao;

/** Os meios por onde a loja recebe (KAM-400). O COM recusa activar um sem a conta dele. */
export const PAGAMENTO_TRANSFERENCIA = {
  chave: "pagamento.transferencia",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;
export const PAGAMENTO_MULTICAIXA_EXPRESS = {
  chave: "pagamento.multicaixa_express",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;
export const PAGAMENTO_NUMERARIO_LOJA = {
  chave: "pagamento.numerario_loja",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;
export const PAGAMENTO_NUMERARIO_ENTREGA = {
  chave: "pagamento.numerario_entrega",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Quantos dias se guarda o carrinho que o cliente deixou a meio (KAM-393). */
export const CARRINHO_GUARDAR_DIAS = {
  chave: "carrinho.guardar_dias",
  tipo: "inteiro",
  unidade: "dias",
  omissao: 7,
  minimo: 1,
  maximo: 30,
} as const satisfies Definicao;

/** Se a loja lembra ao cliente o carrinho que ele deixou (KAM-393). */
export const CARRINHO_LEMBRAR = {
  chave: "carrinho.lembrar",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Quantos minutos sem o cliente escrever até ao lembrete do carrinho (KAM-393). */
export const CARRINHO_LEMBRAR_APOS = {
  chave: "carrinho.lembrar_apos_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 120,
  minimo: 60,
  maximo: 720,
} as const satisfies Definicao;

/** Se a loja sugere produtos a quem junta um artigo ao carrinho (KAM-413). Lê-a o AGR. */
export const CARRINHO_SUGERIR = {
  chave: "carrinho.sugerir",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Se o Assistente pede um segundo contacto antes da encomenda (KAM-394). */
export const CLIENTE_SEGUNDO_CONTACTO = {
  chave: "cliente.pedir_segundo_contacto",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Se o Assistente pede o email do cliente (KAM-394). */
export const CLIENTE_EMAIL = {
  chave: "cliente.pedir_email",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Se o Assistente pergunta por observações para o pedido (KAM-394). */
export const CLIENTE_OBSERVACOES = {
  chave: "cliente.pedir_observacoes",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Se a loja precisa do NIF para facturar: ligada, o cliente não o pode saltar (KAM-394). */
export const CLIENTE_NIF = {
  chave: "cliente.exigir_nif",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/**
 * Quanto tempo a loja guarda o stock à espera do pagamento, por meio (KAM-398). Os limites
 * são a decisão 9(a) do fundador: 30 minutos a 72 horas. A omissão são as 24 h de sempre.
 */
export const PRAZO_TRANSFERENCIA = {
  chave: "reserva.prazo_transferencia_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 1440,
  minimo: 30,
  maximo: 4320,
} as const satisfies Definicao;
export const PRAZO_MULTICAIXA_EXPRESS = {
  chave: "reserva.prazo_multicaixa_express_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 1440,
  minimo: 30,
  maximo: 4320,
} as const satisfies Definicao;
export const PRAZO_NUMERARIO_LOJA = {
  chave: "reserva.prazo_numerario_loja_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 1440,
  minimo: 30,
  maximo: 4320,
} as const satisfies Definicao;
export const PRAZO_NUMERARIO_ENTREGA = {
  chave: "reserva.prazo_numerario_entrega_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 1440,
  minimo: 30,
  maximo: 4320,
} as const satisfies Definicao;

/** Se a loja confere a encomenda antes de a dar por pronta (KAM-406). */
export const ENCOMENDAS_CONFERENCIA = {
  chave: "encomendas.conferencia",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Quantas horas a loja dá a si própria para ter uma encomenda pronta (KAM-406). Passadas, o painel avisa. */
export const ENCOMENDAS_PRAZO = {
  chave: "encomendas.preparacao_prazo_h",
  tipo: "inteiro",
  unidade: "horas",
  omissao: 24,
  minimo: 1,
  maximo: 168,
} as const satisfies Definicao;

/** O que se oferece ao cliente quando falta um artigo, além de um colega (KAM-406). */
export const ENCOMENDAS_FALTA_SEGUIR = {
  chave: "encomendas.falta_seguir",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;
export const ENCOMENDAS_FALTA_REEMBOLSO = {
  chave: "encomendas.falta_reembolso",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Se o cliente cancela sozinho uma encomenda já paga até ela estar em preparação (KAM-399). Desligada, decide o dono. */
export const ENCOMENDAS_CANCELAR_PAGA = {
  chave: "encomendas.cancelar_paga",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Se a loja aceita cada encomenda antes de o cliente a pagar, e quanto tempo tem (KAM-432). */
export const ENCOMENDAS_APROVAR = {
  chave: "encomendas.aprovar",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;
export const ENCOMENDAS_APROVACAO_PRAZO = {
  chave: "encomendas.aprovacao_prazo_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 720,
  minimo: 15,
  maximo: 1380,
} as const satisfies Definicao;

/** Quantas horas a loja dá a si própria para entregar uma encomenda que saiu (KAM-408). Passadas, o painel avisa. */
export const ENTREGAS_PRAZO = {
  chave: "entregas.transito_prazo_h",
  tipo: "inteiro",
  unidade: "horas",
  omissao: 6,
  minimo: 1,
  maximo: 72,
} as const satisfies Definicao;

/** As partes do dia em que a loja volta a tentar uma entrega que falhou (KAM-408). */
export const ENTREGAS_MANHA = {
  chave: "entregas.periodo_manha",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;
export const ENTREGAS_TARDE = {
  chave: "entregas.periodo_tarde",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;
export const ENTREGAS_NOITE = {
  chave: "entregas.periodo_noite",
  tipo: "booleano",
  omissao: false,
} as const satisfies Definicao;

/** Todas, pela ordem da política. */
export const CATALOGO: readonly Definicao[] = [
  SILENCIO_DO_DONO,
  PRAZO_DA_DEVOLUCAO,
  LEMBRAR_MARCACOES,
  ANTECEDENCIA_DO_LEMBRETE,
  PAGAMENTO_TRANSFERENCIA,
  PAGAMENTO_MULTICAIXA_EXPRESS,
  PAGAMENTO_NUMERARIO_LOJA,
  PAGAMENTO_NUMERARIO_ENTREGA,
  CARRINHO_GUARDAR_DIAS,
  CARRINHO_LEMBRAR,
  CARRINHO_LEMBRAR_APOS,
  CARRINHO_SUGERIR,
  CLIENTE_SEGUNDO_CONTACTO,
  CLIENTE_EMAIL,
  CLIENTE_OBSERVACOES,
  CLIENTE_NIF,
  PRAZO_TRANSFERENCIA,
  PRAZO_MULTICAIXA_EXPRESS,
  PRAZO_NUMERARIO_LOJA,
  PRAZO_NUMERARIO_ENTREGA,
  ENCOMENDAS_CONFERENCIA,
  ENCOMENDAS_PRAZO,
  ENCOMENDAS_FALTA_SEGUIR,
  ENCOMENDAS_FALTA_REEMBOLSO,
  ENCOMENDAS_CANCELAR_PAGA,
  ENCOMENDAS_APROVAR,
  ENCOMENDAS_APROVACAO_PRAZO,
  ENTREGAS_PRAZO,
  ENTREGAS_MANHA,
  ENTREGAS_TARDE,
  ENTREGAS_NOITE,
];

/** A definição com esta chave, ou `undefined` se não está no catálogo. */
export function definicaoDe(chave: string, catalogo: readonly Definicao[] = CATALOGO): Definicao | undefined {
  return catalogo.find((d) => d.chave === chave);
}

/** `true` se o valor é do tipo da definição e cabe nos limites dela. */
export function valorAceite(definicao: Definicao, valor: unknown): valor is ValorDaDefinicao {
  switch (definicao.tipo) {
    case "booleano":
      return typeof valor === "boolean";
    case "inteiro":
      return (
        typeof valor === "number" &&
        Number.isInteger(valor) &&
        valor >= definicao.minimo &&
        valor <= definicao.maximo
      );
    case "escolha":
      return typeof valor === "string" && definicao.opcoes.includes(valor);
  }
}
