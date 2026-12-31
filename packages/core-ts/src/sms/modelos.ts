/**
 * Os modelos de SMS: lista fechada, sem dados pessoais (KAM-116, critério 6).
 *
 * «O texto do OTP vem de um modelo fixo («não partilhe este código») sem dados
 * pessoais.»
 *
 * ## A lista fechada é o que mantém o marketing fora
 *
 * Os *Fora de âmbito* do ticket dizem «SMS de marketing», e o Contexto diz
 * porquê: o Art. 19.º da Lei 22/11 e o Instrutivo INACOM 4/20
 * (`../../../../docs/tecnica/evidencia/E3_Regulatorio_Dados.md` §1) — cuja
 * aplicação directa a uma plataforma está **por confirmar (a confirmar por
 * parecer)**. Uma proibição escrita num comentário não impede nada; **um
 * registo fechado impede**, porque não há como enviar um texto que não esteja
 * aqui. O `send` recebe um `NomeDeModelo`, não um corpo: compor texto livre não
 * é uma operação desta porta.
 *
 * A `finalidade` tem dois valores — `otp` e `aviso_de_servico` — e **não tem**
 * `marketing`. Acrescentá-lo é uma alteração visível num diff, e passa pelo
 * parecer que a E3 pede.
 *
 * ## Os avisos de serviço entraram com o ticket que os manda
 *
 * O KAM-116 escreveu só o `otp_posse_telefone`, porque nenhum documento fixava
 * então o texto de um aviso de serviço, e deixou a `finalidade` aberta para o
 * ticket que mandasse um. Esse ticket é o KAM-196: os cinco `revisao_*` são o
 * aviso ao dono sobre a decisão da fila de revisão (`../revisao/avisos.ts`).
 *
 * **Não levam texto livre.** O único parâmetro deles é o **código** de um motivo
 * público, e o texto que entra no corpo é o texto fixo da fila
 * (`TEXTO_DO_MOTIVO_PUBLICO` ou a sua primeira frase, `CAUSA_DO_MOTIVO_PUBLICO`).
 * Quem revê não escreve para o dono, e por isso nenhum revisor consegue pôr num
 * SMS um nome, um número ou um juízo.
 *
 * Os seis `ts_*` são o aviso ao dono de um passo da escada de sanções de Trust &
 * Safety (KAM-097, `../trust/avisos.ts`). **Não têm parâmetro nenhum**: cada um
 * é o texto fixo do seu motivo público (`TEXTO_DO_MOTIVO_DA_SANCAO`), e um
 * ensaio prende os dois ao mesmo texto. A heurística que levou à sanção não tem
 * por onde entrar.
 *
 * ## Sem acentos no corpo, e a razão é o tamanho do segmento
 *
 * O conjunto escreve-se em português europeu com acentos; **o corpo de um SMS é
 * carga útil de rede e não prosa**. O alfabeto GSM 03.38 (GSM-7) leva 160
 * caracteres por segmento e não tem `ã`, `é` nem `ç`: um só acento obriga o
 * agregador a codificar a mensagem em UCS-2, que desce para 70 caracteres e
 * pode partir o SMS em dois — dois segmentos, duas tarifas, e duas chances de
 * um chegar e o outro não.
 *
 * O GSM 03.38 é uma norma e está **CONFIRMADO** como norma; o que está **NÃO
 * VERIFICADO** é que o agregador escolhido e as duas operadoras a apliquem
 * assim, porque não há agregador escolhido. Por isso o corpo é ASCII — a
 * escolha conservadora é a que funciona nos dois casos — e o comprimento
 * máximo é verificado, para que um modelo novo não parta um SMS em silêncio.
 *
 * ## O que o `revelar()` do código faz aqui, e só aqui
 *
 * Este ficheiro é o **único** sítio do módulo onde o `CodigoOtp.revelar()` é
 * chamado: o corpo do SMS é o destino legítimo do código em claro. Um segundo
 * sítio de chamada é um achado de revisão (ver `codigo.ts`).
 */

import {
  CAUSA_DO_MOTIVO_PUBLICO,
  MOTIVOS_PUBLICOS,
  TEXTO_DO_MOTIVO_PUBLICO,
  type MotivoPublico,
} from "../revisao/contrato.ts";
import { CodigoOtp } from "./codigo.ts";

