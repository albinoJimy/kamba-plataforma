/**
 * Arranque do `alertas-sms` (KAM-527): os P1 do Alertmanager, por SMS, ao telefone de quem opera.
 *
 *     node services/onboarding-web/src/alertas_sms.ts
 *
 * Corre na imagem do `onboarding-web`, que já traz o envio de SMS, e num processo só dele. Não abre a base nem a fila:
 * é por eles que os P1 tocam. O que o caminho não cobre está em `docs/runbooks/alertas-por-sms.md`.
 *
 * **Só em `staging` e em `prod`.** Em `staging`, sem a chave ou sem o número arranca na mesma, com a
 * `alertas_sms_pronto` a zero, para uma instalação não parar por causa disto. Em `prod` manda a `KAMBA_SMS_ENVIO`
 * (KAM-574): sem escolha sai com 1; `desligado` arranca, com a `alertas_sms_pronto` a zero; `ligado` sem a chave, sem
 * o número ou sem a autorização da APD sai com 1. Ligar lá é ordem do fundador.
 */

import { serve } from "@hono/node-server";
import { instalar } from "@kamba/core-ts/logger";
import { EnvSecretProvider, SecretAusenteError, type SecretProvider } from "@kamba/core-ts/secrets";
import { PerfilInvalidoError, REF_CREDENCIAL, REF_DESTINOS, REF_DESTINO_DOS_ALERTAS, SemFornecedorDeSmsError, agregadorDeSms, chavesNoCofre, envioEmProducao, fornecedorEscolhido, numerosAutorizados, pedirSms, transporteDeSms } from "@kamba/core-ts/sms";

import { criarAlertas, criarApp, type Opcoes } from "./alertas/processo.ts";
import { SERVICE } from "./meta.ts";

const PORTA = 3017;
/** O volume só dele, no compose e no manifesto. */
const FICHEIRO = "/var/lib/alertas-sms/envios.json";

const log = instalar(SERVICE);

/**
 * Em `staging`, o primeiro número da lista autorizada é o do fundador, que a escreveu. Em `prod` essa lista não existe,
 * e o número tem um segredo só dele (KAM-592). Nunca se regista.
 */
export async function montarEnvio(
  cofre: SecretProvider,
  env: Readonly<Record<string, string | undefined>>,
  destino: typeof REF_DESTINOS | typeof REF_DESTINO_DOS_ALERTAS = REF_DESTINOS,
): Promise<Opcoes["mandar"]> {
  try {
    const perfil = fornecedorEscolhido(env);
    const chaves = await chavesNoCofre(cofre, perfil);
    if (chaves.length === 0) return null;
    const lista = await cofre.get(destino); // kamba:secrets-inventory dinamico as constantes REF_DESTINOS e REF_DESTINO_DOS_ALERTAS do refs.ts sao as donas do nome; alcanca sms_destinos_autorizados e sms_alertas_destino
    const numero = /^\+244(9\d{8})$/.exec(numerosAutorizados(lista)[0] ?? "")?.[1];
    if (numero === undefined) return null;
    const transporte = transporteDeSms({ env, url: perfil.url });
    return (texto) => pedirSms({ perfil, chaves, transporte }, numero, texto);
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
}

/** Falta um valor com o envio ligado. O `ref` é o nome dele, e vai no registo; o valor nunca. */
export class FaltaNoCofreError extends Error {
  override readonly name = "FaltaNoCofreError";
  readonly ref: string;
  constructor(ref: string) {
    super(`envio ligado, e falta ou nao serve: ${ref}`);
    this.ref = ref;
  }
}

/** Em `prod`: `null` só com o envio desligado. Ligado e incompleto levanta, porque um alerta calado não se via. */
export async function envioDeProducao(env: Readonly<Record<string, string | undefined>>): Promise<Opcoes["mandar"]> {
  if (envioEmProducao(env) === "desligado") return null;
  agregadorDeSms({ ...env, KAMBA_AMBIENTE: "prod" });
  const perfil = fornecedorEscolhido(env);
  if (!env["KAMBA_SMS_APD_REF"]?.trim()) throw new FaltaNoCofreError("KAMBA_SMS_APD_REF");
  const cofre = new EnvSecretProvider({ ambiente: "prod", env: env as NodeJS.ProcessEnv });
  const mandar = await montarEnvio(cofre, env, REF_DESTINO_DOS_ALERTAS);
  if (mandar !== null) return mandar;
  throw new FaltaNoCofreError((await chavesNoCofre(cofre, perfil)).length === 0 ? REF_CREDENCIAL : REF_DESTINO_DOS_ALERTAS);
}

if (import.meta.main) {
  const ambiente = process.env["KAMBA_AMBIENTE"] ?? "";
  if (ambiente !== "staging" && ambiente !== "prod") {
    log.error({ outcome: "alertas_por_sms_so_em_staging_e_prod" });
    process.exit(1);
  }
  let mandar: Opcoes["mandar"] = null;
  if (ambiente === "staging") {
    try {
      mandar = await montarEnvio(new EnvSecretProvider({ ambiente }), process.env);
    } catch (erro) {
      // Um fornecedor por escolher ou mal escrito não pára uma instalação de `staging`: fica por configurar.
      if (!(erro instanceof SemFornecedorDeSmsError || erro instanceof PerfilInvalidoError)) throw erro;
      log.error({ outcome: "sms_fornecedor_invalido" });
    }
    if (mandar === null) log.error({ outcome: "alertas_por_sms_por_configurar" });
  } else {
    try {
      mandar = await envioDeProducao(process.env);
    } catch (erro) {
      log.error({ outcome: "alertas_por_sms_recusado", error_code: erro instanceof FaltaNoCofreError ? erro.ref : erro instanceof Error ? erro.name : "desconhecido" });
      process.exit(1);
    }
    if (mandar === null) log.info({ outcome: "alertas_por_sms_desligado" });
  }
  const opcoes: Opcoes = { ambiente, mandar, ficheiro: FICHEIRO, log };
  const alertas = criarAlertas(opcoes);
  const app = criarApp(opcoes, alertas);
  const servidor = serve({ fetch: app.fetch, hostname: process.env["HOST"]?.trim() || "127.0.0.1", port: PORTA });
  log.info({ outcome: "service_started" });
  setInterval(() => void alertas.rever().catch(() => log.error({ outcome: "alertas_por_rever" })), 60_000).unref();
  // Um SMS a meio acaba antes de sair: o prazo do pedido é de 15 s, e o de saída 30 s.
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => servidor.close());
}
