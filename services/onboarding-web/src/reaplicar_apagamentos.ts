/**
 * Depois de repor uma cópia da base: repete os apagamentos que ela não tem (KAM-576).
 *
 *     node services/onboarding-web/src/reaplicar_apagamentos.ts
 *
 * Lê o registo guardado fora do servidor, todo, volta a pôr na base os pedidos que a cópia não tinha, e corre a volta do `onboarding-lote` até não haver mais que fazer. **Corre com os serviços parados e depois de se
 * reaplicarem as retenções legais** (`docs/runbooks/RB-K08-base-de-dados-e-restauro.md`): por isso não espera que as
 * conversas parem. Repetir não faz nada a mais.
 *
 * **Não pergunta de que hora é a cópia**: uma hora errada saltava alguém calado, e repetir o que ela já tem não faz nada. Um
 * registo vazio também é um erro, porque é o que um destino trocado mostra: `--registo-vazio` diz que é mesmo assim.
 *
 * Sai com 0 quando não ficou nenhum por aplicar, 1 se falhou, e 3 se ficou algum à espera (diz porquê).
 */

import { createHash } from "node:crypto";
import { parseArgs } from "node:util";

import { instalar, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import type { ApagamentoRegistado } from "@kamba/core-ts/storage/registo_de_apagamentos";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import { vigiarConjunto } from "@kamba/core-ts";
import pg from "pg";

import { APAGAMENTOS, portasDosApagamentos, SQL_POR_FECHAR, VARIAVEL_DO_APAGAMENTO, type PortasDosApagamentos } from "./lote/apagamentos.ts";
import { armazenamentoDoLote, lerConfiguracao, opcoesDoConjunto, VARIAVEL_DA_IDENTIDADE_DO_LOTE, verificarPapeis } from "./lote/processo.ts";
import { SERVICE } from "./meta.ts";

/**
 * O pedido com o mesmo identificador, se a cópia não o tinha. Um que já lá está segue de onde a cópia o deixou. `$8`: é a
 * ficha que pediu. As outras só levam um se ainda estiverem separadas e por apagar.
 */
export const SQL_REPOR_PEDIDO = `
  INSERT INTO platform.dsar_requests (dsar_id, tenant_id, contact_id, tipo, estado, papel_kamba, recebido_at, prazo_dias, prazo_interno_at)
  SELECT $1::uuid, $2::uuid, $3::uuid, 'eliminacao', 'recebido', $4, $5, $6::smallint, $7
   WHERE $8::boolean OR EXISTS (SELECT 1 FROM platform.contacts c
          WHERE c.tenant_id = $2::uuid AND c.contact_id = $3::uuid AND c.merged_into IS NULL AND c.erased_at IS NULL)
  ON CONFLICT DO NOTHING
  RETURNING dsar_id
`;

const VOLTAS = 20;
const ENTRE_VOLTAS_MS = 15_000;

/** O pedido da ficha `contactId` leva o identificador dele; o de cada uma das outras sai dos dois, e repetir dá o mesmo. */
export function idDoPedido(a: ApagamentoRegistado, ficha: string): string {
  if (ficha === a.contactId) return a.dsarId;
  const h = createHash("sha256").update(`${a.dsarId}:${ficha}`).digest("hex");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-8${h.slice(13, 16)}-8${h.slice(17, 20)}-${h.slice(20, 32)}`;
}

/** Repõe os que faltam, um por ficha: na cópia podem estar ainda separadas. Uma ficha que a cópia não tem não voltou. */
export async function reporPedidos(app: ConjuntoDoLote, registados: readonly ApagamentoRegistado[], log: Pick<Logger, "info">): Promise<number> {
  let repostos = 0;
  for (const a of registados) {
    for (const ficha of new Set([a.contactId, ...a.fichas])) {
      const ligacao = await app.connect();
      try {
        const { rows } = await comTenant(ligacao, a.tenantId, () =>
          ligacao.query(SQL_REPOR_PEDIDO, [idDoPedido(a, ficha), a.tenantId, ficha, a.papel, a.recebidoEm, a.prazoDias, a.prazoEm, ficha === a.contactId]),
        );
        repostos += rows.length;
        if (rows.length > 0) log.info({ outcome: "pedido_reposto", tenant_id: a.tenantId });
      } catch (erro) {
        if ((erro as { code?: string }).code !== "23503") throw erro;
      } finally {
        ligacao.release();
      }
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

/** O que falta para correr, pelo código que sai no registo. */
class FaltaError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

async function principal(log: Logger): Promise<void> {
  const { values } = parseArgs({ options: { "registo-vazio": { type: "boolean", default: false } } });
  const config = lerConfiguracao(process.env);
  const urlDaIdentidade = process.env[VARIAVEL_DA_IDENTIDADE_DO_LOTE]?.trim();
  if (!urlDaIdentidade) throw new FaltaError("sem_identidade");
  const lote = new pg.Pool(opcoesDoConjunto(config.urlDoLote, "lote"));
  const app = new pg.Pool(opcoesDoConjunto(config.urlDaApp, "app"));
  const identidades = new pg.Pool(opcoesDoConjunto(urlDaIdentidade, "lote"));
  vigiarConjunto(lote, "ligacao_perdida", log);
  vigiarConjunto(app, "ligacao_perdida", log);
  vigiarConjunto(identidades, "ligacao_perdida", log);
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
    if (portas === null) throw new FaltaError("apagamento_por_configurar");
    if (portas.fora === null) throw new FaltaError("sem_registo_fora");
    const registados = await portas.fora.ler();
    if (registados.length === 0 && !values["registo-vazio"]) throw new FaltaError("registo_vazio");
    await reporPedidos(app as never, registados, log);
    const ficaram = await repetir(portas, log);
    for (const motivo of Object.keys(ficaram)) log.warn({ outcome: "apagamentos_por_fechar", error_code: motivo });
    log.info({ outcome: "apagamentos_repetidos" });
    if (Object.keys(ficaram).length > 0) process.exitCode = 3;
  } finally {
    await Promise.allSettled([lote, app, identidades].map((c) => c.end()));
  }
}

if (import.meta.main) {
  const log = instalar(SERVICE);
  principal(log)
    .catch((erro: unknown) => {
      log.error({ outcome: "reaplicar_falhou", error_code: erro instanceof FaltaError ? erro.code : erro instanceof Error ? erro.name : "desconhecido" });
      process.exitCode = 1;
    })
    .finally(() => process.exit());
}