/** Para que serve um SMS deste módulo. **Não tem `marketing`** — ver a nota. */
export const FINALIDADES = ["otp", "aviso_de_servico"] as const;

export type Finalidade = (typeof FINALIDADES)[number];

/** Os modelos que existem. Um nome fora daqui não tem como ser enviado. */
export const NOMES_DE_MODELO = [
  "otp_posse_telefone",
  "otp_conta_bancaria",
  "revisao_aprovado",
  "revisao_rejeitado",
  "revisao_pedir_info",
  "revisao_recurso_aprovado",
  "revisao_recurso_mantido",
  "revisao_falta_aceitar",
  "revisao_ligar_numero",
  "revisao_cancelado",
  "revisao_abandonado",
  "revisao_vai_fechar",
  "revisao_loja_suspensa",
  "revisao_loja_reposta",
  "guia_reconectar",
  "guia_sincronizacao_falhou",
  "guia_sincronizacao_lembrete",
  "ts_aviso",
  "ts_limitacao",
  "ts_suspensao",
  "ts_encerramento",
  "ts_recurso_aceite",
  "ts_recurso_mantido",
  "avisos_por_dar",
  "avisos_no_painel",
  "numero_parado",
  "numero_do_dono_a_mudar",
  "mensalidade_pedido",
  "mensalidade_lembrete",
  "mensalidade_aviso",
  "mensalidade_aviso_sem_telemovel",
  "mensalidade_paragem",
  "mensalidade_valor",
] as const;

export type NomeDeModelo = (typeof NOMES_DE_MODELO)[number];

/**
 * Caracteres por segmento em GSM-7. Um modelo que passe daqui **levanta**.
 *
 * O corpo rendido conta com os parâmetros substituídos pelos valores mais
 * longos que a validação admite, e não com os marcadores: um modelo que cabe
 * com `{codigo}` e não cabe com oito algarismos não é um modelo que cabe.
 */
export const CARACTERES_POR_SEGMENTO = 160;

/**
 * Os parâmetros que um modelo pode ter. Lista fechada, como a dos modelos.
 *
 * `motivo` e `causa` recebem o **código** de um motivo público da fila de
 * revisão e rendem o texto fixo dele — o inteiro, ou só a primeira frase.
 */
export const PARAMETROS = ["codigo", "validade_min", "motivo", "causa", "por_ver", "valor_minor", "data", "iban_fim"] as const;

export type Parametro = (typeof PARAMETROS)[number];

/** Minutos de validade aceites. A escolha dentro da gama é do KAM-086. */
export const VALIDADE_MINIMA_MIN = 1;
export const VALIDADE_MAXIMA_MIN = 60;

/**
 * Os parâmetros de um envio.
 *
 * **Nenhum é dado pessoal, e a lista é a prova.** Não há `nome`, não há
 * `loja`, não há `telefone` e não há texto livre: o critério 6 pede «sem dados
 * pessoais», e a maneira de o verificar é lê-la. O `codigo` é um `CodigoOtp` e
 * não uma `string` pela razão de `codigo.ts`.
 *
 * **Cada modelo exige os que declara e recusa os outros.** Um parâmetro que o
 * modelo não usa e que vem preenchido levanta: o código de um OTP passado a um
 * aviso não chega ao corpo, mas chegava a quem regista o pedido.
 */
export interface Parametros {
  readonly codigo?: CodigoOtp;
  readonly validade_min?: number;
  readonly motivo?: MotivoPublico;
  readonly causa?: MotivoPublico;
  readonly por_ver?: PorVer;
  /** O valor da mensalidade, em cêntimos (KAM-534): é o que a KAMBÁ cobra à loja, e não de nenhum cliente. */
  readonly valor_minor?: bigint;
  /** Uma data `AAAA-MM-DD`. O texto leva só o dia e o mês. */
  readonly data?: string;
  /** Os quatro últimos algarismos do IBAN novo da loja (KAM-616): quem lê o SMS confere a conta. Nunca o IBAN inteiro. */
  readonly iban_fim?: string;
}

