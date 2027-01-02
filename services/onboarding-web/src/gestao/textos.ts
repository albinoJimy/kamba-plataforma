/**
 * Cada caso da página dos gestores, em palavras de quem decide e não de quem programa (KAM-651, `docs/gestao.md` §4).
 *
 * Os textos são desta página, com acentos; os da consola (`infra/modules/host-base/kamba_breakglass.py`) ficam como estão.
 * O `tests/gestao.test.ts` lê as espécies, as anomalias, as causas e os comandos da consola, e falha se faltar aqui um ou se
 * houver um a mais. Uma espécie que a base traga e esta página não conheça mostra-se na mesma, e manda tratá-la na consola.
 *
 * **A segunda pessoa não lê aqui a prova da primeira**: só que há uma, e quem. Quem a lê tende a repeti-la.
 */

import { createHash } from "node:crypto";

const DE_PAGAMENTOS = ["casos", "retidos", "paradas", "anomalias", "limitacoes", "nomes", "por-nascer", "mensalidades"] as const;
/** As listas de casos que a página lê, as da `gestao_leitura_abrir` (revisões `0224`, `0232` e `0233`). */
export const LISTAS = [...DE_PAGAMENTOS, "documentos"] as const;
export type Lista = (typeof LISTAS)[number];
/** Os custos lêem-se e não têm casos: só a página deles os pede (KAM-657). */
export type Leitura = Lista | "custos";

/** Os perfis da consola que têm alguma destas listas. Quem só tem nomes só vê nomes. Os dois juntos pedem ordem do fundador, e por
 * isso são um perfil com nome próprio: lê-se na lista de pessoas, e o `pagina-dos-gestores.sh` exige a ordem (KAM-656). */
export const LISTAS_DO_PERFIL = {
  pagamentos: DE_PAGAMENTOS, nomes: ["nomes"], documentos: ["documentos"], "pagamentos+documentos": LISTAS,
} as const satisfies Record<string, readonly Lista[]>;
export type Perfil = keyof typeof LISTAS_DO_PERFIL;

export const NOME_DA_LISTA: Record<Lista, string> = {
  casos: "Casos das lojas",
  retidos: "Pagamentos retidos",
  paradas: "Confirmações paradas",
  anomalias: "Pagamentos estranhos",
  limitacoes: "Lojas a limitar, ou não",
  nomes: "Nomes de produtos",
  "por-nascer": "Lojas que pararam antes de abrir",
  mensalidades: "Mensalidades por confirmar",
  documentos: "Registos por decidir",
};

/** Os documentos que se pedem a uma loja nova, com os códigos da base. */
export const DOCUMENTOS = {
  nif: "Cartão ou declaração do NIF", alvara: "Alvará ou licença comercial", bi: "Bilhete de identidade", banco: "Prova da conta bancária",
} as const;
export type Documento = keyof typeof DOCUMENTOS;

/** Como se prova de quem é um número antes de o deixar confirmar outra vez. São as três da base. */
export const PROVAS = {
  presencial: "Vi a pessoa",
  documento: "Vi um papel da operadora que diz de quem é o número",
  chamada: "Liguei para outro telefone que a KAMBÁ já tinha",
} as const;
export type Prova = keyof typeof PROVAS;

/** Uma resposta possível. O `comando` é o da consola, e é por ele que as da página se conhecem (`./decisoes.ts`). */
export interface Resposta {
  readonly comando: string;
  readonly nome: string;
  readonly efeito: string;
  readonly quem: string;
  /** É sobre a loja, e não sobre o caso: a consola pede o id dela. */
  readonly daLoja?: true;
}

export interface Explicacao {
  readonly titulo: string;
  readonly que: string;
  /** O que acontece se ninguém decidir. Vazio quando não há nada a decidir. */
  readonly espera: string;
  readonly antes: readonly string[];
  readonly respostas: readonly Resposta[];
  /** O que fazer quando não há resposta nenhuma. */
  readonly semResposta?: string;
}

export interface Caso extends Explicacao {
  readonly id: string;
  readonly lista: Lista;
  readonly loja: string;
  readonly lojaId: string;
  /** Há quanto tempo, e -1 quando a base não o sabe. */
  readonly segundos: number;
  readonly urgente: boolean;
  /** Porque não conta como à espera de alguém. Vazio quando conta: uma avaria depois da resposta também espera. */
  readonly nota: "" | "já respondido" | "nada a responder" | "já aprovou, falta outra pessoa" | "já decidido" | "espera pelo dono" | "tem de ser outra pessoa";
  readonly factos: readonly Facto[];
  /** Quem deu a primeira das duas aprovações. Vazio quando ainda não há nenhuma. */
  readonly primeira: string;
  /** O resumo do que se leu na linha, feito pela base. Assina-se com a resposta: se mudar, a resposta não conta (KAM-654). */
  readonly vista: string;
  readonly valorMinor: number | null;
  readonly moeda: string | null;
  /** Os documentos que se podem abrir, só nos registos (KAM-656). */
  readonly documentos: readonly { readonly id: string; readonly nome: string; readonly quando: string }[];
}

export type Facto = readonly [nome: string, valor: string];
export type Linha = Readonly<Record<string, unknown>>;

const UMA = "Decide uma pessoa.";
const DUAS = "Precisa de duas pessoas.";
const NAO_QUEM_LIMITOU = `${UMA} Não pode ser quem limitou a loja.`;
const DIGA_LHO = "O aviso ao dono pode não sair: diga-lho também.";
/** A que acautela o dinheiro já, sem esperar por ninguém. Pára a loja inteira; uma pessoa só pára-se na consola. */
const PARAR: Resposta = {
  comando: "parar", nome: "Parar as confirmações da loja", quem: UMA, daLoja: true,
  efeito: "Se desconfia de quem confirma. Ninguém nesta loja confirma transferências nem dinheiro até duas pessoas retomarem. O que está aberto espera, e não expira. O Multicaixa Express continua. O caso fica na lista.",
};
const NA_LISTA = "para o número dele na lista de contactos da KAMBÁ";
const LIGAR_AO_DONO =
  `Ligue ao dono, ${NA_LISTA}. ` +
  "Nunca pelo WhatsApp da loja, que pode estar em mãos erradas. " +
  "O número não aparece aqui.";

const DA_CONTA = {
  espera: "A loja continua a vender, e quem paga por transferência manda o dinheiro para a conta nova. Nada se suspende sozinho.",
  antes: [
    LIGAR_AO_DONO,
    "Pergunte-lhe se mudou a conta ou o NIF, quando, e para que banco. Não lhe diga o que está aqui: quem o tem de dizer é ele.",
    "Peça-lhe os quatro últimos algarismos do IBAN onde recebe, e do NIF. Compare com os de agora.",
  ],
  respostas: [
    { comando: "suspender-loja", nome: "Suspender a loja", quem: UMA,
      efeito: "Se ele não mudou nada, ou se se engana na conta. Se não atende, e ninguém provou que foi ele, insista até fazer 1 hora desde a mudança, e então suspenda. Sem o número dele na lista, é como se não atendesse. Se ele a provou com o código, tem até ao prazo. Em minutos, os clientes deixam de poder comprar. Só outra pessoa a levanta. O aviso ao dono pode não sair: diga-lho também, sem a razão." },
    { comando: "nao-suspender", nome: "Aceitar a mudança", quem: UMA,
      efeito: "Se ele disse a conta certa. A loja fica como está, e aceitam-se todas as mudanças que vê aqui." },
  ],
} as const;

