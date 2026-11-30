/**
 * O Graph falso como processo (KAM-265).
 *
 *     node src/servidor.ts [--porta P] [--endereco IP] [--semente S]
 *
 * É o que a imagem do *compose* de dev corre, e o que o `cli.ts graph` chama. Fica
 * num ficheiro próprio para a imagem não levar o resto do CLI: daqui só se importa
 * o `graph.ts` e a semente, e nada de `node_modules`.
 *
 * **Escuta em `127.0.0.1` sem `--endereco`**, e o `0.0.0.0` do contentor escreve-se
 * no `Dockerfile`.
 *
 * **A semente é diferente em cada arranque**, ao contrário da dos outros comandos: os
 * `wamid` saem dela, e a `outbound_messages` tem `UNIQUE (wamid)`. Com uma semente
 * fixa, um contentor reiniciado sobre a mesma base repetia o primeiro `wamid`.
 */

import { randomUUID } from "node:crypto";
import { isIPv4 } from "node:net";
import { parseArgs } from "node:util";

import { ENDERECO_POR_OMISSAO, GraphFalso } from "./graph.ts";
import { Gerador } from "./semente.ts";

/** Levanta o servidor com as opções do comando. Uma opção que não se conhece recusa. */
export async function arrancar(
  argv: readonly string[],
): Promise<{ readonly porta: number; readonly base: string; readonly fechar: () => Promise<void> }> {
  const { values } = parseArgs({
    args: [...argv],
    options: {
      porta: { type: "string", default: "0" },
      endereco: { type: "string", default: ENDERECO_POR_OMISSAO },
      semente: { type: "string", default: randomUUID() },
    },
  });
  const porta = Number(values.porta);
  if (values.porta.trim() === "" || !Number.isInteger(porta) || porta < 0 || porta > 65_535) {
    throw new Error(`--porta invalida: ${values.porta}`);
  }
  if (!isIPv4(values.endereco)) throw new Error(`--endereco tem de ser um IPv4: ${values.endereco}`);
  return new GraphFalso(new Gerador(`${values.semente}/graph`)).ouvir(porta, values.endereco);
}

if (import.meta.main) {
  // O processo é o 1 do contentor, e sem isto um `SIGTERM` não o pára.
  for (const sinal of ["SIGINT", "SIGTERM"] as const) process.on(sinal, () => process.exit(0));
  const { base } = await arrancar(process.argv.slice(2));
  process.stdout.write(`[KAM-265] graph falso em ${base}\n`);
}
