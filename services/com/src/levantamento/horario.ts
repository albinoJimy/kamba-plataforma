/**
 * O horário de um ponto de levantamento, e a partir de quando a encomenda está pronta (KAM-397).
 *
 * Sete textos, de segunda a domingo: vazio é fechado, senão um ou dois intervalos
 * (`08:00-12:30,14:00-18:00`), na hora de Luanda. É a forma da `platform.pickup_points`.
 *
 * ## Os minutos de preparação contam-se com a loja aberta
 *
 * Fora do horário, a conta começa na abertura; e o que falta quando a loja fecha
 * continua no intervalo seguinte. Uma encomenda que ficasse pronta à hora de fechar
 * só se levanta quando a loja volta a abrir, e é essa a hora que se diz.
 *
 * ## Um dia marcado vale mais do que o dia da semana (KAM-474)
 *
 * `2026-12-24/2026-12-26=08:00-12:00`: do primeiro ao último dia, os dois contados, com as
 * horas de um dia do horário. Sem horas, a loja fecha.
 */

/** `Africa/Luanda` é UTC+1 todo o ano. O mesmo desvio fixo do *renderer* do AGR. */
const DESVIO_DE_LUANDA_MS = 60 * 60_000;
const MINUTO_MS = 60_000;
const DIA_MIN = 24 * 60;

/** Até onde se procura uma abertura. Um horário com quinze minutos por semana não acaba nunca. */
const DIAS_A_PROCURAR = 60;
/** Uma previsão diz-se de cinco em cinco minutos. */
const PASSO_MIN = 5;

const HORA = "(?:[01][0-9]|2[0-3]):[0-5][0-9]";
const INTERVALO = `${HORA}-(?:${HORA}|24:00)`;
const FORMA_DO_DIA = new RegExp(`^(?:${INTERVALO}(?:,${INTERVALO})?)?$`);

type Intervalo = readonly [abre: number, fecha: number];

function minutos(hora: string): number {
  return Number(hora.slice(0, 2)) * 60 + Number(hora.slice(3));
}

function intervalos(dia: string): readonly Intervalo[] {
  return dia === "" ? [] : dia.split(",").map((i) => [minutos(i.slice(0, 5)), minutos(i.slice(6))] as const);
}

/** `true` se as horas de um dia têm a forma e a ordem da base. Vazio é fechado, e serve. */
export function horasValidas(dia: string): boolean {
  if (!FORMA_DO_DIA.test(dia)) return false;
  const horas = intervalos(dia).flat();
  return horas.every((h, i) => i === 0 || h > (horas[i - 1] as number));
}

/** `true` se são sete dias com a forma e a ordem da base, e a loja abre em algum. */
export function horarioValido(horario: readonly string[]): boolean {
  return (
    horario.length === 7 &&
    horario.some((dia) => dia !== "") &&
    horario.every(horasValidas)
  );
}

/** Um dia, ou dias seguidos, fora do horário da semana. As datas são `AAAA-MM-DD`, de Luanda. */
export interface PeriodoMarcado {
  readonly de: string;
  readonly ate: string;
  /** As de um dia do horário. Vazias, a loja fecha. */
  readonly horas: string;
}

/** Os dias contados num período, no máximo (*proposta*). É o do `pickup_points_dias_guardar`. */
export const DIAS_DE_UM_PERIODO = 60;

const lerPeriodo = (texto: string): PeriodoMarcado => ({
  de: texto.slice(0, 10),
  ate: texto.slice(11, 21),
  horas: texto.slice(22),
});
const escreverPeriodo = (p: PeriodoMarcado): string => `${p.de}/${p.ate}=${p.horas}`;

const dataDoDia = (dia: number): string => new Date(dia * DIA_MIN * MINUTO_MS).toISOString().slice(0, 10);
const diaDaData = (data: string): number => Date.parse(`${data}T00:00:00Z`) / (DIA_MIN * MINUTO_MS);

/** A data de Luanda de um instante. */
export function dataDeLuanda(agora: Date): string {
  return new Date(agora.getTime() + DESVIO_DE_LUANDA_MS).toISOString().slice(0, 10);
}