/** As espécies da `v_casos_por_ver`. As chaves são as do `CASOS` da consola. */
export const ESPECIES: Readonly<Record<string, Explicacao>> = {
  conta_por_confirmar: {
    titulo: "Mudou a conta que recebe o dinheiro, e não se sabe quem a mudou",
    que: "A conta bancária desta loja, ou o NIF dela, mudou. Nada prova que foi o dono. Pode ser uma mudança normal, ou alguém que lhe roubou o telefone.",
    ...DA_CONTA,
  },
  conta_confirmada: {
    titulo: "Mudou a conta que recebe o dinheiro, e o dono confirmou-a",
    que: "A conta bancária desta loja mudou, e foi confirmada com um código enviado ao dono. O telefone dele não tinha mudado nos 30 dias antes.",
    ...DA_CONTA,
  },
  numero_divergente: {
    titulo: "O dono ligou um número de WhatsApp diferente do que tinha confirmado",
    que: "No registo confirmou um número e ligou outro. Ficou preso até alguém ver se foi engano.",
    espera: "O dono não consegue avançar, e a loja não abre.",
    antes: [LIGAR_AO_DONO, "Pergunte-lhe que número quer na loja, e de quem é o que ligou."],
    respostas: [
      { comando: "soltar-numero", nome: "Soltar o número", quem: UMA,
        efeito: "Se foi engano. O número errado desliga-se, e ele volta a poder ligar o certo." },
      { comando: "manter-numero", nome: "Manter preso", quem: UMA,
        efeito: "Se não sabe de quem é, ou se é esse que ele quer. Neste segundo caso peça ajuda a quem trata do servidor, porque soltá-lo não chega. Pode soltar-se depois. Ninguém avisa o dono: diga-lho." },
    ],
  },
  numero_preso: {
    titulo: "O número trocado continua preso",
    que: "Alguém decidiu mantê-lo preso.",
    espera: "A loja não abre com este número.",
    antes: ["Confirme com o dono que o engano já se resolveu."],
    respostas: [{ comando: "soltar-numero", nome: "Soltar o número", quem: UMA, efeito: "Ele volta a poder ligar o certo." }],
  },
  teste_falhado: {
    titulo: "O teste da loja falhou três vezes",
    que: "Antes de abrir, o dono experimenta a loja pelo telefone dele. Tentou três vezes, e não passou.",
    espera: "A loja não abre. O dono pode repetir o teste sem si, e nenhum cliente fica prejudicado.",
    antes: [`Ligue ao dono, ${NA_LISTA}, e veja com ele o que falhou.`, "Se ele fez tudo bem, passe o caso a quem trata do servidor."],
    respostas: [{ comando: "visto", nome: "Marcar como visto", quem: UMA, efeito: "O caso sai da lista. Nada muda na loja." }],
  },
  loja_suspensa: {
    titulo: "A loja está suspensa por decisão de uma pessoa",
    que: "Alguém da KAMBÁ suspendeu esta loja.",
    espera: "Os clientes continuam sem poder comprar.",
    antes: ["Confirme com o dono que o problema se resolveu. Ligue para o número dele na lista de contactos da KAMBÁ."],
    respostas: [{ comando: "levantar-suspensao", nome: "Levantar a suspensão", quem: "Tem de ser outra pessoa, e não quem suspendeu.",
      efeito: "Em minutos, a loja volta a vender, se nada mais a parar." }],
  },
  nao_recebeu: {
    titulo: "Um cliente diz que não recebeu o que encomendou",
    que: "A loja deu a encomenda por entregue, e o cliente respondeu que não a recebeu. Pode ser engano, atraso ou burla.",
    espera: "Se a loja tiver o limite do que está por entregar ligado, o valor conta nele. Com duas pessoas a dizê-lo, ela só vende a quem paga ao receber.",
    antes: [
      LIGAR_AO_DONO,
      "Pergunte-lhe quem entregou, quando, a quem, e que prova tem: uma assinatura, uma fotografia, a mensagem do estafeta.",
      "Peça-lhe que fale com o cliente. Se o cliente responder à loja que recebeu, o caso sai daqui sozinho.",
    ],
    respostas: [
      { comando: "loja-entregou", nome: "A loja entregou", quem: UMA,
        efeito: "Se há prova da entrega. O valor deixa de contar, e a loja volta a receber antes, se só isto a parava. Ninguém avisa o cliente." },
      { comando: "nao-entregou", nome: "Não há prova da entrega", quem: UMA,
        efeito: "O valor conta até a loja devolver o dinheiro, e não se desfaz. Diga ao dono que o devolva no painel, nessa encomenda." },
    ],
  },
  por_aplicar: {
    titulo: "A resposta já foi dada, e ainda não chegou à loja",
    que: "Alguém respondeu há mais de uma hora, e o sistema ainda não aplicou a resposta.",
    espera: "", antes: [], respostas: [],
    semResposta: "Avise quem trata do servidor. É uma avaria, e não uma decisão sua.",
  },
  continua_parada: {
    titulo: "A suspensão foi levantada, e a loja continua parada",
    que: "Já estava restrita antes de a suspenderem, e por isso não voltou sozinha.",
    espera: "", antes: [], respostas: [],
    semResposta: "Passe o caso a quem trata do servidor, com a referência que está aqui em baixo.",
  },
  adormecido: {
    titulo: "Não há nada a responder",
    que: "Era o nome de um produto que já mudou, ou uma loja que já está limitada.",
    espera: "", antes: [], respostas: [],
    semResposta: "Não precisa de fazer nada. Se voltar a ser preciso, aparece na lista certa.",
  },
  outro: {
    titulo: "Um caso que esta página ainda não sabe explicar",
    que: "O sistema pediu que uma pessoa o visse, e esta página não conhece este tipo.",
    espera: "", antes: [], respostas: [],
    semResposta: "Não decida por esta página. Passe-o a quem trata do servidor, com a referência que está aqui em baixo.",
  },
};

export const CAUSAS_DO_TESTE: Readonly<Record<string, string>> = {
  sem_inbound: "a mensagem de teste não chegou",
  sem_resposta: "o assistente não respondeu",
  sem_entrega: "a resposta não chegou ao telefone",
  sem_consentimento: "o aviso de consentimento não foi aceite",
};

const REGISTO_MEXIDO = [
  "Não corrija nada. O que está errado é a prova.",
  "Avise já o fundador e quem trata do servidor. Se ninguém souber a causa, parem as confirmações desta loja.",
  "Comparem com o extracto da loja, ou com o prestador, quanto entrou de facto.",
];

