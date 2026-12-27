/**
 * O atendimento de uma loja, à mão (KAM-448). Corre no contentor do
 * `onboarding-lote`, onde já estão o *token* da Platform API do Chatwoot e o de
 * escrita do projecto dos segredos:
 *
 *     node services/onboarding-web/src/atendimento.ts ligar     --tenant <uuid>
 *     node services/onboarding-web/src/atendimento.ts verificar [--tenant <uuid>]
 *     node services/onboarding-web/src/atendimento.ts retirar   --tenant <uuid>
 *
 * O passo a passo está em `docs/runbooks/atendimento-de-uma-loja.md`. **Nenhum
 * segredo entra por argumento nem sai no ecrã**: escreve pelo *logger*, uma linha
 * por facto, e de uma falha diz a classe, porque a mensagem de um terceiro pode
 * citar o pedido.
 *
 * Códigos: 0 feito ou completo, 1 falta alguma coisa ou falhou, 2 recusado.
 */

import { randomBytes } from "node:crypto";
import { parseArgs } from "node:util";

import { sairQuandoCair } from "@kamba/core-ts";
import {
  LigacaoRecusadaError,
  ProvisionadorDoChatwoot,
  codigoDoErro,
  ligarAtendimento,
  retirarSegredos,
  verificarAtendimento,
  type ClienteSql,
} from "@kamba/core-ts/hnd";
import { Logger } from "@kamba/core-ts/logger";
import { EnvSecretProvider, cofreDeEscritaDoAtendimento, isAmbiente, type CofreDaLigacao } from "@kamba/core-ts/secrets";
import pg from "pg";

const FORMA_DO_TENANT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** As lojas que já existem e ainda não se encerraram. Lê-se como `kamba_batch`. */
export const SQL_LOJAS_POR_CONFERIR = `
  SELECT id::text AS id FROM platform.tenants WHERE estado <> 'encerrado' AND deleted_at IS NULL ORDER BY id
`;

export interface PortasDoComando {
  /** `null`: não há *token* de escrita neste processo. */
  readonly cofre: CofreDaLigacao | null;
  /** **Uma** ligação do `kamba_app`. */
  readonly naApp: <T>(trabalho: (bd: ClienteSql) => Promise<T>) => Promise<T>;
  readonly lojas: () => Promise<readonly string[]>;
  readonly provisionador: (tenantId: string) => Promise<Parameters<typeof ligarAtendimento>[0]["provisionador"]>;
  readonly log: Pick<Logger, "info" | "error">;
}

export async function correr(argumentos: readonly string[], p: PortasDoComando): Promise<0 | 1 | 2> {
  let passo: string | undefined;
  let tenant: string | undefined;
  try {
    const lido = parseArgs({ args: [...argumentos], options: { tenant: { type: "string" } }, allowPositionals: true });
    passo = lido.positionals.length === 1 ? lido.positionals[0] : undefined;
    tenant = lido.values.tenant?.toLowerCase();
  } catch {
    // Um argumento a mais pode ser um segredo colado por engano: não se repete no ecrã.
  }
  const valido = passo === "verificar" ? tenant === undefined || FORMA_DO_TENANT.test(tenant) : FORMA_DO_TENANT.test(tenant ?? "");
  if (!valido || !["ligar", "verificar", "retirar"].includes(passo ?? "")) {
    p.log.error({ outcome: "atendimento_recusado", error_code: "argumentos" });
    return 2;
  }
  const { cofre } = p;
  if (cofre === null) {
    p.log.error({ outcome: "atendimento_recusado", error_code: "sem_token_de_escrita" });
    return 2;
  }
  const daLoja = tenant === undefined ? {} : { tenant_id: tenant };
  try {
    if (passo === "verificar") return await verificar(p, cofre, tenant);
    const tenantId = tenant as string;
    if (passo === "retirar") {
      await p.naApp((bd) => retirarSegredos({ bd, cofre, tenantId }));
      p.log.info({ tenant_id: tenantId, outcome: "atendimento_segredos_retirados" });
      return 0;
    }
    const provisionador = await p.provisionador(tenantId);
    const r = await p.naApp((bd) => ligarAtendimento({ bd, cofre, provisionador, tenantId }));
    p.log.info({ tenant_id: tenantId, outcome: `atendimento_conta_${r.conta}` });
    for (const familia of r.gravados) p.log.info({ tenant_id: tenantId, outcome: `${familia}_gravado` });
    return await verificar(p, cofre, tenantId);
  } catch (erro) {
    if (erro instanceof LigacaoRecusadaError) {
      p.log.error({ ...daLoja, outcome: "atendimento_recusado", error_code: erro.motivo });
      return 2;
    }
    p.log.error({ ...daLoja, outcome: "atendimento_falhou", error_code: codigoDoErro(erro) });
    return 1;
  }
}

