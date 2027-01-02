/**
 * O processo que confere as decisões da página dos gestores (KAM-654): `node services/onboarding-web/src/gestao-porteiro.ts`.
 *
 * Só a página o chama, pela rede da base. Quem lá chegar sem a assinatura de uma pessoa da lista não consegue nada. O que faz está em `./gestao/porteiro.ts`, e o arranque em `./gestao/processo.ts`.
 */

import { codigoDaBase, instalar } from "@kamba/core-ts/logger";

import { sitioDe } from "./gestao/entrada.ts";
import { criarPorteiro } from "./gestao/porteiro.ts";
import { type Aberto, abrirBase, correr, exigir, listaDePessoas } from "./gestao/processo.ts";
import { SERVICE } from "./meta.ts";

const log = instalar(SERVICE);

async function montar(): Promise<Aberto> {
  const env = process.env;
  const pessoas = await listaDePessoas(env, log);
  const sitio = sitioDe(exigir(env, "KAMBA_GESTAO_ENDERECO"));
  const base = await abrirBase(env, log, "KAMBA_GESTAO_PORTEIRO_DB_URL", "kamba_gestao_porteiro", "onboarding-gestao-porteiro");
  const app = criarPorteiro({
    sitio, pessoas, base,
    dizer: (que, codigo) => {
      if (que === "decidiu") log.info({ outcome: "gestao_decisao", error_code: codigo });
      else if (que === "recusou") log.warn({ outcome: "gestao_decisao_recusada", error_code: codigo });
      else log.error({ outcome: "gestao_decisao_falhou", error_code: codigoDaBase(codigo) });
    },
  });
  return { app, fechar: () => base.end() };
}

if (import.meta.main) await correr({ log, porta: 3020, fechado: criarPorteiro(null), montar });
