/**
 * Que alertas dão um SMS, e o que ele diz (KAM-527).
 *
 * Só contas: sem relógio, sem disco e sem rede. Quem os tem é o `processo.ts`.
 *
 * O Alertmanager volta a chamar de 15 em 15 minutos enquanto um P1 estiver aceso, e um SMS custa dinheiro. Por isso:
 *
 *     aceso de novo          um SMS
 *     ainda aceso            outro ao fim de `LEMBRAR_MS`
 *     resolvido e outra vez  só depois de `A_PISCAR_MS`; o Alertmanager volta a chamar, e então sai
 *     resolvido              um SMS, se ainda sobrar lugar para o próximo aceso
 *
 * Os tectos contam 24 horas corridas, e não o dia: um dia novo à meia-noite dava o dobro numa noite má. O último
 * lugar é sempre de um alerta aceso, e o SMS diz que é o último.
 */

const MINUTO = 60_000;
const HORA = 60 * MINUTO;

/** As cinco são *proposta*. */
export const LEMBRAR_MS = 12 * HORA;
export const A_PISCAR_MS = 30 * MINUTO;
export const JANELA_MS = 24 * HORA;
export const TECTO_POR_ALERTA = 4;
export const TECTO_TOTAL = 12;

export interface Grupo {
  readonly aceso: boolean;
  /** Quando saiu o último SMS de aceso. */
  readonly ultimo: number;
}

/** O que se guarda entre reinícios. A chave é o alerta com o componente dele. */
export interface Estado {
  readonly envios: readonly { readonly chave: string; readonly em: number }[];
  readonly grupos: Readonly<Record<string, Grupo>>;
}

export const VAZIO: Estado = { envios: [], grupos: {} };

export interface Aviso {
  readonly chave: string;
  readonly nome: string;
  readonly job: string | null;
  readonly aceso: boolean;
  /** O início mais antigo dos alertas acesos, ou o fim mais recente dos resolvidos. */
  readonly em: number;
}

/** Os nomes das nossas regras. Nada mais do que chega entra no texto: a rede `ops` tem processos que recebem a Internet. */
export const NOME = /^[a-z][a-z_]{0,39}$/;
const JOB = /^[a-z][a-z_]{0,29}$/;

const objecto = (v: unknown): Readonly<Record<string, unknown>> => (typeof v === "object" && v !== null ? (v as Record<string, unknown>) : {});
const nomeOu = <T>(v: unknown, omissao: T, forma = NOME): string | T => (typeof v === "string" && forma.test(v) ? v : omissao);

/** O que o Alertmanager mandou, ou `null` se não é um P1 que se saiba ler. */
export function lerAviso(corpo: unknown): Aviso | null {
  const { status, alerts } = objecto(corpo);
  if ((status !== "firing" && status !== "resolved") || !Array.isArray(alerts)) return null;
  const aceso = status === "firing";
  // Num grupo aceso vêm também os que já se resolveram.
  const lidos = alerts.map(objecto).filter((a) => !aceso || a["status"] === "firing");
  const etiquetas = objecto(lidos[0]?.["labels"]);
  if (etiquetas["severity"] !== "P1") return null;
  const instantes = lidos.map((a) => Date.parse(String(a[aceso ? "startsAt" : "endsAt"]))).filter(Number.isFinite);
  if (instantes.length === 0) return null;
  const nome = nomeOu(etiquetas["alertname"], "alerta_sem_nome_conhecido");
  return {
    chave: `${nome}|${nomeOu(etiquetas["componente"], "")}`,
    nome,
    job: nomeOu(etiquetas["job"], null, JOB),
    aceso,
    em: aceso ? Math.min(...instantes) : Math.max(...instantes),
  };
}

/** O estado sem o que já não conta. */
export function podar(estado: Estado, agora: number): Estado {
  const envios = estado.envios.filter((e) => agora - e.em < JANELA_MS);
  const grupos = Object.fromEntries(Object.entries(estado.grupos).filter(([, g]) => g.aceso || agora - g.ultimo < A_PISCAR_MS));
  return { envios, grupos };
}