/** Acima disto recusa-se: é um zero a mais, e o texto deixava de caber. */
export const VALOR_MAXIMO_MINOR = 999_999_999n;

function kwanzas(minor: bigint): string {
  const inteiros = (minor / 100n).toString().replace(/\B(?=(\d{3})+$)/g, " ");
  const centimos = minor % 100n;
  return `${inteiros}${centimos === 0n ? "" : `,${centimos.toString().padStart(2, "0")}`} Kz`;
}

/** Quantos pedidos e pagamentos esperam pelo dono (KAM-483). Só números: nunca de quem, nem o quê. */
export interface PorVer {
  readonly pedidos: number;
  readonly pagamentos: number;
}

/** Acima disto diz-se «mais de 99»: o texto não cresce com a fila. */
export const POR_VER_MAXIMO = 99;

function porVer({ pedidos, pagamentos }: PorVer): string {
  const quantos = (n: number, um: string, varios: string): string[] =>
    n === 0 ? [] : [n === 1 ? `1 ${um}` : `${n > POR_VER_MAXIMO ? `mais de ${POR_VER_MAXIMO}` : n} ${varios}`];
  return [
    ...quantos(pedidos, "pedido por ver", "pedidos por ver"),
    ...quantos(pagamentos, "pagamento por confirmar", "pagamentos por confirmar"),
  ].join(" e ");
}

/** O que um modelo declara. */
export interface Modelo {
  readonly nome: NomeDeModelo;
  readonly finalidade: Finalidade;
  /** O corpo, com marcadores `{parametro}`. ASCII — ver a nota do módulo. */
  readonly corpo: string;
  /** Os parâmetros que o corpo usa, pela ordem em que aparecem. */
  readonly parametros: readonly Parametro[];
}

/**
 * O registo.
 *
 * O corpo diz quem envia («KAMBA»), o que é («codigo de confirmacao»), quanto
 * tempo vale, e a frase que o critério 6 nomeia: «Nao partilhe este codigo.»
 * Não diz o nome do dono, nem o da loja, nem o número — nada que identifique
 * uma pessoa, porque um SMS é texto que fica no telemóvel e nos registos do
 * agregador.
 */
