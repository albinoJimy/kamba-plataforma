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
 *     todos resolvidos       um SMS ao fim de `ESPERAR_MS`, se ainda sobrar lugar para o próximo aceso
 *     volta antes disso      nada: é o mesmo incidente, e quem o recebeu nunca soube que tinha acabado
 *     volta depois disso     um SMS, mas só `A_PISCAR_MS` depois do último; o Alertmanager volta a chamar, e então sai
 *
 * A espera existe porque uma instalação tira as séries do Prometheus por uns minutos (KAM-578): o alerta apaga-se e volta sem
 * nada ter mudado, e cada volta custava dois SMS e metade do tecto dele. O preço é este: um incidente novo do mesmo alvo, a
 * menos de `ESPERAR_MS` do fim do anterior, passa por ele e só o lembrete o diz.
 *
 * Os tectos são do alerta e do total, e contam 24 horas corridas, e não o dia: um dia novo à meia-noite dava o dobro
 * numa noite má. O último lugar é sempre de um alerta aceso, e o SMS diz que é o último.
 */

const MINUTO = 60_000;
const HORA = 60 * MINUTO;

/** As seis são *proposta*. */
export const LEMBRAR_MS = 12 * HORA;
export const ESPERAR_MS = 15 * MINUTO;
export const A_PISCAR_MS = 30 * MINUTO;
export const JANELA_MS = 24 * HORA;
export const TECTO_POR_ALERTA = 4;
export const TECTO_TOTAL = 12;

export interface Grupo {
  readonly aceso: boolean;
  /** Apagou-se, e ainda nenhum SMS o disse. */
  readonly porDizer: boolean;
  /** Quando saiu o último SMS que falou deste alvo aceso. */
  readonly ultimo: number;
  /** A última vez que se soube dele aceso: a última chamada, ou a hora a que se apagou. */
  readonly visto: number;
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
  /** Os que se resolveram com outros ainda acesos. */
  readonly idos: readonly Alvo[];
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
  const todos = alerts.map(objecto);
  const lidos = todos.filter((a) => !aceso || a["status"] === "firing");
  const etiquetas = objecto(lidos[0]?.["labels"]);
  if (etiquetas["severity"] !== "P1") return null;
  const nome = seForma(etiquetas["alertname"], NOME) ?? "alerta_sem_nome_conhecido";
  const chave = `${nome}|${seForma(etiquetas["componente"], /^[a-z][a-z_-]{0,39}$/) ?? ""}`;
  const lerAlvos = (deles: typeof todos, hora: "startsAt" | "endsAt"): Alvo[] => {
    const alvos = new Map<string, Alvo>();
    for (const a of deles) {
      const { job, tipo } = objecto(a["labels"]);
      const em = Date.parse(String(a[hora]));
      const alvo = seForma(job ?? tipo, ALVO);
      const daqui = `${chave}|${alvo ?? ""}`;
      if (Number.isFinite(em)) alvos.set(daqui, { chave: daqui, nome: alvo, em: Math.max(em, alvos.get(daqui)?.em ?? em) });
    }
    return [...alvos.values()];
  };
  const alvos = lerAlvos(lidos, aceso ? "startsAt" : "endsAt");
  if (alvos.length === 0) return null;
  return { chave, nome, aceso, alvos, idos: aceso ? lerAlvos(todos.filter((a) => a["status"] === "resolved"), "endsAt") : [] };
}

/** O estado sem o que já não conta. */
export function podar(estado: Estado, agora: number): Estado {
  const envios = estado.envios.filter((e) => agora - e.em < JANELA_MS);
  const grupos = Object.fromEntries(Object.entries(estado.grupos).filter(([, g]) => g.aceso || g.porDizer ? agora - g.visto < JANELA_MS : agora - g.ultimo < A_PISCAR_MS));
  return { envios, grupos };
}

const doGrupo = (estado: Estado, chave: string) => Object.entries(estado.grupos).filter(([c]) => c.startsWith(`${chave}|`));
const doAlerta = (estado: Estado, chave: string): number => estado.envios.filter((e) => e.chave === chave).length;

/** Há um tecto a calar SMS agora. */
export function noTecto(estado: Estado, agora: number): boolean {
  const { envios } = podar(estado, agora);
  return envios.length >= TECTO_TOTAL || envios.some((e) => envios.filter((o) => o.chave === e.chave).length >= TECTO_POR_ALERTA);
}

const lugares = (estado: Estado, chave: string): number => Math.min(TECTO_POR_ALERTA - doAlerta(estado, chave), TECTO_TOTAL - estado.envios.length);

/**
 * O alvo aceso é o incidente que já se disse, e não outro.
 *
 * Um reinício do Prometheus ou do Alertmanager dá-lhe um início novo sem ele se ter apagado, e o Alertmanager só volta a
 * chamar de 15 em 15 min: daí a folga maior enquanto está aceso. Passada ela, houve um silêncio que nos escondeu o
 * resolvido, e é outro incidente.
 */
function continua(grupo: Grupo | undefined, a: Alvo): boolean {
  // Depois de dito o fim, o que vier é novo.
  if (grupo === undefined || !(grupo.aceso || grupo.porDizer)) return false;
  return a.em - grupo.visto < (grupo.aceso ? A_PISCAR_MS : ESPERAR_MS);
}

export type Decisao =
  | { readonly enviar: true; readonly texto: string; readonly ditos: readonly Alvo[] }
  | { readonly enviar: false; readonly porque: "repetido" | "tecto" };