/** Cada anomalia, e o que ver nela: o `docs/runbooks/anomalia-de-pagamento.md` §2, sem comandos. */
export const ANOMALIAS: Readonly<Record<string, { readonly titulo: string; readonly antes: readonly string[] }>> = {
  cadeia_partida: { titulo: "O registo deste pagamento foi alterado", antes: REGISTO_MEXIDO },
  elo_desaparecido: { titulo: "Falta uma linha que ontem estava no registo deste pagamento", antes: REGISTO_MEXIDO },
  projeccao_divergente: { titulo: "O estado da cobrança não bate com o registo dela", antes: REGISTO_MEXIDO },
  pagamento_divergente_repetido: {
    titulo: "Três ou mais pagamentos com o valor errado, na mesma conta e numa hora",
    antes: ["O valor pode ter mudado depois de o cliente receber a referência, ou alguém experimenta. Veja com a loja que pedidos são."],
  },
  hmac_invalido_em_massa: {
    titulo: "Dez ou mais avisos de pagamento falsos na conta desta loja, numa hora",
    antes: ["Alguém pode estar a fingir pagamentos, ou a ligação ao prestador mudou de um lado só. Peça a quem trata do servidor que o confirme com o prestador."],
  },
  pagamento_orfao: {
    titulo: "Dinheiro recebido que não fecha nenhuma cobrança",
    antes: ["O cliente pode ter pago tarde, ou com a referência errada. Pergunte à loja de que pedido é."],
  },
  pagamento_duplicado: {
    titulo: "Segundo pagamento de uma cobrança já paga",
    antes: ["O cliente pagou duas vezes. Confirme com a loja que lhe devolve um dos pagamentos."],
  },
  auto_compra: {
    titulo: "Quem comprou é quem confirma pagamentos nesta loja",
    antes: ["Uma compra destas costuma ser o dono a experimentar a loja. Se forem muitas, fale com ele: podem ser vendas inventadas."],
  },
  desvio_de_confirmacoes_manuais: {
    titulo: "Uma pessoa confirmou muito mais pagamentos do que as outras, esta semana",
    antes: ["Pode ter sido uma semana forte. Peça à loja dois ou três movimentos do extracto, e confira-os."],
  },
  cod_sem_pagamento_repetido: {
    titulo: "O mesmo cliente deixou três ou mais entregas por pagar, em 30 dias",
    antes: ["Avise a loja, para decidir se volta a entregar sem receber primeiro."],
  },
};

const SINAIS: Readonly<Record<string, string>> = {
  nao_entrega: "vendas pagas que não deu por entregues",
  confirmacao_suspeita: "pagamentos confirmados com um padrão estranho",
  mudanca_de_conta: "mudanças de conta ou NIF por confirmar",
  mudanca_de_conta_confirmada: "mudanças de conta confirmadas pelo dono",
  auto_compra: "compras a si própria",
  burla_provavel: "burlas prováveis",
  queixa_recorrente: "queixas repetidas",
};

const PASSOS: Readonly<Record<string, string>> = {
  tenant_e_caso: "criar a loja na nossa base",
  chave_llm: "criar a chave do assistente",
  conta_atendimento: "criar a conta de atendimento",
  entitlements: "escrever os limites do plano",
};

const METODOS: Readonly<Record<string, string>> = { manual: "transferência", cod: "dinheiro" };

const RAZOES: Readonly<Record<string, string>> = {
  limite_diario: "a loja passou o valor que pode confirmar num dia",
  limite_por_contacto: "este cliente passou o valor que pode pagar num dia nesta loja",
};

export const texto = (v: unknown): string => (v === null || v === undefined ? "" : String(v));
export const numero = (v: unknown): number => (Number.isFinite(Number(v)) ? Number(v) : 0);
const objecto = (v: unknown): Linha => (typeof v === "object" && v !== null ? (v as Linha) : {});
export const lista = (v: unknown): readonly Linha[] => (Array.isArray(v) ? (v as Linha[]) : []);
/** Uma chave que venha da base, e só se for nossa: `constructor` não é uma espécie. */
const de = <T>(mapa: Readonly<Record<string, T>>, chave: unknown): T | undefined =>
  Object.hasOwn(mapa, texto(chave)) ? mapa[texto(chave)] : undefined;