export const MODELOS: Readonly<Record<NomeDeModelo, Modelo>> = {
  otp_posse_telefone: {
    nome: "otp_posse_telefone",
    finalidade: "otp",
    corpo:
      "KAMBA: o seu codigo de confirmacao e {codigo}. " +
      "Valido {validade_min} min. Nao partilhe este codigo.",
    parametros: ["codigo", "validade_min"],
  },
  // KAM-616: diz o que o código faz e para que conta. Sem o fim do IBAN, o dono podia confirmar a conta que outra
  // pessoa pediu, com o painel aberto noutra mão. *Proposta*, por aprovar.
  otp_conta_bancaria: {
    nome: "otp_conta_bancaria",
    finalidade: "otp",
    corpo:
      "KAMBA: {codigo} muda a conta da sua loja para a que acaba em {iban_fim}. Valido {validade_min} min. " +
      "Se nao foi voce, nao de o codigo e fale com a KAMBA.",
    parametros: ["codigo", "iban_fim", "validade_min"],
  },
  // Os cinco avisos da fila de revisão (KAM-196). Nenhum diz o nome do dono, o
  // da loja ou um número; o motivo entra pelo código, com o texto fixo da fila.
  revisao_aprovado: {
    nome: "revisao_aprovado",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: o seu pedido de adesao foi aprovado. " +
      "Estamos a criar a sua loja. Avisamos quando puder ligar o numero do WhatsApp.",
    parametros: [],
  },
  revisao_rejeitado: {
    nome: "revisao_rejeitado",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: o seu pedido de adesao nao foi aprovado. {motivo}",
    parametros: ["motivo"],
  },
  revisao_pedir_info: {
    nome: "revisao_pedir_info",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: {motivo} Volte a pagina de registo para enviar o que falta.",
    parametros: ["motivo"],
  },
  revisao_recurso_aprovado: {
    nome: "revisao_recurso_aprovado",
    finalidade: "aviso_de_servico",
    corpo:
      // Não diz «aprovado»: o recurso aceite pode deixar o pedido à espera de
      // outro caso (ver `../revisao/avisos.ts`).
      "KAMBA: o seu recurso foi aceite. Volte a pagina de registo para ver o estado do pedido.",
    parametros: [],
  },
  revisao_recurso_mantido: {
    nome: "revisao_recurso_mantido",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: o seu recurso foi analisado e a decisao mantem-se. {causa} Esta decisao e final.",
    parametros: ["causa"],
  },
  // KAM-531: os documentos passaram, e a loja só segue com os contratos aceites.
  revisao_falta_aceitar: {
    nome: "revisao_falta_aceitar",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: os seus documentos estao certos. Falta aceitar os contratos. " +
      "Volte a pagina de registo para ver o que falta.",
    parametros: [],
  },
  // KAM-538: o que vem depois da aprovação.
  revisao_ligar_numero: {
    nome: "revisao_ligar_numero",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: a sua loja esta criada. Falta ligar o numero do WhatsApp. " +
      "Volte a pagina de registo para ver como.",
    parametros: [],
  },
  revisao_cancelado: {
    nome: "revisao_cancelado",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: o seu pedido de adesao foi cancelado e a loja nao abriu. " +
      "Para saber porque ou recomecar, fale com o seu contacto da KAMBA.",
    parametros: [],
  },
  revisao_abandonado: {
    nome: "revisao_abandonado",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: o seu pedido de adesao esteve parado demasiado tempo e ja nao segue. " +
      "Para recomecar, fale com o seu contacto da KAMBA.",
    parametros: [],
  },
  // KAM-537: três dias antes de um registo parado fechar. *Proposta*, por aprovar antes de ligar em produção.
  revisao_vai_fechar: {
    nome: "revisao_vai_fechar",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: o registo da sua loja esta parado e fecha daqui a 3 dias. " +
      "Para o continuar, volte a pagina de registo.",
    parametros: [],
  },
  // KAM-540: a suspensão de uma pessoa, e o fim dela. Dizem com quem falar, porque o dono não tem onde recorrer sozinho.
  revisao_loja_suspensa: {
    nome: "revisao_loja_suspensa",
    finalidade: "aviso_de_servico",
    corpo:
      "KAMBA: suspendemos a sua loja, e os clientes nao conseguem comprar. " +
      "Para saber porque ou pedir revisao, fale com o seu contacto da KAMBA.",
    parametros: [],
  },
  revisao_loja_reposta: {
    nome: "revisao_loja_reposta",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a suspensao da sua loja foi levantada. Os clientes ja conseguem comprar.",
    parametros: [],
  },
  // KAM-550: os três do guia de ligação do número. *Proposta*, por aprovar antes de ligar em produção.
  guia_reconectar: {
    nome: "guia_reconectar",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: o numero do WhatsApp da sua loja foi desligado. Para o ligar outra vez, volte a pagina de registo.",
    parametros: [],
  },
  guia_sincronizacao_falhou: {
    nome: "guia_sincronizacao_falhou",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a ligacao do numero do WhatsApp nao acabou a tempo. Para a repetir, volte a pagina de registo.",
    parametros: [],
  },
  guia_sincronizacao_lembrete: {
    nome: "guia_sincronizacao_lembrete",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a ligacao do numero do WhatsApp ainda nao acabou. Se precisar de ajuda, fale com o seu contacto da KAMBA.",
    parametros: [],
  },
  // Os seis avisos da escada de T&S (KAM-097): o texto fixo do motivo público,
  // sem parâmetros. O `trust.test.ts` prende cada corpo ao seu texto.
  ts_aviso: {
    nome: "ts_aviso",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: A actividade da sua loja esta em analise pela equipa KAMBA. Pode recorrer uma vez.",
    parametros: [],
  },
  ts_limitacao: {
    nome: "ts_limitacao",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: A sua loja nao pode publicar produtos novos ate nova analise. Pode recorrer uma vez.",
    parametros: [],
  },
  ts_suspensao: {
    nome: "ts_suspensao",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: A sua loja foi suspensa pela equipa KAMBA. Pode recorrer uma vez.",
    parametros: [],
  },
  ts_encerramento: {
    nome: "ts_encerramento",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: A equipa KAMBA decidiu encerrar a sua loja. Pode recorrer uma vez.",
    parametros: [],
  },
  ts_recurso_aceite: {
    nome: "ts_recurso_aceite",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: O seu recurso foi aceite e a medida foi levantada.",
    parametros: [],
  },
  ts_recurso_mantido: {
    nome: "ts_recurso_mantido",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: O seu recurso foi analisado e a medida mantem-se. Esta decisao e final.",
    parametros: [],
  },
  // O que o WhatsApp não deixou entregar ao dono (KAM-483). *Proposta*, por aprovar antes de
  // ligar em produção. Sem nome, valor nem artigo: um SMS lê-se no ecrã bloqueado.
  avisos_por_dar: {
    nome: "avisos_por_dar",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a sua loja tem {por_ver}. Escreva ola ao assistente no WhatsApp, ou veja no painel.",
    parametros: ["por_ver"],
  },
  // O mesmo com o número da loja parado (KAM-441): escrever ao assistente não resultava.
  avisos_no_painel: {
    nome: "avisos_no_painel",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a sua loja tem {por_ver}. Veja no painel da loja.",
    parametros: ["por_ver"],
  },
  // O número da loja que a Meta parou (KAM-441). *Proposta*, por aprovar antes de ligar em produção.
  numero_parado: {
    nome: "numero_parado",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: o numero de WhatsApp da sua loja deixou de funcionar. Veja o que fazer no painel da loja, na pagina Canal.",
    parametros: [],
  },
  // Ao número que o dono tem hoje, quando alguém prova outro no painel (KAM-545). *Proposta*, por aprovar.
  numero_do_dono_a_mudar: {
    nome: "numero_do_dono_a_mudar",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: pediram para mudar o numero do dono da sua loja. Pode mudar daqui a 3 dias. Se nao foi voce, cancele no painel ou fale com a KAMBA.",
    parametros: [],
  },
  // A mensalidade da loja (KAM-534). *Proposta*, por aprovar antes de ligar em produção. Sem conta nem ligação: quem paga
  // vê para onde transfere na página dele, e um SMS com um IBAN era o que um burlão mandava.
  mensalidade_pedido: {
    nome: "mensalidade_pedido",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a mensalidade da sua loja, {valor_minor}, ja se pode pagar. Tem ate {data}. Veja como no painel da loja, em Mensalidade.",
    parametros: ["valor_minor", "data"],
  },
  mensalidade_lembrete: {
    nome: "mensalidade_lembrete",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: ainda nao recebemos a mensalidade da sua loja, {valor_minor}. Pague ate {data}. Veja como no painel da loja, em Mensalidade.",
    parametros: ["valor_minor", "data"],
  },
  mensalidade_aviso: {
    nome: "mensalidade_aviso",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: sem a mensalidade de {valor_minor}, o assistente da loja deixa de responder a {data}. Veja como pagar no painel, em Mensalidade.",
    parametros: ["valor_minor", "data"],
  },
  // O número só vive na plataforma: parado o assistente, ninguém atende por telemóvel.
  mensalidade_aviso_sem_telemovel: {
    nome: "mensalidade_aviso_sem_telemovel",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: sem a mensalidade de {valor_minor}, a partir de {data} ninguem responde no WhatsApp da loja. Veja no painel, em Mensalidade.",
    parametros: ["valor_minor", "data"],
  },
  mensalidade_paragem: {
    nome: "mensalidade_paragem",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: o assistente da loja parou por falta da mensalidade de {valor_minor}. Volta quando confirmarmos o pagamento. Veja no painel.",
    parametros: ["valor_minor"],
  },
  mensalidade_valor: {
    nome: "mensalidade_valor",
    finalidade: "aviso_de_servico",
    corpo: "KAMBA: a partir de {data}, a mensalidade da sua loja e de {valor_minor}. Veja o que inclui no painel da loja, em Mensalidade.",
    parametros: ["data", "valor_minor"],
  },
};

