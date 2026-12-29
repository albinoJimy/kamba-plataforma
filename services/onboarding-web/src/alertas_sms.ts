/**
 * Arranque do `alertas-sms` (KAM-527): os P1 do Alertmanager, por SMS, ao telefone de quem opera.
 *
 *     node services/onboarding-web/src/alertas_sms.ts
 *
 * Corre na imagem do `onboarding-web`, que já traz a Kassala, e num processo só dele. Não abre a base nem a fila:
 * é por eles que os P1 tocam. O que o caminho não cobre está em `docs/runbooks/alertas-por-sms.md`.
 *
 * **Só em `staging`.** Em `prod` sai com 1: ligar lá é ordem do fundador. Sem a chave ou sem o número arranca na
 * mesma, com a `alertas_sms_pronto` a zero, para uma instalação não parar por causa disto.
 */

import { serve } from "@hono/node-server";
import { instalar } from "@kamba/core-ts/logger";
import { EnvSecretProvider, SecretAusenteError, type SecretProvider } from "@kamba/core-ts/secrets";
import { REF_DESTINOS, anelDaCredencial, numerosAutorizados, pedirNaKassala, transporteDaKassala } from "@kamba/core-ts/sms";

import { criarAlertas, criarApp, type Opcoes } from "./alertas/processo.ts";
import { SERVICE } from "./meta.ts";

const PORTA = 3017;
/** O volume só dele, no compose e no manifesto. */
const FICHEIRO = "/var/lib/alertas-sms/envios.json";

const log = instalar(SERVICE);

/** O primeiro número da lista autorizada é o do fundador, que a escreveu. Nunca se regista. */
export async function montarEnvio(cofre: SecretProvider, env: Readonly<Record<string, string | undefined>>): Promise<Opcoes["mandar"]> {
  try {
    const chaves = (await anelDaCredencial(cofre)).filter((c): c is string => c !== null);
    const lista = await cofre.get(REF_DESTINOS); // kamba:secrets-inventory dinamico a constante REF_DESTINOS do refs.ts e a dona do nome; alcanca sms_destinos_autorizados
    const numero = /^\+244(9\d{8})$/.exec(numerosAutorizados(lista)[0] ?? "")?.[1];
    if (numero === undefined) return null;
    const transporte = transporteDaKassala({ env });
    return (texto) => pedirNaKassala({ chaves, transporte }, numero, texto);
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
}

if (import.meta.main) {
  if ((process.env["KAMBA_AMBIENTE"] ?? "") !== "staging") {
    log.error({ outcome: "alertas_por_sms_so_em_staging" });
    process.exit(1);
  }
  const mandar = await montarEnvio(new EnvSecretProvider({ ambiente: "staging" }), process.env);
  if (mandar === null) log.error({ outcome: "alertas_por_sms_por_configurar" });
  const opcoes: Opcoes = { ambiente: "staging", mandar, ficheiro: FICHEIRO, log };
  const alertas = criarAlertas(opcoes);
  const app = criarApp(opcoes, alertas);
  const servidor = serve({ fetch: app.fetch, hostname: process.env["HOST"]?.trim() || "127.0.0.1", port: PORTA });
  log.info({ outcome: "service_started" });
  setInterval(() => void alertas.rever().catch(() => log.error({ outcome: "alertas_por_rever" })), 60_000).unref();
  // Um SMS a meio acaba antes de sair: o prazo da Kassala é de 15 s, e o de saída 30 s.
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => servidor.close());
}