/** Só para um aviso aceso. O resolvido espera, e quem o diz é o `porResolver`. */
export function decidir(antes: Estado, aviso: Aviso, ambiente: string, agora: number): Decisao {
  const estado = podar(antes, agora);
  const { alvos } = aviso;
  const porDizer = alvos.filter((a) => {
    const grupo = estado.grupos[a.chave];
    return grupo === undefined || agora - grupo.ultimo >= (continua(grupo, a) ? LEMBRAR_MS : A_PISCAR_MS);
  });
  if (porDizer.length === 0) return { enviar: false, porque: "repetido" };
  const sobram = lugares(estado, aviso.chave);
  if (sobram < 1) return { enviar: false, porque: "tecto" };
  const novos = porDizer.filter((a) => !continua(estado.grupos[a.chave], a));
  const ditos = novos.length > 0 ? novos : alvos;
  return { enviar: true, texto: texto(aviso.nome, ditos, ambiente, novos.length > 0 ? "novo" : "continua", sobram === 1), ditos };
}

export interface Resolvido {
  readonly chave: string;
  /** `null` se um tecto o cala. */
  readonly texto: string | null;
}

/** Um alerta com todos os alvos apagados há `ESPERAR_MS` e que ninguém disse que acabou, ou `null` se não há nenhum. */
export function porResolver(antes: Estado, ambiente: string, agora: number): Resolvido | null {
  const estado = podar(antes, agora);
  const chaves = new Set(Object.entries(estado.grupos).filter(([, g]) => g.porDizer).map(([c]) => c.slice(0, c.lastIndexOf("|"))));
  for (const chave of chaves) {
    const grupos = doGrupo(estado, chave).map(([, g]) => g);
    const fim = Math.max(...grupos.filter((g) => g.porDizer).map((g) => g.visto));
    if (grupos.some((g) => g.aceso) || agora - fim < ESPERAR_MS) continue;
    const nome = chave.slice(0, chave.indexOf("|"));
    return { chave, texto: lugares(estado, chave) > 1 ? texto(nome, [{ chave, nome: null, em: fim }], ambiente, "resolvido") : null };
  }
  return null;
}

/** Depois de um SMS que saiu e falou destes alvos. */
export function comEnvio(estado: Estado, aviso: Aviso, ditos: readonly Alvo[], agora: number): Estado {
  const dito: Grupo = { aceso: true, porDizer: false, ultimo: agora, visto: agora };
  return { ...comIncerto(estado, aviso.chave, agora), grupos: { ...estado.grupos, ...Object.fromEntries(ditos.map((a) => [a.chave, dito])) } };
}

/** Conta para o tecto e mais nada. Um aceso que não se sabe se saiu fica por avisar, para a chamada seguinte tentar outra vez. */
export function comIncerto(estado: Estado, chave: string, agora: number): Estado {
  return { ...estado, envios: [...estado.envios, { chave, em: agora }] };
}

/** O fim deste alerta já se disse, ou já não se vai dizer: o próximo aceso é novo. */
export function comFim(estado: Estado, chave: string): Estado {
  return { ...estado, grupos: { ...estado.grupos, ...Object.fromEntries(doGrupo(estado, chave).map(([c, g]) => [c, { ...g, porDizer: false }])) } };
}

/** O que o aviso diz de cada alvo já dito: continua aceso, ou apagou-se. Um incidente novo só entra pelo `comEnvio`. */
export function comVistos(estado: Estado, aviso: Aviso, agora: number): Estado {
  const acesos = new Map(aviso.aceso ? aviso.alvos.map((a) => [a.chave, a]) : []);
  const fins = new Map((aviso.aceso ? aviso.idos : aviso.alvos).map((a) => [a.chave, a.em]));
  const mudados = doGrupo(estado, aviso.chave).flatMap(([chave, g]): [string, Grupo][] => {
    const alvo = acesos.get(chave);
    if (alvo !== undefined) return continua(g, alvo) ? [[chave, { ...g, aceso: true, porDizer: false, visto: agora }]] : [];
    return g.aceso ? [[chave, { ...g, aceso: false, porDizer: true, visto: Math.min(fins.get(chave) ?? agora, agora) }]] : [];
  });
  return mudados.length === 0 ? estado : { ...estado, grupos: { ...estado.grupos, ...Object.fromEntries(mudados) } };
}

const RELOGIO = new Intl.DateTimeFormat("pt-PT", {
  timeZone: "Africa/Luanda", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

/** Só ASCII, e até 160 caracteres: com um acento, o SMS parte-se em dois e paga-se a dobrar. */
function texto(cru: string, alvos: readonly Alvo[], ambiente: string, qual: "novo" | "continua" | "resolvido", ultimo = false): string {
  const instantes = alvos.map((a) => a.em);
  const p = Object.fromEntries(RELOGIO.formatToParts(Math.min(...instantes)).map((x) => [x.type, x.value]));
  const quando = `${p["day"]}/${p["month"]} ${p["hour"]}:${p["minute"]}`;
  const nome = cru.replaceAll("_", " ");
  if (qual === "resolvido") return `KAMBA ${ambiente}: resolvido as ${quando}: ${nome}.`;
  const primeiro = alvos.find((a) => a.nome !== null)?.nome;
  // Um ponto no meio de um nome pode virar uma ligação no telefone.
  const alvo = primeiro === undefined ? "" : ` (${primeiro!.replaceAll(".", " ")}${alvos.length > 1 ? ` e mais ${Math.min(alvos.length - 1, 99)}` : ""})`;
  const cauda = ultimo ? " ULTIMO SMS: tecto atingido." : "";
  return `KAMBA ${ambiente} P1${qual === "continua" ? " CONTINUA" : ""}: ${nome}${alvo}, desde ${quando}.${cauda}`;
}