/** Levantado quando o nome do modelo não está no registo. */
export class ModeloDesconhecidoError extends Error {
  override readonly name = "ModeloDesconhecidoError";

  constructor(nome: string) {
    super(
      `modelo de SMS desconhecido: ${JSON.stringify(nome)}; os que existem sao ` +
        NOMES_DE_MODELO.join(", "),
    );
  }
}

/**
 * Levantado quando um parâmetro não serve.
 *
 * A mensagem nomeia o parâmetro e **nunca o valor**: o `codigo` é o valor que o
 * critério 6 proíbe em logs, e uma mensagem de erro acaba num log.
 */
export class ParametroInvalidoError extends Error {
  override readonly name = "ParametroInvalidoError";
  readonly parametro: string;

  constructor(parametro: string, problema: string) {
    super(`parametro ${parametro} invalido: ${problema}`);
    this.parametro = parametro;
  }
}

/** Levantado quando o corpo rendido não cabe num segmento. */
export class CorpoLongoError extends Error {
  override readonly name = "CorpoLongoError";
  readonly caracteres: number;

  constructor(nome: string, caracteres: number) {
    super(
      `o modelo ${nome} rende ${caracteres} caracteres e o segmento GSM-7 leva ` +
        `${CARACTERES_POR_SEGMENTO}; dois segmentos sao duas tarifas e duas ` +
        "chances de um nao chegar",
    );
    this.caracteres = caracteres;
  }
}