/** Kwanzas de uma unidade menor inteira. Sem vírgula flutuante: parte-se o inteiro. */
export function dinheiro(minor: unknown, moeda: unknown = "AOA"): string {
  const n = BigInt(texto(minor) || "0");
  const resto = n % 100n;
  const inteiro = (n / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  return `${inteiro}${resto === 0n ? "" : `,${resto.toString().padStart(2, "0")}`} ${texto(moeda) === "AOA" ? "Kz" : texto(moeda)}`;
}

const plural = (n: number, um: string, muitos: string): string => `${n} ${n === 1 ? um : muitos}`;

export function idade(segundos: number): string {
  if (segundos < 3600) return `há ${plural(Math.max(1, Math.floor(segundos / 60)), "minuto", "minutos")}`;
  if (segundos < 86_400) return `há ${plural(Math.floor(segundos / 3600), "hora", "horas")}`;
  return `há ${plural(Math.floor(segundos / 86_400), "dia", "dias")}`;
}

const RELOGIO = new Intl.DateTimeFormat("pt-PT", {
  timeZone: "Africa/Luanda", day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
});
export const dia = (instante: unknown): string => {
  const d = new Date(texto(instante));
  return Number.isNaN(d.getTime()) ? "sem data" : RELOGIO.format(d);
};

/** Só o nome e a hora: o motivo e a prova da primeira pessoa não chegam da base (revisão `0230`), e aqui cortam-se outra vez. */
function jaAprovou(l: Linha): { primeira: string; factos: readonly Facto[] } {
  const v = l["aprovou"];
  const primeira = texto(Array.isArray(v) ? v[0] : v).split(" (")[0] ?? "";
  const quando = l["aprovou_em"] ? `, a ${dia(l["aprovou_em"])}` : "";
  return { primeira, factos: primeira === "" ? [] : [["Já aprovou", `${primeira}${quando}. Falta outra pessoa, que verifica por si`]] };
}

const DECIDIDOS: Readonly<Record<string, readonly [titulo: string, que: string]>> = {
  libertado: ["Pagamento libertado", "Duas pessoas da KAMBÁ libertaram este pagamento."],
  recusado: ["Pagamento recusado", "Uma pessoa da KAMBÁ recusou este pagamento."],
  retomada: ["Confirmações retomadas", "Duas pessoas da KAMBÁ deixaram que se volte a confirmar pagamentos."],
};
/** O que já se decidiu fica uns dias à vista, para quem deu a primeira aprovação saber se houve segunda. */
function jaDecidido(l: Linha, nome: Lista): Caso {
  const [titulo, que] = de(DECIDIDOS, l["como"]) ?? ["Já decidido", "Este caso já se decidiu."];
  return { ...base(l, nome), titulo, que, nota: "já decidido", factos: [["Quem decidiu", lista(l["quem"]).map(texto).join(" e ")]],
    espera: "", antes: [], respostas: [], semResposta: "Nada. Fica aqui sete dias, só para se saber como acabou." };
}

/** O nome do banco escreveu-o a loja: entre aspas e curto, para não passar por uma frase desta página. */
const conta = (banco: unknown, fim: unknown): string => `«${texto(banco).slice(0, 25)}», acaba em ${texto(fim)}`;

function agoraRecebe(agora: Linha): string {
  const onde = agora["fim"] ? conta(agora["banco"], agora["fim"]) : Object.keys(agora).length === 0 ? "não há conta escrita no painel" : "não há IBAN escrito no painel";
  return onde + (agora["instrucoes"] === true ? dasInstrucoes(agora) : "");
}

/** O texto livre com que a loja diz aos clientes para onde pagar: pode trazer nomes, e daqui só saem os fins dos números (KAM-688). */
function dasInstrucoes(agora: Linha): string {
  // Com IBAN, a mensagem ao cliente faz-se só dele: perguntar por um texto antigo suspendia uma loja honesta.
  if (agora["fim"]) return ". Há também instruções escritas à mão, que os clientes não recebem enquanto houver IBAN";
  const ha = ". Os clientes recebem instruções de pagamento escritas à mão";
  if (!Array.isArray(agora["fins"])) return `${ha}. Não se conseguiram ler os números: peça ao dono que lhe diga o que lá está escrito`;
  const fins = agora["fins"].map(texto);
  if (fins.length === 0) return `${ha}, sem número que se reconheça: peça ao dono que lhe diga o que lá está escrito`;
  return `${ha}, com ${fins.length === 1 ? "um número que acaba" : "números que acabam"} em ${fins.join(", ")}. ` +
    "Peça ao dono os quatro últimos de cada número que lá pôs, e compare";
}

/** O que a KAMBÁ respondeu da última vez que a conta desta loja mudou. */
function respostaAnterior(r: Linha): string {
  if (Object.keys(r).length === 0) return "nenhuma";
  const qual = r["instancia"] === "recurso" ? "levantar a suspensão" : r["decisao"] === "rejeitar" ? "suspender" : "aceitar a mudança";
  return `${qual}, a ${dia(r["em"])}`;
}

function mudanca(m: Linha): string {
  let que: string;
  if (m["com_codigo"] === true) {
    que = m["antes"] ? `de ${conta(m["banco_antes"], m["antes"])}, para ` : "passou a receber em ";
    que += conta(m["banco"], m["depois"]);
    if (m["titular_mudou"] === true) que += ". O titular também mudou";
  } else {
    que = m["fonte"] === "nif" ? "mudou o NIF da loja" : m["fonte"] === "conta" ? "mudou a conta" : "mudou a conta ou o NIF";
  }
  const quem =
    m["confirmada"] === true ? "Confirmada com o código do dono"
    : m["com_codigo"] !== true ? "Sem código do dono: não se sabe quem a fez"
    : m["dono_novo"] === true ? "Deram o código do dono, mas o telefone dele tinha mudado há menos de 30 dias"
    : "Deram o código do dono, mas o telefone dele tinha mudado há pouco, ou mudou com ela outra coisa da conta";
  return `${dia(m["em"])}: ${que}. ${quem}`;
}

const base = (l: Linha, nome: Lista) => ({
  id: texto(l["id"]), lista: nome, loja: texto(l["nome"]), lojaId: texto(l["loja"]), segundos: l["segundos"] === null ? -1 : numero(l["segundos"]),
  urgente: false, nota: "" as const, primeira: "", vista: texto(l["vista"]),
  valorMinor: typeof l["valor_minor"] === "number" ? l["valor_minor"] : null, moeda: l["moeda"] ? texto(l["moeda"]) : null,
  documentos: [],
});

const DA_CONTA_MUDADA = ["conta_por_confirmar", "conta_confirmada"];
const NOTAS: Readonly<Record<string, Caso["nota"]>> = { numero_preso: "já respondido", loja_suspensa: "já respondido", adormecido: "nada a responder" };

/** As mudanças da conta da mesma loja lêem-se num só caso, e respondem-se juntas (KAM-650). */
function daConta(juntas: readonly Linha[], suspensa: boolean): Caso {
  const ordem = [...juntas].sort(
    (a, b) => Number(a["especie"] !== "conta_por_confirmar") - Number(b["especie"] !== "conta_por_confirmar") || numero(b["segundos"]) - numero(a["segundos"]));
  const principal = ordem[0] as Linha;
  const grave = principal["especie"] === "conta_por_confirmar";
  const contas = ordem.map((l) => objecto(l["conta"]));
  const mudancas = contas.flatMap((c) => lista(c["mudancas"])).sort((a, b) => Date.parse(texto(b["em"])) - Date.parse(texto(a["em"])));
  const detalhe = contas.find((c) => "por_pagar" in c);
  // Suspensa, ou já mandada suspender e a chegar à loja dentro de minutos.
  const mandada = texto(detalhe?.["a_suspender"]);
  const parada = suspensa || mandada !== "";
  // Cada caso conta desde a primeira mudança dele: a contagem mais larga é a do mais antigo.
  const pagas = contas.map((c) => objecto(c["pagas"])).sort((a, b) => numero(b["n"]) - numero(a["n"]))[0] ?? {};
  const porPagar = objecto(detalhe?.["por_pagar"]);
  const prazos = ordem.map((l) => texto(l["prazo"])).filter((p) => p !== "").sort((a, b) => Date.parse(a) - Date.parse(b));
  const ficha = ESPECIES[texto(principal["especie"])] as Explicacao;
  return {
    ...ficha,
    ...base(principal, "casos"),
    respostas: [...ficha.respostas, PARAR],
    urgente: grave && !parada,
    ...(parada
      ? {
          espera: suspensa
            ? "A loja já está suspensa, e os clientes não podem comprar."
            : `Alguém já mandou suspender esta loja, a ${dia(mandada)}. Chega-lhe dentro de minutos.`,
          respostas: [{ comando: "nao-suspender", nome: "Aceitar a mudança", quem: UMA,
            efeito: "Depois de falar com o dono. A loja continua suspensa: levanta-se à parte, e por outra pessoa." }, PARAR],
        }
      : {}),
    factos: [
      ...mudancas.map((m, i): [string, string] => [i === 0 ? "A última mudança" : "Antes dessa", mudanca(m)]),
      ...(detalhe === undefined ? [] : [
        ["Recebe agora em", agoraRecebe(objecto(detalhe["agora"]))] as [string, string],
        ...(detalhe["nif"] ? [["NIF de agora", `acaba em ${texto(detalhe["nif"])}`] as [string, string]] : []),
        ["Pago por transferência desde a primeira mudança", `${plural(numero(pagas["n"]), "encomenda", "encomendas")}, ${dinheiro(pagas["minor"])}`] as [string, string],
        ["Por pagar agora", `${plural(numero(porPagar["n"]), "encomenda", "encomendas")}, ${dinheiro(porPagar["minor"])}`] as [string, string],
        ["Última resposta da KAMBÁ a uma mudança da conta desta loja", respostaAnterior(objecto(detalhe["resposta"]))] as [string, string],
      ]),
      ...(prazos.length > 0 ? [["Responder até", dia(prazos[0])] as [string, string]] : []),
    ],
  };
}

/** O que a loja já fez ao dinheiro de uma encomenda que o cliente diz que não recebeu. */
const DEVOLUCAO: Readonly<Record<string, string>> = {
  reembolso_pendente: "A loja já disse que devolve o dinheiro, e ainda não registou que o fez.",
  reembolsada: "A loja registou que já devolveu o dinheiro. Ao responder «Não há prova da entrega», o caso fecha.",
};

/** A encomenda que o cliente diz que não recebeu, e o que a loja tem por entregar (KAM-676). */
function daEntrega(e: Linha): [string, string][] {
  const loja = objecto(e["loja"]);
  const limite = loja["limite"] === null || loja["limite"] === undefined ? "" : `, de um limite de ${dinheiro(loja["limite"])}`;
  return [
    ["Encomenda", `${texto(e["numero"])}, de ${dinheiro(e["minor"])}`],
    ...(de(DEVOLUCAO, texto(e["estado"])) === undefined ? [] : [["Devolução", de(DEVOLUCAO, texto(e["estado"]))] as [string, string]]),
    ["Paga", dia(e["paga_em"])], ["Dada por entregue", dia(e["entregue_em"])], ["O cliente disse que não", dia(e["respondeu_em"])],
    ["A loja tem por entregar", `${dinheiro(loja["preso"] ?? 0)}${limite}${limite !== "" && loja["parada"] === true ? ". Já só vende a quem paga ao receber" : ""}`],
  ];
}

function dosCasos(linhas: readonly Linha[]): Caso[] {
  const suspensas = new Set(linhas.filter((l) => l["especie"] === "loja_suspensa").map((l) => texto(l["loja"])));
  const porLoja = new Map<string, Linha[]>();
  for (const l of linhas) {
    if (DA_CONTA_MUDADA.includes(texto(l["especie"]))) porLoja.set(texto(l["loja"]), [...(porLoja.get(texto(l["loja"])) ?? []), l]);
  }
  const outros = linhas.filter((l) => !DA_CONTA_MUDADA.includes(texto(l["especie"]))).map((l): Caso => {
    const especie = texto(l["especie"]);
    const ficha = de(ESPECIES, especie);
    const causa = texto(l["causa"]);
    const facto: [string, string][] =
      especie === "teste_falhado" ? [["Falhou porque", de(CAUSAS_DO_TESTE, causa) ?? causa]]
      : ficha === undefined || especie === "outro" ? [["Tipo", `${texto(l["tipo"])} (${especie})`], ["Causa", causa]]
      : especie === "nao_recebeu" ? daEntrega(objecto(l["entrega"]))
      : ["loja_suspensa", "por_aplicar", "continua_parada"].includes(especie) && causa !== "" ? [["O que ficou escrito", causa]]
      : [];
    return { ...(ficha ?? (ESPECIES["outro"] as Explicacao)), ...base(l, "casos"), // Uma suspensão que não chegou à loja deixa-a a vender.
      urgente: especie === "por_aplicar", nota: de(NOTAS, especie) ?? "", factos: facto };
  });
  return [...[...porLoja].map(([loja, juntas]) => daConta(juntas, suspensas.has(loja))), ...outros];
}

/** As marcas do KYC, e o que comparar em cada uma: o `docs/runbooks/registo-por-decidir.md` §2. */
export const MARCAS: Readonly<Record<string, readonly [dito: string, comparar: string]>> = {
  nif_divergente: ["o NIF do documento não é o do registo", "O NIF do registo não se mostra aqui. Veja se o documento é desta empresa: pode ter sido engano a escrever. Se for de outra, recuse."],
  alvara_expirado: ["o alvará passou do prazo", "Veja a data de validade do alvará."],
  imagem_reutilizada: ["a mesma imagem já apareceu noutro registo", "Veja se o documento é mesmo desta pessoa. Dois bilhetes de identidade parecidos também dão este aviso."],
  software_de_edicao: ["o ficheiro passou por um editor de imagens", "Procure letras, números ou fotografias que não batam com o resto do documento."],
  iban_invalido: ["o IBAN não é válido", "Veja a conta e o titular na prova da conta."],
  nome_titular_divergente: ["o nome do titular não é o mesmo em todos", "Compare os nomes nos quatro documentos."],
  actividade_incoerente: ["a actividade do alvará não bate com a categoria da loja", "Compare a actividade do alvará com a categoria da loja."],
  confianca_baixa: ["leu-se mal", "Veja se consegue ler. Costuma ser a fotografia, e não o dono."],
  ilegivel: ["não se conseguiu ler", "Veja se consegue ler. Se não, peça outro: costuma ser a fotografia, e não o dono."],
  visao_recusada: ["o sistema não o pôde ler sozinho", "Leia os quatro documentos. Ninguém os leu antes de si."],
  fonte_divergente: ["a entidade oficial tem outro nome para este número", "Compare o nome do documento com o da entidade. Se for de outra pessoa ou empresa, recuse."],
  fonte_sem_registo: ["a entidade oficial não conhece este número", "Veja se o número se leu bem. Se estiver certo, o documento pode ser falso."],
  fonte_inactivo: ["a entidade oficial diz que está suspenso ou já não vale", "O documento pode ser verdadeiro. O dono tem de o regularizar com a entidade."],
  fonte_indisponivel: ["a entidade oficial não respondeu", "Ninguém confirmou o documento com a entidade. Confirme-o à mão antes de decidir."],
  orcamento_excedido: ["o sistema não o acabou de ler", "Leia os quatro documentos. O sistema pode não os ter lido todos."],
};
const marcasDe = (v: unknown): readonly string[] => (Array.isArray(v) ? v.map(texto) : []);
const marcaDita = (m: string): string => de(MARCAS, m)?.[0] ?? m;

/** O que a base guardou foi `marcas=a,b;score=40`, ou `regras=x,y;origem=z`. */
function razoesDoRegisto(razoes: string): { readonly marcas: readonly string[]; readonly regras: string } {
  const campo = (nome: string): string => razoes.split(";").find((p) => p.startsWith(`${nome}=`))?.slice(nome.length + 1) ?? "";
  return { marcas: campo("marcas").split(",").filter((m) => m !== ""), regras: campo("regras") };
}

/** O `revisor_id` da base: o resumo do código da pessoa. Serve para ela se reconhecer, e não para se saber quem é outra. */
export const revisorDe = (pessoa: string): string =>
  createHash("md5").update(`pessoa:${pessoa}`).digest("hex").replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, "$1-$2-$3-$4-$5");

