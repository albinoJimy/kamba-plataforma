/**
 * O que se guarda de um erro técnico na base, **sem a mensagem dele** (KAM-456).
 *
 * A mensagem pode citar dados de clientes: o PostgreSQL repete o valor que recusa
 * («invalid input syntax for type uuid: "…"») e o `JSON.parse` cita um pedaço do
 * texto que não leu. As duas colunas que a guardavam, `events_dlq.erro` e
 * `evt_acoes.resultado`, ficam semanas na base e lêem-se na listagem da operação.
 *
 * Ficam a classe, o SQLSTATE quando o erro é da base, e a primeira linha
 * **nossa** da pilha: chegam para ir direito ao sítio, e nenhum dos três vem de quem escreveu.
 */

import { classeDe } from "../logger/index.ts";
import { codigoComClasse } from "../logger/politica.ts";

/** O código, antes da classe: `erro_tecnico:TypeError`. */
export const ERRO_TECNICO = "erro_tecnico";

/** As classes do SQLSTATE; os `E2BIG` e `EPIPE` do Node também têm cinco sinais. */
const SQLSTATE = /^(?:[0-9][0-9A-Z]|F0|HV|P0|XX)[0-9A-Z]{3}$/;
/** `ficheiro.ts:120` no fim de uma linha da pilha; o directório não interessa. */
const LUGAR = /^\s+at .*?([A-Za-z_][\w.-]{0,60}\.[cm]?[jt]s):([0-9]{1,5}):[0-9]+\)?$/;
/** O condutor da base e as outras bibliotecas: o erro nasce lá, e quem o causou é nosso. */
const DE_FORA = /[\\/]node_modules[\\/](?!.*@kamba[\\/+])|\bnode:/;

function lugarDe(erro: Error): string | null {
  const { stack, message } = erro;
  if (typeof stack !== "string") return null;
  // A pilha começa pela mensagem, que pode imitar uma linha dela. Corta-se antes de
  // procurar; se já não estiver lá inteira, não se sabe onde acaba e não se procura.
  const inicio = stack.indexOf(message);
  if (inicio === -1) return null;
  for (const linha of stack.slice(inicio + message.length).split("\n")) {
    const achado = DE_FORA.test(linha) ? null : LUGAR.exec(linha);
    if (achado !== null) return `${achado[1]}:${achado[2]}`;
  }
  return null;
}

/** `erro_tecnico:<Classe>[ sqlstate=<código>][ em <ficheiro>:<linha>]`. Nunca a mensagem. */
export function erroSemMensagem(erro: unknown): string {
  let texto = String(codigoComClasse(ERRO_TECNICO, classeDe(erro)));
  if (!(erro instanceof Error)) return texto;
  const { code } = erro as { code?: unknown };
  if (typeof code === "string" && SQLSTATE.test(code)) texto += ` sqlstate=${code}`;
  const lugar = lugarDe(erro);
  return lugar === null ? texto : `${texto} em ${lugar}`;
}