/** Levantado quando o corpo de um modelo tem um caractere fora de ASCII. */
export class CorpoNaoAsciiError extends Error {
  override readonly name = "CorpoNaoAsciiError";

  constructor(nome: string) {
    super(
      `o corpo do modelo ${nome} tem caracteres fora de ASCII; um acento obriga ` +
        "o agregador a UCS-2, que desce de 160 para 70 caracteres por segmento",
    );
  }
}

const MARCADOR = /\{([a-z_]+)\}/g;
const SO_ASCII = /^[\x20-\x7e]*$/;

function exigirModelo(nome: string): Modelo {
  const modelo = (MODELOS as Readonly<Record<string, Modelo | undefined>>)[nome];
  if (modelo === undefined) throw new ModeloDesconhecidoError(nome);
  return modelo;
}

/** O texto de um parâmetro, validado. A mensagem de erro nunca leva o valor. */
function valorDe(parametro: Parametro, valor: unknown): string {
  switch (parametro) {
    case "codigo":
      if (!(valor instanceof CodigoOtp)) throw new ParametroInvalidoError("codigo", "nao e um CodigoOtp");
      return valor.revelar();
    case "validade_min":
      if (
        typeof valor !== "number" ||
        !Number.isInteger(valor) ||
        valor < VALIDADE_MINIMA_MIN ||
        valor > VALIDADE_MAXIMA_MIN
      ) {
        throw new ParametroInvalidoError(
          "validade_min",
          `esperava um inteiro entre ${VALIDADE_MINIMA_MIN} e ${VALIDADE_MAXIMA_MIN}`,
        );
      }
      return String(valor);
    case "por_ver": {
      const { pedidos, pagamentos } = (valor ?? {}) as Partial<PorVer>;
      const conta = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
      if (!conta(pedidos) || !conta(pagamentos) || pedidos + pagamentos === 0) {
        throw new ParametroInvalidoError("por_ver", "esperava duas contagens, e pelo menos uma acima de zero");
      }
      return porVer({ pedidos, pagamentos });
    }
    case "valor_minor":
      if (typeof valor !== "bigint" || valor <= 0n || valor > VALOR_MAXIMO_MINOR) {
        throw new ParametroInvalidoError("valor_minor", "nao e um valor de mensalidade");
      }
      return kwanzas(valor);
    case "data":
      if (typeof valor !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(valor)) {
        throw new ParametroInvalidoError("data", "nao e uma data AAAA-MM-DD");
      }
      return `${valor.slice(8, 10)}/${valor.slice(5, 7)}`;
    case "iban_fim":
      if (typeof valor !== "string" || !/^\d{4}$/.test(valor)) {
        throw new ParametroInvalidoError("iban_fim", "nao sao quatro algarismos");
      }
      return valor;
    case "motivo":
    case "causa":
      if (typeof valor !== "string" || !(MOTIVOS_PUBLICOS as readonly string[]).includes(valor)) {
        throw new ParametroInvalidoError(parametro, "nao e um motivo publico da fila de revisao");
      }
      return parametro === "motivo"
        ? TEXTO_DO_MOTIVO_PUBLICO[valor as MotivoPublico]
        : CAUSA_DO_MOTIVO_PUBLICO[valor as MotivoPublico];
  }
}