async function verificar(p: PortasDoComando, cofre: CofreDaLigacao, tenant: string | undefined): Promise<0 | 1> {
  const lojas = tenant === undefined ? await p.lojas() : [tenant];
  let codigo: 0 | 1 = 0;
  for (const tenantId of lojas) {
    const faltas = await p.naApp((bd) => verificarAtendimento({ bd, cofre, tenantId }));
    if (faltas.length > 0) codigo = 1;
    if (faltas.length === 0) p.log.info({ tenant_id: tenantId, outcome: "atendimento_completo" });
    for (const falta of faltas) p.log.error({ tenant_id: tenantId, outcome: "atendimento_em_falta", error_code: falta });
  }
  if (lojas.length === 0) p.log.info({ outcome: "atendimento_sem_lojas" });
  return codigo;
}

function exigir(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`falta ${nome}`);
  return valor;
}

async function comLigacao<T>(log: Logger, url: string, trabalho: (bd: pg.Client) => Promise<T>): Promise<T> {
  const bd = new pg.Client({ connectionString: url, application_name: "onboarding-lote:atendimento", connectionTimeoutMillis: 10_000 });
  sairQuandoCair(bd, "ligacao_do_atendimento_caiu", log);
  await bd.connect();
  try {
    return await trabalho(bd);
  } finally {
    await bd.end().catch(() => {});
  }
}

async function principal(log: Logger): Promise<number> {
  const ambiente = exigir("KAMBA_AMBIENTE");
  if (!isAmbiente(ambiente)) throw new Error("KAMBA_AMBIENTE fora de dev/staging/prod");
  const base = new EnvSecretProvider({ ambiente });
  return correr(process.argv.slice(2), {
    cofre: await cofreDeEscritaDoAtendimento({ base, env: process.env }),
    naApp: (trabalho) => comLigacao(log, exigir("KAMBA_LOTE_APP_DB_URL"), (bd) => trabalho(bd as unknown as ClienteSql)),
    lojas: () =>
      comLigacao(log, exigir("KAMBA_LOTE_DB_URL"), async (bd) =>
        (await bd.query<{ id: string }>(SQL_LOJAS_POR_CONFERIR)).rows.map((l) => l.id),
      ),
    provisionador: async (tenantId) =>
      new ProvisionadorDoChatwoot({
        base: exigir("KAMBA_CHATWOOT_URL"),
        tokenDaPlataforma: await base.get("chatwoot_platform_token"),
        urlDeSaida: `${exigir("KAMBA_HND_CALLBACK_URL").replace(/\/+$/, "")}/hnd/callback/${tenantId}`,
        // Só para o Chatwoot aceitar o utilizador (maiúscula e dígito): entra-se sempre pelo token.
        palavraPasseDoUtilizador: async () => `Aa1-${randomBytes(24).toString("base64url")}`,
      }),
    log,
  });
}

if (import.meta.main) {
  const log = new Logger("onboarding-lote");
  principal(log)
    .then((codigo) => {
      process.exitCode = codigo;
    })
    .catch((erro: unknown) => {
      log.error({ outcome: "atendimento_falhou", error_code: codigoDoErro(erro) });
      process.exitCode = 1;
    });
}