const DOS_REGISTOS: Readonly<Record<string, readonly [titulo: string, que: string]>> = {
  kyc: ["Há dúvidas nos documentos de uma loja nova", "O dono mandou os documentos, e o sistema não conseguiu decidir sozinho."],
  categoria: ["Pode abrir-se uma loja desta categoria?", "O sistema ficou na dúvida se a categoria que o dono escolheu cabe nas regras da KAMBÁ."],
  duplicado: ["Esta loja nova parece já estar registada", "O sistema encontrou outro registo parecido com este."],
};

/** Um registo à espera de uma pessoa (KAM-656). Dos documentos vê-se aqui só quais há: abrem-se à parte, com a chave. */
function doRegisto(l: Linha, pessoa: string): Caso {
  const [titulo, que] = de(DOS_REGISTOS, l["tipo"]) ?? ["Um registo à espera de uma pessoa", "O sistema pediu que uma pessoa o visse."];
  const recurso = l["recurso"] === true, duas = l["duas_pessoas"] === true, eu = revisorDe(pessoa);
  const { marcas, regras } = razoesDoRegisto(texto(l["razoes"]));
  // O dono pode ter mandado outro do mesmo tipo, e o anterior fica: diz-se qual é qual.
  const documentos = lista(l["documentos"]).map((d, _, todos) => {
    const nome = de(DOCUMENTOS, d["tipo"]) ?? texto(d["tipo"]), dele = marcasDe(d["marcas"]).map(marcaDita).join("; ");
    const iguais = todos.filter((x) => x["tipo"] === d["tipo"]), novo = iguais.every((x) => numero(x["segundos"]) >= numero(d["segundos"]));
    const qual = iguais.length < 2 ? "" : novo ? ", o mais recente" : ", anterior: o dono já mandou outro";
    return { id: texto(d["id"]), nome, quando: `${idade(numero(d["segundos"]))}${qual}${dele === "" ? "" : `. Aviso: ${dele}`}` };
  });
  const aprovaram = lista(l["aprovaram"]).map(texto);
  const caso = {
    ...base(l, "documentos"),
    titulo: recurso ? "O dono pede que outra pessoa reveja a recusa" : titulo,
    que: recurso ? "A KAMBÁ recusou este registo, e o dono recorreu. Só pode recorrer uma vez." : que,
    factos: [
      ["Categoria que o dono escolheu", texto(l["categoria"]) || "nenhuma"],
      ["Porque veio a uma pessoa", marcas.length > 0 ? marcas.map(marcaDita).join("; ") : regras !== "" ? `regra: ${regras}` : texto(l["razoes"]) || "não ficou escrito"],
      ["Documentos que há", documentos.map((d) => `${d.nome}, ${d.quando}`).join(" · ") || "nenhum"],
      ...(aprovaram.length > 0 && duas ? [["Já aprovou", "uma pessoa. Falta outra, que verifica por si"] as Facto] : []),
    ] as readonly Facto[],
    espera: l["espera_pelo_dono"] === true ? "Já se pediu um documento ao dono, e ele ainda não o mandou." : "A loja não abre, e o dono continua à espera.",
    primeira: !duas || aprovaram.length === 0 ? "" : aprovaram.includes(eu) ? pessoa : "Outra pessoa",
  };
  if (recurso && lista(l["decidiram"]).map(texto).includes(eu)) {
    return { ...caso, nota: "tem de ser outra pessoa", antes: [], respostas: [], semResposta: "Foi você que decidiu da primeira vez. O recurso decide-o outra pessoa." };
  }
  const daParte = new Set([...marcas, ...lista(l["documentos"]).flatMap((d) => marcasDe(d["marcas"]))]);
  return {
    ...caso,
    nota: l["espera_pelo_dono"] === true ? "espera pelo dono" : "",
    documentos,
    antes: [
      documentos.length === 0 ? "A categoria tem de caber nas regras. Este caso não tem documentos para ver."
        : "Veja os documentos. Têm de ser todos da mesma empresa e da mesma pessoa, e a categoria tem de caber nas regras.",
      ...[...daParte].sort().flatMap((m) => de(MARCAS, m)?.[1] ?? []).filter((t, i, todos) => todos.indexOf(t) === i),
      "Se a loja é sua, ou de alguém próximo, não decida: passe o caso a outra pessoa. O sistema não o confere.",
    ],
    respostas: [
      { comando: "aprovar-caso", nome: "Aprovar o registo", quem: duas ? `${DUAS} O risco é alto, e cada uma vê os documentos por si.` : UMA,
        efeito: `${l["tipo"] === "kyc" ? "Só com os quatro documentos. " : ""}Se não faltar mais nada no registo, o dono sabe-o por SMS dentro de minutos. A loja só segue depois de ele aceitar os contratos.` },
      { comando: "recusar-caso", nome: "Recusar o registo", quem: recurso ? `${UMA} É a resposta final.` : `${UMA} O dono pode recorrer uma vez.`,
        efeito: "Se os documentos são falsos ou de outra pessoa, ou se a KAMBÁ não aceita a categoria. Dentro de minutos o dono sabe-o por SMS, com um texto fixo: não lê o que escrever aqui." },
      ...(l["tipo"] === "kyc" && !recurso ? [{ comando: "pedir-documento", nome: "Pedir outro documento", quem: UMA,
        efeito: "Se falta um, ou não se lê. O dono recebe o pedido por SMS e manda-o na página do registo. O caso volta a si quando chegar." }] : []),
    ],
  };
}

