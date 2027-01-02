/**
 * O processo da página dos gestores (KAM-652): `node services/onboarding-web/src/gestao.ts`.
 *
 * Mais um processo da imagem do `onboarding-web`, noutra porta. **Nunca se põe na entrada pública**: só a rede privada o
 * alcança (KAM-653). Ligá-lo em produção é decisão do fundador. O arranque está em `./gestao/processo.ts`.
 *
 * Lê e prepara, e não decide: quem confere a assinatura e chama a base é o `gestao-porteiro.ts` (KAM-654). Sem o endereço
 * dele, mostra os casos e manda responder na consola. Os documentos dos registos pede-os ao `onboarding-web` (KAM-656).
 */

import { instalar } from "@kamba/core-ts/logger";

import { criarGestao } from "./gestao/app.ts";
import { documentosEm } from "./gestao/documentos.ts";
import { Entrada, registoNaBase, sitioDe } from "./gestao/entrada.ts";
import { leiturasDaBase } from "./gestao/leituras.ts";
import { porteiroEm } from "./gestao/porteiro.ts";
import { type Aberto, abrirBase, correr, exigir, listaDePessoas } from "./gestao/processo.ts";
import { SERVICE } from "./meta.ts";

const log = instalar(SERVICE);

async function montar(): Promise<Aberto> {
  const env = process.env;
  const pessoas = await listaDePessoas(env, log);
  const sitio = sitioDe(exigir(env, "KAMBA_GESTAO_ENDERECO"));
  const onde = env["KAMBA_GESTAO_PORTEIRO_URL"]?.trim();
  const documentos = env["KAMBA_GESTAO_DOCUMENTOS_URL"]?.trim();
  const base = await abrirBase(env, log, "KAMBA_GESTAO_DB_URL", "kamba_gestao", "gestao");
  const entrada = new Entrada({
    sitio, pessoas, escrever: registoNaBase(base),
    recusou: (porque) => log.warn({ outcome: "gestao_entrada_recusada", error_code: porque }),
  });
  const falhou = (nome: string): void => log.error({ outcome: "gestao_falhou", error_code: nome });
  const porteiro = onde ? porteiroEm(onde) : undefined;
  return { app: criarGestao({ ler: leiturasDaBase(base), entrada, porteiro, documentos: documentos ? documentosEm(documentos) : undefined, falhou }), fechar: () => base.end() };
}

if (import.meta.main) await correr({ log, porta: 3019, fechado: criarGestao({ ler: async () => [] }), montar });
