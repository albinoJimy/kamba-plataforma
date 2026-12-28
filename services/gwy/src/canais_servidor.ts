/**
 * Arranque do `gwy-canais`: o `POST /internal/channels`, num processo só dele (KAM-515).
 *
 * Corre na imagem do GWY e não é o GWY: o `server.ts` recebe a Internet, e este liga o
 * número de uma loja, com o que isso pede — a base como `kamba_batch`, a KEK dos *tokens*
 * e o *token* que os escreve no cofre. Enquanto foi um processo só (KAM-443), quem
 * tomasse o do *webhook* ficava com as três coisas.
 *
 * Por isso nenhum dos dois importa o outro, e o `server.ts` não alcança o `pg` nem o
 * `canais_internos.ts`: o `tests/fronteira.test.ts` percorre os `import`, e o
 * `tools/compose_prod/tests/test_webhook_sem_chaves.py` lê as variáveis de cada um.
 *
 * **Sem configuração, sai com 1.** Quando a rota vivia no processo do *webhook*, uma
 * variável em falta só podia desligá-la. Aqui não há mais nada para servir.
 */

import { serve } from "@hono/node-server";
import { instalar } from "@kamba/core-ts/logger";
import { EnvSecretProvider, Secrets, isAmbiente } from "@kamba/core-ts/secrets";

import { criarAppDosCanais } from "./canais.ts";
import { montarCanaisInternos } from "./canais_internos.ts";
import { SERVICE } from "./meta.ts";
import { repetirRegisto } from "./registo_dos_numeros.ts";
import { REF_DO_APP_SECRET } from "./segredos.ts";

const log = instalar(SERVICE);

/** A porta, só na rede interna. */
export const PORTA_DOS_CANAIS = 3016;
/**
 * Quanto se atende depois do `SIGTERM` (*proposta*, a mesma do `com`, KAM-459): na troca, quem
 * resolveu o nome há instantes ainda tem o endereço deste processo.
 */
const ATENDER_DEPOIS_DO_SINAL_MS = 10_000;
const VARIAVEL_DA_PORTA = "GWY_CANAIS_PORT";

function porta(): number {
  const bruto = (process.env[VARIAVEL_DA_PORTA] ?? "").trim();
  if (bruto === "") return PORTA_DOS_CANAIS;
  const valor = Number(bruto);
  if (!Number.isInteger(valor) || valor < 1 || valor > 65_535) throw new Error(`${VARIAVEL_DA_PORTA} inválida`);
  return valor;
}

async function principal(): Promise<void> {
  const ambiente = (process.env.KAMBA_AMBIENTE ?? "").trim();
  if (!isAmbiente(ambiente)) throw new Error("KAMBA_AMBIENTE inválida: tem de ser dev, staging ou prod");

  const provider = new EnvSecretProvider({ ambiente });
  const secrets = await Secrets.arrancar({
    servico: SERVICE,
    provider,
    // A credencial da rota não está aqui de propósito: a falta dela diz-se a seguir, pela etiqueta.
    obrigatorios: [REF_DO_APP_SECRET],
    aviso: () => log.warn({ outcome: "cofre_inacessivel_no_arranque" }),
  });
  const appSecret = await secrets.get(REF_DO_APP_SECRET); // kamba:secrets-inventory dinamico a constante REF_DO_APP_SECRET do segredos.ts e a dona do nome; alcanca meta_app_secret

  const internos = await montarCanaisInternos({ env: process.env, provider, appSecret, log });
  if (internos.canais === undefined) {
    // O porquê já saiu no registo, pela etiqueta do `montarCanaisInternos`.
    process.exitCode = 1;
    return;
  }

  const servidor = serve({
    fetch: criarAppDosCanais(internos.canais, log).fetch,
    hostname: process.env.HOST?.trim() || "127.0.0.1",
    port: porta(),
  });
  log.info({ outcome: "service_started" });

  const registo = internos.registar && repetirRegisto(internos.registar, log);

  await new Promise<void>((resolver) => {
    for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => resolver());
  });
  // O número por registar fica para o processo que entra: a tentativa está escrita na base.
  const registoParado = registo?.parar();
  await new Promise<void>((resolver) => setTimeout(resolver, ATENDER_DEPOIS_DO_SINAL_MS));
  // Um pedido a meio fala com a Meta e com o cofre: deixa-se acabar antes de fechar a base. O
  // tempo para isso é o `stop_grace_period` do compose, onde cabe o pior pedido.
  await new Promise<void>((resolver) => servidor.close(() => resolver()));
  await registoParado;
  await internos.fechar();
}

if (import.meta.main) {
  await principal();
}