const AVISOS: Readonly<Record<string, string>> = {
  pedido: "o pedido de pagamento", lembrete: "o lembrete", aviso: "o último aviso", paragem: "que o assistente parou",
};
/** O último aviso é o que promete a paragem: quem o der de viva voz tem de o dizer. Três dias são os da régua (`regua.ts`). */
const falei = (oque: "valor" | "aviso" | "mes"): Resposta => ({
  comando: "avisado", nome: "Já falei com o dono", quem: UMA,
  efeito: oque === "valor" ? "Depois de lhe ligar e dizer o valor novo, e desde quando. Fica escrito que ele sabe."
    : `Depois de lhe ligar e dizer o valor, o mês e onde vê a conta: no painel dele, em «Mensalidade». Nunca lhe dite o IBAN. ${
      oque === "aviso" ? "Diga-lhe também que, se não pagar, o assistente da loja pode parar três dias depois desta conversa. " : ""
    }Fica escrito que ele sabe, e os dias até ao passo seguinte contam-se de agora.`,
});
/** Uma loja suspensa não se cobra, e sem preço não há valor a dizer: nesses dois casos a base também não o aceita, ou não serve de nada. */
export const porDizer = (l: Linha): boolean => l["por_avisar"] === true && l["proximo_minor"] !== null && l["estado"] !== "suspensa";
export const avisosPorDar = (l: Linha): string => lista(l["avisos"]).map((a) => de(AVISOS, a["passo"]) ?? texto(a["passo"])).join("; ");
/** O dono declarou, e já não conta: há meses que ninguém encontrou (KAM-605). */
export const naoSegura = (l: Linha): boolean => texto(objecto(l["declarou"])["referencia"]) !== "" && objecto(l["declarou"])["segura"] === false && texto(objecto(l["declarou"])["recusou"]) === "";
/** Uma data sem hora, «2027-01-31», sem passar por um fuso. */
export const data = (v: unknown): string => /^(\d{4})-(\d{2})-(\d{2})/.exec(texto(v))?.slice(1, 4).reverse().join("/") ?? "sem data";

/** Como está a loja com a KAMBÁ, para os casos e para a página das mensalidades. */
export const estadoDaLoja = (l: Linha, deve: boolean): string =>
  l["parada"] === true ? `O assistente está parado ${idade(numero(objecto(l["idades"])["parada"]))}`
    : l["estado"] === "suspensa" ? "Suspensa: não se cobra" : l["estado"] === "em_atraso" ? "Em atraso" : deve ? "Por pagar, dentro do prazo" : "Em dia";

/** O que o dono disse ter transferido. */
export function declarado(l: Linha): string {
  const d = objecto(l["declarou"]);
  if (texto(d["referencia"]) === "") return "";
  return `${idade(numero(objecto(l["idades"])["declarou"]))}, com a referência ${texto(d["referencia"])}${d["recusou"] ? `. ${texto(d["recusou"])} não encontrou o dinheiro` : ""}`;
}