const doAlerta = (estado: Estado, chave: string): number => estado.envios.filter((e) => e.chave === chave).length;

/** Há um tecto a calar SMS agora. */
export function noTecto(estado: Estado, agora: number): boolean {
  const { envios } = podar(estado, agora);
  return envios.length >= TECTO_TOTAL || envios.some((e) => envios.filter((o) => o.chave === e.chave).length >= TECTO_POR_ALERTA);
}

export type Decisao =
  | { readonly enviar: true; readonly texto: string }
  | { readonly enviar: false; readonly porque: "repetido" | "tecto" };

export function decidir(antes: Estado, aviso: Aviso, ambiente: string, agora: number): Decisao {
  const estado = podar(antes, agora);
  const grupo = estado.grupos[aviso.chave];
  const sobram = Math.min(TECTO_POR_ALERTA - doAlerta(estado, aviso.chave), TECTO_TOTAL - estado.envios.length);
  if (!aviso.aceso) {
    // Quem não soube que acendeu não precisa de saber que apagou.
    if (!grupo?.aceso) return { enviar: false, porque: "repetido" };
    return sobram > 1 ? { enviar: true, texto: texto(aviso, ambiente, "resolvido") } : { enviar: false, porque: "tecto" };
  }
  if (grupo !== undefined && agora - grupo.ultimo < (grupo.aceso ? LEMBRAR_MS : A_PISCAR_MS)) return { enviar: false, porque: "repetido" };
  if (sobram < 1) return { enviar: false, porque: "tecto" };
  return { enviar: true, texto: texto(aviso, ambiente, grupo?.aceso ? "continua" : "novo", sobram === 1) };
}

/** Depois de um SMS que saiu. */
export function comEnvio(estado: Estado, aviso: Aviso, agora: number): Estado {
  return {
    envios: [...estado.envios, { chave: aviso.chave, em: agora }],
    grupos: {
      ...estado.grupos,
      [aviso.chave]: { aceso: aviso.aceso, ultimo: aviso.aceso ? agora : (estado.grupos[aviso.chave]?.ultimo ?? agora) },
    },
  };
}

/** Sem saber se saiu: conta para o tecto, e o alerta fica por avisar, para a chamada seguinte tentar outra vez. */
export function comIncerto(estado: Estado, aviso: Aviso, agora: number): Estado {
  return { ...estado, envios: [...estado.envios, { chave: aviso.chave, em: agora }] };
}

/** Um resolvido que não deu SMS: o próximo aceso é novo. */
export function apagado(estado: Estado, aviso: Aviso): Estado {
  const grupo = estado.grupos[aviso.chave];
  return aviso.aceso || !grupo?.aceso ? estado : { ...estado, grupos: { ...estado.grupos, [aviso.chave]: { ...grupo, aceso: false } } };
}

const RELOGIO = new Intl.DateTimeFormat("pt-PT", {
  timeZone: "Africa/Luanda", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

/** Só ASCII, e menos de 160 caracteres: com um acento, o SMS parte-se em dois e paga-se a dobrar. */
function texto(aviso: Aviso, ambiente: string, qual: "novo" | "continua" | "resolvido", ultimo = false): string {
  const p = Object.fromEntries(RELOGIO.formatToParts(aviso.em).map((x) => [x.type, x.value]));
  const quando = `${p["day"]}/${p["month"]} ${p["hour"]}:${p["minute"]}`;
  const nome = aviso.nome.replaceAll("_", " ") + (aviso.job === null || !aviso.aceso ? "" : ` (${aviso.job})`);
  if (qual === "resolvido") return `KAMBA ${ambiente}: resolvido as ${quando}: ${nome}.`;
  const cauda = ultimo ? " ULTIMO SMS por agora: tecto atingido." : "";
  return `KAMBA ${ambiente} P1${qual === "continua" ? " CONTINUA" : ""}: ${nome}, desde ${quando}.${cauda}`;
}
