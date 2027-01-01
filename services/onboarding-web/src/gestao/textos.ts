/**
 * Cada caso da página dos gestores, em palavras de quem decide e não de quem programa (KAM-651, `docs/gestao.md` §4).
 *
 * Os textos são desta página, com acentos; os da consola (`infra/modules/host-base/kamba_breakglass.py`) ficam como estão.
 * O `tests/gestao.test.ts` lê as espécies, as anomalias, as causas e os comandos da consola, e falha se faltar aqui um ou se
 * houver um a mais. Uma espécie que a base traga e esta página não conheça mostra-se na mesma, e manda tratá-la na consola.
 *
 * **A segunda pessoa não lê aqui a prova da primeira**: só que há uma, e quem. Quem a lê tende a repeti-la.
 */

/** As listas que a página lê, as da `gestao_leitura_abrir` (revisão `0224`). */
export const LISTAS = ["casos", "retidos", "paradas", "anomalias", "limitacoes", "nomes", "por-nascer"] as const;
export type Lista = (typeof LISTAS)[number];

/** Os perfis da consola que têm alguma destas listas. Quem só tem nomes só vê nomes. */
export const LISTAS_DO_PERFIL = { pagamentos: LISTAS, nomes: ["nomes"] } as const satisfies Record<string, readonly Lista[]>;
export type Perfil = keyof typeof LISTAS_DO_PERFIL;

export const NOME_DA_LISTA: Record<Lista, string> = {
  casos: "Casos das lojas",
  retidos: "Pagamentos retidos",
  paradas: "Confirmações paradas",
  anomalias: "Pagamentos estranhos",
  limitacoes: "Lojas a limitar, ou não",
  nomes: "Nomes de produtos",
  "por-nascer": "Lojas que pararam antes de abrir",
};

/** Uma resposta possível. Enquanto a página não decide (KAM-654), diz-se o comando da consola. */
export interface Resposta {
  readonly comando: string;
  readonly nome: string;
  readonly efeito: string;
  readonly quem: string;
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
  readonly segundos: number;
  readonly urgente: boolean;
  /** Já teve resposta: fica à vista porque é daqui que se desfaz. */
  readonly respondido: boolean;
  readonly factos: readonly (readonly [nome: string, valor: string])[];
}

export type Linha = Readonly<Record<string, unknown>>;

const UMA = "Decide uma pessoa.";
const DUAS = "Precisa de duas pessoas.";
const LIGAR_AO_DONO =
  "Ligue ao dono, para o número com que se registou. Nunca pelo WhatsApp da loja, que pode estar em mãos erradas. " +
  "O número não aparece aqui: tem-no quem trata das lojas.";