/** Um mês por pagar, ou uma loja cujo dono não sabe o valor novo (KAM-657). */
function daMensalidade(l: Linha): Caso {
  const comum = base(l, "mensalidades");
  if (l["tipo"] === "loja") {
    return {
      ...comum, titulo: "O dono ainda não sabe o valor novo da mensalidade", que: "O valor muda no próximo mês, e não há prova de que o SMS lhe chegou.",
      factos: [["A partir de", data(l["proximo"])], ["Passa a pagar por mês", dinheiro(l["proximo_minor"])]],
      espera: "O mês seguinte pede-se com o valor novo, e ele pode não o esperar.",
      antes: [LIGAR_AO_DONO], respostas: [falei("valor")],
    };
  }
  const declarou = objecto(l["declarou"]), disse = texto(declarou["referencia"]) !== "", recusada = texto(declarou["recusou"]) !== "";
  const viram = Array.isArray(l["aprovou"]) ? l["aprovou"].map(texto) : [], avisos = lista(l["avisos"]), parada = l["parada"] === true;
  const fechado = viram.length > 1;
  return {
    ...comum,
    titulo: `Mensalidade de ${dinheiro(l["valor_minor"], l["moeda"])}, de ${data(l["inicio"])} a ${data(l["fim"])}`,
    que: fechado ? "Duas pessoas já viram o dinheiro no extracto."
      : disse && !recusada ? "O dono diz que transferiu. Falta ver o dinheiro no extracto da KAMBÁ."
      : recusada ? "O dono disse que transferiu, e quem procurou não encontrou o dinheiro."
      : "Este mês está por pagar.",
    factos: [
      ["A descrição que se pede na transferência", texto(l["id"]).slice(0, 8).toUpperCase()],
      ["Como está a loja", estadoDaLoja(l, true)],
      ["Pedido ao dono", idade(comum.segundos)],
      ...(disse ? [["O dono diz que transferiu", declarado(l)] as Facto] : []),
      ...(viram.length > 0 ? [["Já viu o dinheiro", viram.join(" e ")] as Facto] : []),
      ...(avisos.length > 0 ? [["Não chegou ao dono", avisosPorDar(l)] as Facto] : []),
    ],
    espera: fechado ? "" : parada ? "O assistente desta loja continua parado, e os clientes não são atendidos por ele."
      : l["estado"] === "suspensa" ? "A loja está suspensa, e enquanto o estiver não recebe avisos nem pára por isto."
      : viram.length === 1 ? "O assistente não pára enquanto se espera pela segunda pessoa."
      : disse && !recusada && declarou["segura"] === true ? "O assistente não pára enquanto ninguém responder ao dono."
      : naoSegura(l) ? "O dono disse que transferiu, mas já houve meses que ninguém encontrou. Desta vez isso não segura o assistente, que pode parar."
      : "O dono recebe avisos, e se não pagar o assistente da loja pára.",
    antes: fechado ? [] : [
      "Abra o extracto da conta da KAMBÁ, no banco. Procure a entrada pela descrição, pelo valor e pelo dia.",
      "A palavra do dono não chega, nem a imagem de um comprovativo.",
      "Se entrou outro valor, não confirme: fale com o dono. Não se confirma uma parte.",
      ...(disse && !recusada ? [`Se não está, espere um dia útil: pode vir de outro banco. Depois ligue ao dono, ${NA_LISTA}, e peça-lhe o comprovativo, antes de responder que não está.`] : []),
      ...(avisos.length > 0 ? [LIGAR_AO_DONO] : []),
    ],
    respostas: fechado ? [] : [
      { comando: "aprovar-mes", nome: "Vi o dinheiro no extracto", quem: `${DUAS} Cada uma vê o extracto por si.`,
        efeito: "Com duas pessoas, o mês fica pago dentro de um minuto. Se o assistente parou por causa deste mês, volta sozinho. Uma aprovação errada não se retira." },
      ...(disse && !recusada && viram.length === 0 ? [{ comando: "nao-encontrada", nome: "Não está no extracto", quem: UMA,
        efeito: parada ? "O dono lê-o na página da mensalidade, e não recebe SMS. O assistente continua parado: ligue-lhe."
          : "O dono lê-o na página da mensalidade. O prazo volta a contar, e ele recebe o último aviso outra vez antes de o assistente parar." }] : []),
      ...(avisos.length > 0 ? [falei(avisos.some((a) => a["passo"] === "aviso") ? "aviso" : "mes")] : []),
    ],
    ...(fechado ? { semResposta: "Não precisa de fazer nada. O mês fica pago dentro de um minuto. Se continuar aqui, avise quem trata do servidor." } : {}),
    primeira: fechado ? "" : viram[0] ?? "",
    nota: fechado ? "já decidido" : (disse && !recusada) || viram.length > 0 || avisos.length > 0 ? "" : "espera pelo dono",
  };
}

