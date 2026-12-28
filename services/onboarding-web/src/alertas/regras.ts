/**
 * Que alertas dão um SMS, e o que ele diz (KAM-527).
 *
 * Só contas: sem relógio, sem disco e sem rede. Quem os tem é o `processo.ts`.
 *
 * O Alertmanager volta a chamar enquanto um P1 estiver aceso, e um SMS custa dinheiro. Junta no mesmo grupo todos os
 * alvos de um alerta (os processos do `alvo_em_baixo`, os tipos da fila de mortos), e aqui cada alvo tem a sua conta:
 *
 *     alvo aceso de novo     um SMS, com os que acenderam juntos
 *     ainda aceso            outro ao fim de `LEMBRAR_MS`, com todos os acesos
 *     resolvido e outra vez  só depois de `A_PISCAR_MS`; o Alertmanager volta a chamar, e então sai
 *     todos resolvidos       um SMS, se ainda sobrar lugar para o próximo aceso
 *
 * Os tectos são do alerta e do total, e contam 24 horas corridas, e não o dia: um dia novo à meia-noite dava o dobro
 * numa noite má. O último lugar é sempre de um alerta aceso, e o SMS diz que é o último.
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
  /** Quando saiu o último SMS que falou deste alvo aceso. */
  readonly ultimo: number;
}

/** O que se guarda entre reinícios. A chave de um envio é o alerta com o componente dele; a de um grupo leva também o alvo. */
export interface Estado {
  readonly envios: readonly { readonly chave: string; readonly em: number }[];
  readonly grupos: Readonly<Record<string, Grupo>>;
}

export const VAZIO: Estado = { envios: [], grupos: {} };

export interface Alvo {
  readonly chave: string;
  /** `null` se o alerta não tem alvo, ou se o nome dele não é um dos nossos. */
  readonly nome: string | null;
  /** O início mais recente: o de um incidente novo é posterior ao último SMS. */
  readonly em: number;
}

export interface Aviso {
  readonly chave: string;
  readonly nome: string;
  readonly aceso: boolean;
  /** Os acesos, ou os que se resolveram. Nunca vazio. */
  readonly alvos: readonly Alvo[];
}

/** A forma dos nomes das nossas regras. Nada mais do que chega entra no texto: a rede `ops` tem processos que recebem a Internet. */
export const NOME = /^[a-z][a-z_]{0,39}$/;
const ALVO = /^[a-z][a-z_.]{0,29}$/;

const objecto = (v: unknown): Readonly<Record<string, unknown>> => (typeof v === "object" && v !== null ? (v as Record<string, unknown>) : {});
const seForma = (v: unknown, forma: RegExp): string | null => (typeof v === "string" && forma.test(v) ? v : null);

/** O que o Alertmanager mandou, ou `null` se não é um P1 que se saiba ler. */
export function lerAviso(corpo: unknown): Aviso | null {
  const { status, alerts } = objecto(corpo);
  if ((status !== "firing" && status !== "resolved") || !Array.isArray(alerts)) return null;
  const aceso = status === "firing";
  // Num grupo aceso vêm também os que já se resolveram.
  const lidos = alerts.map(objecto).filter((a) => !aceso || a["status"] === "firing");
  const etiquetas = objecto(lidos[0]?.["labels"]);
  if (etiquetas["severity"] !== "P1") return null;
  const nome = seForma(etiquetas["alertname"], NOME) ?? "alerta_sem_nome_conhecido";
  const chave = `${nome}|${seForma(etiquetas["componente"], /^[a-z][a-z_-]{0,39}$/) ?? ""}`;
  const alvos = new Map<string, Alvo>();
  for (const a of lidos) {
    const { job, tipo } = objecto(a["labels"]);
    const em = Date.parse(String(a[aceso ? "startsAt" : "endsAt"]));
    const alvo = seForma(job ?? tipo, ALVO);
    const daqui = `${chave}|${alvo ?? ""}`;
    if (Number.isFinite(em)) alvos.set(daqui, { chave: daqui, nome: alvo, em: Math.max(em, alvos.get(daqui)?.em ?? em) });
  }
  return alvos.size === 0 ? null : { chave, nome, aceso, alvos: [...alvos.values()] };
}

/** O estado sem o que já não conta. */
export function podar(estado: Estado, agora: number): Estado {
  const envios = estado.envios.filter((e) => agora - e.em < JANELA_MS);
  const grupos = Object.fromEntries(Object.entries(estado.grupos).filter(([, g]) => agora - g.ultimo < (g.aceso ? JANELA_MS : A_PISCAR_MS)));
  return { envios, grupos };
}

const doGrupo = (estado: Estado, chave: string) => Object.entries(estado.grupos).filter(([c]) => c.startsWith(`${chave}|`));
const doAlerta = (estado: Estado, chave: string): number => estado.envios.filter((e) => e.chave === chave).length;