/** `true` se são duas datas que existem, por ordem, e o período cabe no limite. */
export function periodoValido(de: string, ate: string): boolean {
  // O `Date` do V8 aceita 30 de Fevereiro e dá 2 de Março: a volta tem de dar a mesma data.
  const existe = (data: string): boolean =>
    /^20[0-9]{2}-[0-9]{2}-[0-9]{2}$/.test(data) &&
    !Number.isNaN(diaDaData(data)) &&
    dataDoDia(diaDaData(data)) === data;
  return existe(de) && existe(ate) && de <= ate && diaDaData(ate) - diaDaData(de) < DIAS_DE_UM_PERIODO;
}

/** Os períodos que ainda não acabaram. */
export function porPassar(marcados: readonly string[], agora: Date): readonly string[] {
  const hoje = dataDeLuanda(agora);
  return marcados.filter((texto) => lerPeriodo(texto).ate >= hoje);
}

/**
 * Os dias marcados com um período a mais, ou a menos com as horas a `null`. O último a chegar
 * vale: de um período que já lá estava ficam só os dias que o novo não apanha.
 */
export function comPeriodo(
  marcados: readonly string[],
  { de, ate, horas }: Omit<PeriodoMarcado, "horas"> & { readonly horas: string | null },
): readonly string[] {
  const ficam = marcados.map(lerPeriodo).flatMap((p) => {
    if (p.ate < de || p.de > ate) return [p];
    return [
      { ...p, ate: dataDoDia(diaDaData(de) - 1) },
      { ...p, de: dataDoDia(diaDaData(ate) + 1) },
    ].filter((resto) => resto.de <= resto.ate);
  });
  if (horas !== null) ficam.push({ de, ate, horas });
  return ficam.map(escreverPeriodo).sort();
}

/** As horas de um dia: as marcadas, ou as do dia da semana. */
function horasDoDia(horario: readonly string[], marcados: readonly PeriodoMarcado[], dia: number): string {
  const data = dataDoDia(dia);
  const marcado = marcados.find((p) => p.de <= data && data <= p.ate);
  // O dia 0 da época foi uma quinta-feira, que nesta conta é o 3.
  return marcado === undefined ? (horario[(dia + 3) % 7] ?? "") : marcado.horas;
}

/** O dia a seguir a uma data. */
export const diaSeguinte = (data: string): string => dataDoDia(diaDaData(data) + 1);

/** O ponto está fechado nessa data, por um dia marcado ou pelo horário da semana? */
export function fechadoEm(
  ponto: { readonly horario: readonly string[]; readonly diasMarcados: readonly string[] },
  data: string,
): boolean {
  return horasDoDia(ponto.horario, ponto.diasMarcados.map(lerPeriodo), diaDaData(data)) === "";
}

/** O primeiro instante em que a encomenda pode ser levantada, ou `null` se não se consegue prever. */
export function prontoDesde(
  { horario, diasMarcados, preparacaoMin }: {
    readonly horario: readonly string[];
    readonly diasMarcados: readonly string[];
    readonly preparacaoMin: number;
  },
  agora: Date,
): Date | null {
  const marcados = diasMarcados.map(lerPeriodo);
  const aqui = Math.ceil((agora.getTime() + DESVIO_DE_LUANDA_MS) / MINUTO_MS / PASSO_MIN) * PASSO_MIN;
  const hoje = Math.floor(aqui / DIA_MIN);
  let falta = preparacaoMin;
  for (let dia = hoje; dia < hoje + DIAS_A_PROCURAR; dia += 1) {
    for (const [abre, fecha] of intervalos(horasDoDia(horario, marcados, dia))) {
      const inicio = Math.max(dia * DIA_MIN + abre, aqui);
      const fim = dia * DIA_MIN + fecha;
      if (inicio + falta < fim) return new Date((inicio + falta) * MINUTO_MS - DESVIO_DE_LUANDA_MS);
      falta -= Math.max(0, fim - inicio);
    }
  }
  return null;
}