const DAS_OUTRAS: Record<Exclude<Lista, "casos">, (l: Linha, pessoa: string) => Caso> = {
  documentos: doRegisto,
  mensalidades: daMensalidade,
  retidos: (l) => ({
    ...base(l, "retidos"), primeira: jaAprovou(l).primeira,
    titulo: l["parte_paga"] === true ? `Pedido de ${dinheiro(l["valor_minor"], l["moeda"])}, com uma parte já paga e outra retida` : `Pagamento de ${dinheiro(l["valor_minor"], l["moeda"])} retido`,
    que: (l["parte_paga"] === true ? "O cliente pagou em partes. Uma já está confirmada, e a loja disse que recebeu a outra." : "A loja disse que recebeu este pagamento.") + " O sistema reteve-o porque passou um limite, e uma pessoa da KAMBÁ tem de ver se o dinheiro entrou.",
    factos: [
      ["Pedido", texto(l["numero"])],
      ["Como foi pago", de(METODOS, l["metodo"]) ?? texto(l["metodo"])],
      ["Porque ficou retido", de(RAZOES, l["razao"]) ?? texto(l["razao"])],
      ...jaAprovou(l).factos,
    ],
    espera: "O pedido fica por pagar, e o cliente continua à espera.",
    antes: [
      l["metodo"] === "cod"
        ? "Foi pago em dinheiro, e não há extracto onde o ver. Fale com a loja. Se não se conseguir provar, recuse: o dono pode voltar a confirmar no dia seguinte, com o limite livre."
        : "Peça à loja o movimento no extracto do banco, e confira o valor e a data. Uma imagem do comprovativo não chega, e a palavra da loja também não.",
      "Se as confirmações desta loja subiram de repente, ligue ao dono, para o número dele na lista de contactos da KAMBÁ, antes de libertar. Pode ser o WhatsApp dele em mãos erradas.",
    ],
    respostas: [
      { comando: "libertar", nome: "Libertar", quem: `${DUAS} Cada uma verifica por si.`,
        efeito: "Num valor normal, o pedido fica pago, e não se desfaz. Num valor alto falta ainda a segunda pessoa da loja: diga ao dono que escreva à loja, e não diga ao cliente que está pago." },
      { comando: "recusar", nome: "Recusar", quem: `${UMA} Vale logo, mesmo que outra já tenha aprovado.`,
        efeito: "O pedido volta a esperar pagamento, ou fica fechado se o prazo já passou. Nesse caso ninguém avisa o cliente. Se esperar, a loja pode confirmar outra vez: se desconfia dela, pare primeiro as confirmações." },
      PARAR,
    ],
  }),
  paradas: (l) => ({
    ...base(l, "paradas"), primeira: jaAprovou(l).primeira,
    titulo: l["pessoa"] ? "Uma pessoa desta loja está impedida de confirmar pagamentos" : "Ninguém nesta loja pode confirmar pagamentos",
    que: l["pessoa"]
      ? "Alguém da KAMBÁ impediu esta pessoa de confirmar, por desconfiar de quem lhe usava o WhatsApp. O dono continua a confirmar."
      : "Alguém da KAMBÁ parou as confirmações, por desconfiar de quem as fazia.",
    factos: [
      ["Quem parou, e porquê", texto(l["parou"])],
      ...(l["pessoa"] ? [["Referência da pessoa parada", texto(l["pessoa"])] as [string, string]] : []),
      ...jaAprovou(l).factos,
    ],
    espera: l["pessoa"]
      ? "O que precisa de uma segunda pessoa fica por confirmar, se a loja não tiver outra. O resto continua."
      : "Os pagamentos por transferência e em dinheiro ficam por confirmar, e não expiram. O Multicaixa Express continua.",
    antes: [
      "O número tem de estar outra vez nas mãos certas, e isso não se prova por ele: quem atende pode ser o ladrão.",
      "Serve uma de três provas: ver a pessoa (presencial), um papel da operadora que diga de quem é o número (documento), ou ligar para outro telefone que a KAMBÁ já tinha (chamada).",
      l["pessoa"]
        ? "O que esta pessoa tinha confirmado deixou de contar. Se o registo dela estava a meio, pede-se outro código no painel."
        : "Pergunte ao dono se reconhece os pagamentos que já tinham uma primeira confirmação: continuam a contar.",
    ],
    respostas: [{ comando: "retomar", nome: "Retomar as confirmações", quem: `${DUAS} Cada uma prova o número por si.`, 
      efeito: l["pessoa"] ? "Esta pessoa volta a poder confirmar." : "A loja volta a poder confirmar pagamentos, se nada mais a parar. Diga ao dono que escreva «olá» à loja, para receber os que esperam." }],
  }),
  anomalias: (l) => ({
    ...base(l, "anomalias"),
    titulo: de(ANOMALIAS, l["tipo"])?.titulo ?? "Um pagamento estranho que esta página não sabe explicar",
    que: "A verificação diária dos pagamentos encontrou isto. Não mexeu em nada.",
    // 5 é o registo dos pagamentos mexido (docs/runbooks/anomalia-de-pagamento.md §2).
    urgente: numero(l["gravidade"]) >= 5,
    factos: [
      ...(de(ANOMALIAS, l["tipo"]) === undefined ? [["Tipo", texto(l["tipo"])] as [string, string]] : []),
      ...(l["cobranca"] ? [["Pedido", texto(l["numero"])] as [string, string]] : []),
      ...(l["valor_minor"] === null || l["valor_minor"] === undefined ? [] : [["Valor", dinheiro(l["valor_minor"], l["moeda"])] as [string, string]]),
      ...(l["pessoa"] ? [["Referência da pessoa", texto(l["pessoa"])] as [string, string]] : []),
      ["Visto pela última vez", idade(numero(l["ultima"]))],
    ],
    espera: "Nada muda sozinho, e o aviso continua aceso até alguém dizer que o viu.",
    antes: [...(de(ANOMALIAS, l["tipo"])?.antes ?? []), "Se não souber o que aconteceu, passe o caso a quem trata dos pagamentos, e não o marque como visto."],
    respostas: [{ comando: "anomalia-vista", nome: "Dizer que viu", quem: UMA, efeito: "Só regista que alguém a viu, e porquê. O pagamento não muda." }, PARAR],
  }),
  limitacoes: (l) => ({
    ...base(l, "limitacoes"),
    titulo: l["origem"] === "recurso" ? "O dono pede que levantemos a limitação da loja" : "Esta loja tem vendas pagas que não deu por entregues",
    que: l["origem"] === "recurso"
      ? "O sistema limitou esta loja, e ela não pode pôr produtos novos à venda. O dono pediu que uma pessoa o reveja."
      : "A loja não está limitada. Pode ser só falta de marcar as entregas, ou clientes que pagaram e nada receberam.",
    factos: [
      ...(l["origem"] === "recurso" ? [["Limitada", idade(numero(l["limitada_ha"]))] as [string, string]] : []),
      ["Nos últimos 180 dias", Object.entries(objecto(l["sinais"])).sort().map(([t, n]) => `${numero(n)} ${de(SINAIS, t) ?? t}`).join("; ") || "nenhum sinal"],
    ],
    espera: l["origem"] === "recurso" ? "A loja continua limitada." : "A loja continua a vender. Se for burla, nada mais a trava.",
    antes: [
      "Fale com a loja. Uma loja honesta esquece-se de marcar as entregas.",
      "Não lhe diga que contas o sistema faz.",
      "Veja se há clientes sem o que pagaram.",
    ],
    respostas: [
      { comando: "nao-limitar", nome: l["origem"] === "recurso" ? "Levantar a limitação" : "Não limitar", quem: l["origem"] === "recurso" ? NAO_QUEM_LIMITOU : UMA,
        efeito: l["origem"] === "recurso" ? "A loja volta a pôr produtos à venda, e recomeça do zero." : "Nada muda na loja. Estas vendas não voltam a abrir caso." },
      { comando: "limitar", nome: l["origem"] === "recurso" ? "Manter limitada" : "Limitar", quem: l["origem"] === "recurso" ? NAO_QUEM_LIMITOU : UMA,
        efeito: "A loja não põe produtos novos à venda. Cada limitação só tem um recurso: pense duas vezes." },
    ],
  }),
  nomes: (l) => ({
    ...base(l, "nomes"),
    titulo: `Pode vender-se «${texto(l["produto"])}»?`,
    que: "O sistema ficou na dúvida se este produto cabe nas regras, só pelo nome.",
    factos: [
      ["Categoria", texto(l["categoria"]) || "por declarar"],
      ["Regra que levantou a dúvida", (Array.isArray(l["regras"]) ? l["regras"] : []).map(texto).join(", ") || "não ficou escrita"],
    ],
    espera: "O produto fica fora da venda.",
    antes: ["Na dúvida, fale primeiro com a loja. Aqui não há fotografia."],
    respostas: [
      { comando: "aprovar-nome", nome: "Aprovar", quem: UMA, efeito: `O produto não vai para a venda sozinho: é o dono que o põe. ${DIGA_LHO}` },
      { comando: "recusar-nome", nome: "Recusar", quem: UMA, efeito: `O produto fica fora da venda, e só se desfaz com outro nome. ${DIGA_LHO}` },
    ],
  }),
  "por-nascer": (l) => ({
    ...base(l, "por-nascer"),
    titulo: "Uma loja aprovada parou antes de abrir",
    que: "Aprovámos o registo, e o sistema não conseguiu criar tudo o que a loja precisa. Tentou três vezes.",
    factos: [["Parou ao", de(PASSOS, l["passo"]) ?? texto(l["passo"])], ["Causa técnica", texto(l["causa"])]],
    espera: "O dono espera, e não consegue ligar o número.",
    antes: ["Peça a quem trata do servidor que resolva a causa. Repetir sem a resolver traz a loja de volta a esta lista em cerca de vinte minutos."],
    respostas: [
      { comando: "repetir-loja", nome: "Tentar outra vez", quem: UMA, efeito: "O que já estava criado aproveita-se." },
      { comando: "desfazer-loja", nome: "Cancelar o registo", quem: "Uma pessoa, e só na consola.", efeito: "Não se desfaz. O dono tem de se registar outra vez, e ninguém o avisa: fale com ele antes." },
    ],
  }),
};

const DE_DUAS = ["libertar", "aprovar-mes", "retomar", "aprovar-caso"];

/** O que o caso é para quem o lê: quem já aprovou não volta a aprovar, e a outra pessoa sabe que a dela fecha. */
function para(pessoa: string, c: Caso): Caso {
  if (c.primeira === "") return c;
  if (c.primeira === pessoa) {
    const respostas = c.respostas.filter((r) => !DE_DUAS.includes(r.comando));
    return { ...c, nota: "já aprovou, falta outra pessoa", respostas,
      ...(respostas.length > 0 ? {} : { antes: [], semResposta: "Já aprovou. Falta outra pessoa, com a chave dela." }) };
  }
  return { ...c, respostas: c.respostas.map((r) => DE_DUAS.includes(r.comando)
    ? { ...r, quem: `${c.primeira} já aprovou. Se aprovar também, fecha a decisão da KAMBÁ: verifique por si.` } : r) };
}

/** As linhas de uma lista, já explicadas a uma pessoa. Os urgentes primeiro, os respondidos no fim, e os mais antigos antes. */
export function casosDaLista(nome: Lista, linhas: readonly Linha[], pessoa = ""): readonly Caso[] {
  // As outras linhas das mensalidades, as lojas em dia e a conta, são da página delas (`./contas.ts`).
  const destas = nome === "mensalidades" ? linhas.filter((l) => l["tipo"] === "mes" || porDizer(l)) : linhas;
  const casos = nome === "casos" ? dosCasos(linhas) : destas.map((l) => (l["como"] === undefined ? DAS_OUTRAS[nome](l, pessoa) : jaDecidido(l, nome)));
  return porOrdem(casos.map((c) => para(pessoa, c)));
}

export function porOrdem(casos: readonly Caso[]): readonly Caso[] {
  return [...casos].sort((a, b) =>
    Number(b.urgente) - Number(a.urgente) || Number(a.nota !== "") - Number(b.nota !== "") || b.segundos - a.segundos);
}