/** O texto mais longo de um mapa de motivos: o pior caso de `motivo` e `causa`. */
function maisLongo(textos: Readonly<Record<MotivoPublico, string>>): string {
  return Object.values(textos).reduce((a, b) => (b.length > a.length ? b : a), "");
}

/**
 * Valida os parâmetros e devolve o corpo pronto a enviar.
 *
 * É aqui que o código em claro entra no texto, e é o único sítio. O resultado é
 * uma `string` normal — ela **é** a carga útil que vai para o agregador — e quem
 * a recebe não a registra: o `fake.ts` guarda-a para os ensaios e um adaptador
 * entrega-a e larga-a.
 */
export function construir(nome: string, parametros: Parametros): string {
  const modelo = exigirModelo(nome);
  const p = (parametros ?? {}) as Readonly<Record<string, unknown>>;

  // Um parâmetro preenchido que o modelo não declara levanta: ver `Parametros`.
  for (const chave of Object.keys(p)) {
    if (p[chave] === undefined) continue;
    if (!(modelo.parametros as readonly string[]).includes(chave)) {
      throw new ParametroInvalidoError(chave, `o modelo ${modelo.nome} nao o usa`);
    }
  }

  const valores: Partial<Record<Parametro, string>> = {};
  for (const parametro of modelo.parametros) {
    valores[parametro] = valorDe(parametro, p[parametro]);
  }

  const corpo = modelo.corpo.replace(MARCADOR, (_inteiro, marcador: string) => {
    const valor = (valores as Readonly<Record<string, string | undefined>>)[marcador];
    if (valor === undefined) throw new ParametroInvalidoError(marcador, "nao e um parametro");
    return valor;
  });

  if (!SO_ASCII.test(corpo)) throw new CorpoNaoAsciiError(modelo.nome);
  if (corpo.length > CARACTERES_POR_SEGMENTO) {
    throw new CorpoLongoError(modelo.nome, corpo.length);
  }
  return corpo;
}

/**
 * O comprimento do pior caso de um modelo, em caracteres.
 *
 * O pior caso é cada parâmetro no seu valor mais longo admitido: oito
 * algarismos de código, dois de validade e o mais longo dos textos fixos de
 * motivo e de causa. É isto que um ensaio corre sobre
 * **todos** os modelos do registo — um modelo que caiba com seis algarismos e
 * não caiba com oito parte-se em dois segmentos no dia em que o KAM-086 subir o
 * comprimento do código, e parte-se em produção.
 */
export function comprimentoNoPiorCaso(nome: string): number {
  const modelo = exigirModelo(nome);
  const piores: Readonly<Record<Parametro, string>> = {
    codigo: "9".repeat(8),
    validade_min: String(VALIDADE_MAXIMA_MIN),
    motivo: maisLongo(TEXTO_DO_MOTIVO_PUBLICO),
    causa: maisLongo(CAUSA_DO_MOTIVO_PUBLICO),
    por_ver: porVer({ pedidos: POR_VER_MAXIMO + 1, pagamentos: POR_VER_MAXIMO + 1 }),
    valor_minor: kwanzas(VALOR_MAXIMO_MINOR),
    data: "31/12",
    iban_fim: "9999",
  };
  return modelo.corpo.replace(MARCADOR, (inteiro, marcador: string) => {
    const valor = (piores as Readonly<Record<string, string | undefined>>)[marcador];
    return valor ?? inteiro;
  }).length;
}

/** Os marcadores que o corpo de um modelo usa, pela ordem em que aparecem. */
export function marcadoresDoModelo(nome: string): readonly string[] {
  const modelo = exigirModelo(nome);
  return [...modelo.corpo.matchAll(MARCADOR)].map((m) => m[1] ?? "");
}
