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

/** `true` se são sete dias com a forma e a ordem da base, e a loja abre em algum. */
export function horarioValido(horario: readonly string[]): boolean {
  return (
    horario.length === 7 &&
    horario.some((dia) => dia !== "") &&
    horario.every((dia) => {
      if (!FORMA_DO_DIA.test(dia)) return false;
      const horas = intervalos(dia).flat();
      return horas.every((h, i) => i === 0 || h > (horas[i - 1] as number));
    })
  );
}

/** O primeiro instante em que a encomenda pode ser levantada, ou `null` se não se consegue prever. */
export function prontoDesde(horario: readonly string[], preparacaoMin: number, agora: Date): Date | null {
  const aqui = Math.ceil((agora.getTime() + DESVIO_DE_LUANDA_MS) / MINUTO_MS / PASSO_MIN) * PASSO_MIN;
  const hoje = Math.floor(aqui / DIA_MIN);
  let falta = preparacaoMin;
  for (let dia = hoje; dia < hoje + DIAS_A_PROCURAR; dia += 1) {
    // O dia 0 da época foi uma quinta-feira, que nesta conta é o 3.
    for (const [abre, fecha] of intervalos(horario[(dia + 3) % 7] ?? "")) {
      const inicio = Math.max(dia * DIA_MIN + abre, aqui);
      const fim = dia * DIA_MIN + fecha;
      if (inicio + falta < fim) return new Date((inicio + falta) * MINUTO_MS - DESVIO_DE_LUANDA_MS);
      falta -= Math.max(0, fim - inicio);
    }
  }
  return null;
}