/** Há um tecto a calar SMS agora. */
export function noTecto(estado: Estado, agora: number): boolean {
  const { envios } = podar(estado, agora);
  return envios.length >= TECTO_TOTAL || envios.some((e) => envios.filter((o) => o.chave === e.chave).length >= TECTO_POR_ALERTA);
}

export type Decisao =
  | { readonly enviar: true; readonly texto: string; readonly ditos: readonly Alvo[] }
  | { readonly enviar: false; readonly porque: "repetido" | "tecto" };

export function decidir(antes: Estado, aviso: Aviso, ambiente: string, agora: number): Decisao {
  const estado = podar(antes, agora);
  const { alvos } = aviso;
  const sobram = Math.min(TECTO_POR_ALERTA - doAlerta(estado, aviso.chave), TECTO_TOTAL - estado.envios.length);
  if (!aviso.aceso) {
    // Quem não soube que acendeu não precisa de saber que apagou.
    if (!doGrupo(estado, aviso.chave).some(([, g]) => g.aceso)) return { enviar: false, porque: "repetido" };
    return sobram > 1 ? { enviar: true, texto: texto(aviso, alvos, ambiente, "resolvido"), ditos: [] } : { enviar: false, porque: "tecto" };
  }
  // Um silêncio no Alertmanager esconde-nos o resolvido: um início depois do último SMS é outro incidente.
  const continua = (a: Alvo): boolean => (estado.grupos[a.chave]?.aceso ?? false) && a.em <= estado.grupos[a.chave]!.ultimo;
  const passou = (a: Alvo): boolean => {
    const grupo = estado.grupos[a.chave];
    return grupo === undefined || agora - grupo.ultimo >= (continua(a) ? LEMBRAR_MS : A_PISCAR_MS);
  };
  const porDizer = alvos.filter(passou);
  if (porDizer.length === 0) return { enviar: false, porque: "repetido" };
  if (sobram < 1) return { enviar: false, porque: "tecto" };
  const novos = porDizer.filter((a) => !continua(a));
  const ditos = novos.length > 0 ? novos : alvos;
  return { enviar: true, texto: texto(aviso, ditos, ambiente, novos.length > 0 ? "novo" : "continua", sobram === 1), ditos };
}

/** Depois de um SMS que saiu e falou destes alvos. */
export function comEnvio(estado: Estado, aviso: Aviso, ditos: readonly Alvo[], agora: number): Estado {
  const contado = comIncerto(estado, aviso, agora);
  return { ...contado, grupos: { ...estado.grupos, ...Object.fromEntries(ditos.map((a) => [a.chave, { aceso: true, ultimo: agora }])) } };
}

/** Sem saber se saiu: conta para o tecto, e o alerta fica por avisar, para a chamada seguinte tentar outra vez. */
export function comIncerto(estado: Estado, aviso: Aviso, agora: number): Estado {
  return { ...estado, envios: [...estado.envios, { chave: aviso.chave, em: agora }] };
}

/** Os alvos do alerta que já não vêm acesos ficam apagados, mesmo que nenhum SMS o diga: o próximo aceso é novo. */
export function apagado(estado: Estado, aviso: Aviso): Estado {
  const acesos = new Set(aviso.aceso ? aviso.alvos.map((a) => a.chave) : []);
  const idos = doGrupo(estado, aviso.chave).filter(([chave, g]) => g.aceso && !acesos.has(chave));
  return idos.length === 0 ? estado : { ...estado, grupos: { ...estado.grupos, ...Object.fromEntries(idos.map(([c, g]) => [c, { ...g, aceso: false }])) } };
}

const RELOGIO = new Intl.DateTimeFormat("pt-PT", {
  timeZone: "Africa/Luanda", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

/** Só ASCII, e até 160 caracteres: com um acento, o SMS parte-se em dois e paga-se a dobrar. */
function texto(aviso: Aviso, alvos: readonly Alvo[], ambiente: string, qual: "novo" | "continua" | "resolvido", ultimo = false): string {
  const instantes = alvos.map((a) => a.em);
  const p = Object.fromEntries(RELOGIO.formatToParts(aviso.aceso ? Math.min(...instantes) : Math.max(...instantes)).map((x) => [x.type, x.value]));
  const quando = `${p["day"]}/${p["month"]} ${p["hour"]}:${p["minute"]}`;
  const nome = aviso.nome.replaceAll("_", " ");
  if (qual === "resolvido") return `KAMBA ${ambiente}: resolvido as ${quando}: ${nome}.`;
  const primeiro = alvos.find((a) => a.nome !== null)?.nome;
  // Um ponto no meio de um nome pode virar uma ligação no telefone.
  const alvo = primeiro === undefined ? "" : ` (${primeiro!.replaceAll(".", " ")}${alvos.length > 1 ? ` e mais ${Math.min(alvos.length - 1, 99)}` : ""})`;
  const cauda = ultimo ? " ULTIMO SMS: tecto atingido." : "";
  return `KAMBA ${ambiente} P1${qual === "continua" ? " CONTINUA" : ""}: ${nome}${alvo}, desde ${quando}.${cauda}`;
}
