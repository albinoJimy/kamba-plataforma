/**
 * Depois de repor uma cópia da base: repete os apagamentos feitos desde ela (KAM-576).
 *
 *     node services/onboarding-web/src/reaplicar_apagamentos.ts --copia-de 2027-01-10T03:00:00Z
 *
 * Lê o registo guardado fora do servidor, volta a pôr na base os pedidos que a cópia não tinha ou tinha por acabar, e
 * corre a volta do `onboarding-lote` até não haver mais que fazer. **Corre com os serviços parados e depois de se
 * reaplicarem as retenções legais** (`docs/runbooks/RB-K08-base-de-dados-e-restauro.md`): por isso não espera que as
 * conversas parem. Repetir não faz nada a mais.
 *
 * Sai com 0 quando não ficou nenhum por aplicar, 1 se falhou, e 3 se ficou algum à espera (diz quantos e porquê).
 */

import { parseArgs } from "node:util";

import { instalar, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import type { ApagamentoRegistado } from "@kamba/core-ts/storage/registo_de_apagamentos";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import pg from "pg";

import { APAGAMENTOS, portasDosApagamentos, SQL_POR_FECHAR, VARIAVEL_DO_APAGAMENTO, type PortasDosApagamentos } from "./lote/apagamentos.ts";
import { armazenamentoDoLote, lerConfiguracao, opcoesDoConjunto, VARIAVEL_DA_IDENTIDADE_DO_LOTE, verificarPapeis } from "./lote/processo.ts";
import { SERVICE } from "./meta.ts";

/** O pedido com o mesmo identificador, se a cópia não o tinha. Um que já lá está segue de onde a cópia o deixou. */
export const SQL_REPOR_PEDIDO = `
  INSERT INTO platform.dsar_requests (dsar_id, tenant_id, contact_id, tipo, estado, papel_kamba, recebido_at, prazo_dias, prazo_interno_at)
  VALUES ($1::uuid, $2::uuid, $3::uuid, 'eliminacao', 'recebido', $4, $5, $6::smallint, $7)
  ON CONFLICT DO NOTHING
  RETURNING dsar_id
`;

const VOLTAS = 20;
const ENTRE_VOLTAS_MS = 15_000;

/** Repõe os que começaram depois da cópia. Uma ficha que a cópia não tem também não voltou. */
export async function reporPedidos(app: ConjuntoDoLote, registados: readonly ApagamentoRegistado[], copiaDe: Date): Promise<number> {
  let repostos = 0;
  for (const a of registados) {
    if (a.comecouEm.getTime() <= copiaDe.getTime()) continue;
    const ligacao = await app.connect();
    try {
      const { rows } = await comTenant(ligacao, a.tenantId, () =>
        ligacao.query(SQL_REPOR_PEDIDO, [a.dsarId, a.tenantId, a.contactId, a.papel, a.recebidoEm, a.prazoDias, a.prazoEm]),
      );
      repostos += rows.length;
    } catch (erro) {
      if ((erro as { code?: string }).code !== "23503") throw erro;
    } finally {
      ligacao.release();
    }
  }
  return repostos;
}

/** Corre a volta até ao fim, e devolve os que ficaram, pelo motivo. */
export async function repetir(
  portas: PortasDosApagamentos,
  log: Pick<Logger, "info" | "warn" | "error">,
  esperar: () => Promise<unknown> = () => new Promise((r) => setTimeout(r, ENTRE_VOLTAS_MS)),
): Promise<Readonly<Record<string, number>>> {
  for (let n = 1; ; n += 1) {
    await APAGAMENTOS.volta({ ...portas, semEsperar: true }, portas.lote, log);
    const { rows } = await portas.lote.query(SQL_POR_FECHAR);
    const ficaram: Record<string, number> = {};
    for (const linha of rows as { espera_motivo: string | null }[]) {
      const motivo = linha.espera_motivo ?? "por_aplicar";
      ficaram[motivo] = (ficaram[motivo] ?? 0) + 1;
    }
    // O Chatwoot apaga numa fila, e um sítio pode falhar de passagem; os outros motivos não mudam sozinhos.
    if ((ficaram["por_aplicar"] ?? 0) + (ficaram["falha"] ?? 0) === 0 || n === VOLTAS) return ficaram;
    await esperar();
  }
}

async function principal(): Promise<void> {
  const log = instalar(SERVICE);
  const { values } = parseArgs({ options: { "copia-de": { type: "string" } } });
  const copiaDe = new Date(values["copia-de"] ?? "");
  if (Number.isNaN(copiaDe.getTime())) throw new Error("falta --copia-de com o instante da copia reposta (ISO 8601)");
  const config = lerConfiguracao(process.env);
  const urlDaIdentidade = process.env[VARIAVEL_DA_IDENTIDADE_DO_LOTE]?.trim();
  if (!urlDaIdentidade) throw new Error(`falta a ${VARIAVEL_DA_IDENTIDADE_DO_LOTE}`);
  const conjuntos = [config.urlDoLote, config.urlDaApp, urlDaIdentidade].map(
    (url, i) => new pg.Pool({ ...opcoesDoConjunto(url, i === 1 ? "app" : "lote"), application_name: "reaplicar-apagamentos" }),
  );
  const [lote, app, identidades] = conjuntos as [pg.Pool, pg.Pool, pg.Pool];
  try {
    await verificarPapeis(lote, app);
    const portas = await portasDosApagamentos({
      lote: lote as never,
      app: app as never,
      identidades: identidades as never,
      base: new EnvSecretProvider({ ambiente: config.ambiente }),
      armazenamento: () => armazenamentoDoLote({ ambiente: config.ambiente, env: process.env }),
      ambiente: config.ambiente,
      // Quem corre este comando já o decidiu; o interruptor é o da volta automática.
      env: { ...process.env, [VARIAVEL_DO_APAGAMENTO]: "ligada" },
      log,
    });
    if (portas === null) throw new Error("o apagamento esta por configurar: ver o registo");
    if (portas.fora === null) throw new Error("sem o registo guardado fora do servidor nao se sabe quem se apagou depois da copia");
    const repostos = await reporPedidos(app as never, await portas.fora.ler(), copiaDe);
    const ficaram = await repetir(portas, log);
    process.stdout.write(`${JSON.stringify({ pedidos_repostos: repostos, por_fechar: ficaram })}\n`);
    if (Object.keys(ficaram).length > 0) process.exitCode = 3;
  } finally {
    await Promise.allSettled(conjuntos.map((c) => c.end()));
  }
}

if (import.meta.main) {
  principal()
    .catch((erro: unknown) => {
      process.stderr.write(`${erro instanceof Error ? erro.message : "erro desconhecido"}\n`);
      process.exitCode = 1;
    })
    .finally(() => process.exit());
}