const DA_CONTA = {
  espera: "A loja continua a vender, e quem paga por transferência manda o dinheiro para a conta nova. Nada se suspende sozinho.",
  antes: [
    LIGAR_AO_DONO,
    "Pergunte-lhe se mudou a conta ou o NIF, quando, e para que banco. Não lhe diga o que está aqui: quem o tem de dizer é ele.",
    "Peça-lhe os quatro últimos algarismos do IBAN onde recebe, e do NIF. Compare com os de agora.",
  ],
  respostas: [
    { comando: "suspender-loja", nome: "Suspender a loja", quem: UMA,
      efeito: "Se ele não mudou nada, se se engana na conta, ou se não atende. Em minutos, os clientes deixam de poder comprar. Só outra pessoa a levanta." },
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
        efeito: "Se não sabe de quem é, ou se é esse que ele quer. Neste segundo caso peça ajuda a quem trata do servidor, porque soltá-lo não chega. Pode soltar-se depois." },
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
    antes: ["Fale com o dono, e veja com ele o que falhou.", "Se ele fez tudo bem, passe o caso a quem trata do servidor."],
    respostas: [{ comando: "visto", nome: "Marcar como visto", quem: UMA, efeito: "O caso sai da lista. Nada muda na loja." }],
  },
  loja_suspensa: {
    titulo: "A loja está suspensa por decisão de uma pessoa",
    que: "Alguém da KAMBÁ suspendeu esta loja.",
    espera: "Os clientes continuam sem poder comprar.",
    antes: ["Confirme com o dono que o problema se resolveu, para o número com que se registou."],
    respostas: [{ comando: "levantar-suspensao", nome: "Levantar a suspensão", quem: "Tem de ser outra pessoa, e não quem suspendeu.",
      efeito: "Em minutos, a loja volta a vender, se nada mais a parar." }],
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

const RAZOES: Readonly<Record<string, string>> = {
  limite_diario: "a loja passou o valor que pode confirmar num dia",
  limite_por_contacto: "este cliente passou o valor que pode pagar num dia nesta loja",
};

const texto = (v: unknown): string => (v === null || v === undefined ? "" : String(v));
const numero = (v: unknown): number => (Number.isFinite(Number(v)) ? Number(v) : 0);
const objecto = (v: unknown): Linha => (typeof v === "object" && v !== null ? (v as Linha) : {});
const lista = (v: unknown): readonly Linha[] => (Array.isArray(v) ? (v as Linha[]) : []);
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

/** Só o nome: o motivo e a prova da primeira pessoa não se mostram à segunda. */
function jaAprovou(v: unknown): readonly (readonly [string, string])[] {
  const nomes = (Array.isArray(v) ? v : v ? [v] : []).map((x) => texto(x).split(" (")[0] ?? "").filter((x) => x !== "");
  return nomes.length > 0 ? [["Já aprovou", `${nomes.join(", ")}. Falta outra pessoa, que verifica por si`]] : [];
}

function mudanca(m: Linha): string {
  const fim = (v: unknown): string => `acaba em ${texto(v)}`;
  let que: string;
  if (m["com_codigo"] === true) {
    que = m["antes"] ? `de ${texto(m["banco_antes"])}, ${fim(m["antes"])}, para` : "a primeira conta escrita no painel,";
    que += ` ${texto(m["banco"])}, ${fim(m["depois"])}`;
    if (m["titular_mudou"] === true) que += ". O titular também mudou";
  } else {
    que = m["fonte"] === "nif" ? "mudou o NIF da loja" : m["fonte"] === "conta" ? "mudou a conta" : "mudou a conta ou o NIF";
  }
  const quem =
    m["confirmada"] === true ? "Confirmada com o código do dono"
    : m["com_codigo"] !== true ? "Sem código do dono: não se sabe quem a fez"
    : m["dono_novo"] === true ? "Deram o código do dono, mas o telefone dele tinha mudado há menos de 30 dias"
    : "Deram o código do dono, mas mudou mais alguma coisa na conta";
  return `${dia(m["em"])}: ${que}. ${quem}`;
}

const base = (l: Linha, nome: Lista) => ({
  id: texto(l["id"]), lista: nome, loja: texto(l["nome"]), lojaId: texto(l["loja"]), segundos: numero(l["segundos"]),
  urgente: false, respondido: false,
});

const DA_CONTA_MUDADA = ["conta_por_confirmar", "conta_confirmada"];
const RESPONDIDOS = ["numero_preso", "loja_suspensa", "por_aplicar", "continua_parada"];

/** As mudanças da conta da mesma loja lêem-se num só caso, e respondem-se juntas (KAM-650). */
function daConta(juntas: readonly Linha[], suspensa: boolean): Caso {
  const ordem = [...juntas].sort(
    (a, b) => Number(a["especie"] !== "conta_por_confirmar") - Number(b["especie"] !== "conta_por_confirmar") || numero(b["segundos"]) - numero(a["segundos"]));
  const principal = ordem[0] as Linha;
  const grave = principal["especie"] === "conta_por_confirmar";
  const contas = ordem.map((l) => objecto(l["conta"]));
  const mudancas = contas.flatMap((c) => lista(c["mudancas"])).sort((a, b) => Date.parse(texto(b["em"])) - Date.parse(texto(a["em"])));
  const detalhe = contas.find((c) => "por_pagar" in c);
  const agora = objecto(detalhe?.["agora"]);
  // Cada caso conta desde a primeira mudança dele: a contagem mais larga é a do mais antigo.
  const pagas = contas.map((c) => objecto(c["pagas"])).sort((a, b) => numero(b["n"]) - numero(a["n"]))[0] ?? {};
  const porPagar = objecto(detalhe?.["por_pagar"]);
  const prazos = ordem.map((l) => texto(l["prazo"])).filter((p) => p !== "").sort((a, b) => Date.parse(a) - Date.parse(b));
  const ficha = ESPECIES[texto(principal["especie"])] as Explicacao;
  return {
    ...ficha,
    ...base(principal, "casos"),
    segundos: Math.max(...ordem.map((l) => numero(l["segundos"]))),
    urgente: grave && !suspensa,
    ...(suspensa
      ? {
          espera: "A loja já está suspensa, e os clientes não podem comprar.",
          respostas: [{ comando: "nao-suspender", nome: "Aceitar a mudança", quem: UMA,
            efeito: "Depois de falar com o dono. A loja continua suspensa: levanta-se à parte, e por outra pessoa." }],
        }
      : {}),
    factos: [
      ...mudancas.map((m, i): [string, string] => [i === 0 ? "A última mudança" : "Antes dessa", mudanca(m)]),
      ...(detalhe === undefined ? [] : [
        ["Recebe agora em", agora["fim"] ? `${texto(agora["banco"])}, acaba em ${texto(agora["fim"])}` : "não há conta escrita no painel"] as [string, string],
        ...(detalhe["nif"] ? [["NIF de agora", `acaba em ${texto(detalhe["nif"])}`] as [string, string]] : []),
        ["Pago por transferência desde a primeira mudança", `${plural(numero(pagas["n"]), "encomenda", "encomendas")}, ${dinheiro(pagas["minor"])}`] as [string, string],
        ["Por pagar agora", `${plural(numero(porPagar["n"]), "encomenda", "encomendas")}, ${dinheiro(porPagar["minor"])}`] as [string, string],
      ]),
      ...(prazos.length > 0 ? [["Responder até", dia(prazos[0])] as [string, string]] : []),
    ],
  };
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
      : ["loja_suspensa", "por_aplicar", "continua_parada"].includes(especie) && causa !== "" ? [["O que ficou escrito", causa]]
      : [];
    return { ...(ficha ?? (ESPECIES["outro"] as Explicacao)), ...base(l, "casos"), respondido: RESPONDIDOS.includes(especie), factos: facto };
  });
  return [...[...porLoja].map(([loja, juntas]) => daConta(juntas, suspensas.has(loja))), ...outros];
}

const DAS_OUTRAS: Record<Exclude<Lista, "casos">, (l: Linha) => Caso> = {
  retidos: (l) => ({
    ...base(l, "retidos"),
    titulo: `Pagamento de ${dinheiro(l["valor_minor"], l["moeda"])} retido`,
    que: "A loja disse que recebeu este pagamento. O sistema reteve-o porque passou um limite, e uma pessoa da KAMBÁ tem de ver se o dinheiro entrou.",
    factos: [
      ["Pedido", texto(l["numero"])],
      ["Porque ficou retido", de(RAZOES, l["razao"]) ?? texto(l["razao"])],
      ...jaAprovou(l["aprovou"]),
    ],
    espera: "O pedido fica por pagar, e o cliente continua à espera.",
    antes: [
      "Peça à loja o movimento no extracto do banco, e confira o valor e a data. Uma imagem do comprovativo não chega, e a palavra da loja também não.",
      "Se as confirmações desta loja subiram de repente, ligue ao dono para o número do registo antes de libertar. Pode ser o WhatsApp dele em mãos erradas.",
      "Se foi pago em dinheiro não há extracto. O dono pode voltar a confirmar no dia seguinte, com o limite livre.",
    ],
    respostas: [
      { comando: "libertar", nome: "Libertar", quem: `${DUAS} Cada uma vê o extracto por si.`, efeito: "O pedido fica pago, e o cliente e a loja são avisados. Não se desfaz." },
      { comando: "recusar", nome: "Recusar", quem: UMA, efeito: "O pedido volta a esperar pagamento. A loja pode confirmar outra vez: se desconfia dela, pare primeiro as confirmações." },
    ],
  }),
  paradas: (l) => ({
    ...base(l, "paradas"),
    titulo: l["pessoa"] ? "Uma pessoa desta loja está impedida de confirmar pagamentos" : "Ninguém nesta loja pode confirmar pagamentos",
    que: "Alguém da KAMBÁ parou as confirmações, por desconfiar de quem as fazia.",
    factos: [["Quem parou, e porquê", texto(l["parou"])], ...jaAprovou(l["aprovou"])],
    espera: "Os pagamentos por transferência e em dinheiro ficam por confirmar, e não expiram. O Multicaixa Express continua.",
    antes: [
      LIGAR_AO_DONO,
      "Confirme que o WhatsApp voltou às mãos certas, e diga como o provou.",
      "Pergunte-lhe se reconhece os pagamentos que já tinham uma primeira confirmação: continuam a contar.",
    ],
    respostas: [{ comando: "retomar", nome: "Retomar as confirmações", quem: `${DUAS} Cada uma prova o número por si.`, efeito: "A loja volta a poder confirmar pagamentos." }],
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
      ["Visto pela última vez", idade(numero(l["ultima"]))],
    ],
    espera: "Nada muda sozinho, e o aviso continua aceso até alguém dizer que o viu.",
    antes: [...(de(ANOMALIAS, l["tipo"])?.antes ?? []), "Se não souber o que aconteceu, passe o caso a quem trata dos pagamentos, e não o marque como visto."],
    respostas: [{ comando: "anomalia-vista", nome: "Dizer que viu", quem: UMA, efeito: "Só regista que alguém a viu, e porquê. O pagamento não muda." }],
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
      { comando: "nao-limitar", nome: l["origem"] === "recurso" ? "Levantar a limitação" : "Não limitar", quem: UMA,
        efeito: l["origem"] === "recurso" ? "A loja volta a pôr produtos à venda, e recomeça do zero." : "Nada muda na loja. Estas vendas não voltam a abrir caso." },
      { comando: "limitar", nome: l["origem"] === "recurso" ? "Manter limitada" : "Limitar", quem: `${UMA} Quem limitou não decide o recurso.`,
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
      { comando: "aprovar-nome", nome: "Aprovar", quem: UMA, efeito: "O dono é avisado, e é ele que o põe à venda." },
      { comando: "recusar-nome", nome: "Recusar", quem: UMA, efeito: "O dono é avisado. Só se desfaz com outro nome." },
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

/** As linhas de uma lista, já explicadas. Os urgentes primeiro, os respondidos no fim, e os mais antigos antes. */
export function casosDaLista(nome: Lista, linhas: readonly Linha[]): readonly Caso[] {
  return porOrdem(nome === "casos" ? dosCasos(linhas) : linhas.map(DAS_OUTRAS[nome]));
}

export function porOrdem(casos: readonly Caso[]): readonly Caso[] {
  return [...casos].sort((a, b) =>
    Number(b.urgente) - Number(a.urgente) || Number(a.respondido) - Number(b.respondido) || b.segundos - a.segundos);
}
