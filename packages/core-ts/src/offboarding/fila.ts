/**
 * Os trabalhos da fila com o tenant que sai, removidos da Valkey (KAM-332,
 * critério 6): a porta `fila` da `PortasDaPurgaExterna`.
 *
 * As filas BullMQ descobrem-se pela chave `bull:<fila>:meta`, que o BullMQ
 * escreve no primeiro `add` de cada fila (`getOrSetMaxEvents`, lido na 6.3.11):
 * as `evt.<consumer>.p<n>`, a `agr-inbound` e as duas do COM, sem as listar aqui.
 * Um trabalho é do tenant pelo `tenant_id` dos dados, pelo `tenant_id` do
 * envelope dentro deles (o `tenantDoJob` da ponte), ou pelo `tenantId` dos
 * trabalhos do COM. Sai pelo `Queue.remove`, que o tira de todos os estados; um
 * trabalho a correr está trancado e não sai, e a unidade **falha** (a volta
 * seguinte tenta outra vez) em vez de o dar por removido.
 *
 * O `bullmq` e o `ioredis` carregam-se na chamada, e não ao importar o módulo:
 * quem importa `@kamba/core-ts/offboarding` não os carrega por isso.
 */

/** O prefixo das chaves do BullMQ: o de omissão, que nenhum produtor desta casa muda. */
export const PREFIXO_DO_BULLMQ = "bull";

/**
 * Os estados que se leem: todos os `JobState` do BullMQ 6, incluindo os concluídos e
 * falhados que a fila guarda. O 6 já não tem `paused`: numa fila pausada, os trabalhos
 * ficam em `waiting`.
 */
export const ESTADOS_DOS_TRABALHOS = [
  "active", "waiting", "waiting-children", "prioritized", "delayed", "completed", "failed",
] as const;

/** Quantos trabalhos se leem de cada vez, por estado. *Proposta*. */
export const LOTE_DA_FILA = 1_000;

/** Se os dados de um trabalho são do tenant. Pura. */
export function eDoTenant(dados: unknown, tenantId: string): boolean {
  if (typeof dados !== "object" || dados === null) return false;
  const d = dados as Record<string, unknown>;
  const envelope = typeof d.envelope === "object" && d.envelope !== null ? (d.envelope as Record<string, unknown>) : {};
  return d.tenant_id === tenantId || d.tenantId === tenantId || envelope.tenant_id === tenantId;
}

/** Um trabalho do tenant que não saiu (trancado por um *worker*, ou de um agendador). */
export class TrabalhoQueFicouError extends Error {
  override readonly name = "TrabalhoQueFicouError";
  constructor() {
    super("um trabalho do tenant ficou na fila");
  }
}

/**
 * A porta sobre a Valkey em `url`. Uma ligação por chamada, fechada no fim: corre
 * uma vez por tenant encerrado.
 *
 * shortcut: lê todos os trabalhos guardados de todas as filas (até 20 000
 * concluídos e falhados por fila, os `MANTER_*`) para achar os do tenant; revê-se
 * quando uma volta da purga passar do intervalo do ciclo do off-boarding.
 */
export function filaPelaValkey(url: string): { removerDoTenant(tenantId: string): Promise<number> } {
  return {
    async removerDoTenant(tenantId) {
      const [{ Queue }, { Redis }, { LIGACAO_QUE_FALHA_DEPRESSA, opcoesDaUrl }] = await Promise.all([
        import("bullmq"),
        import("ioredis"),
        import("../eventos/filas_bullmq.ts"),
      ]);
      // Sem a fila offline, um comando antes de a ligação estar pronta rejeita
      // («Stream isn't writeable», medido no gate 8): espera-se pelo `connect`,
      // que rejeita se a Valkey não responder, e a unidade falha.
      const cliente = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_FALHA_DEPRESSA, lazyConnect: true });
      cliente.on("error", () => {});
      try {
        await cliente.connect();
        const filas = new Set<string>();
        let cursor = "0";
        do {
          const [seguinte, chaves] = await cliente.scan(cursor, "MATCH", `${PREFIXO_DO_BULLMQ}:*:meta`, "COUNT", 1_000);
          cursor = seguinte;
          for (const chave of chaves) filas.add(chave.slice(PREFIXO_DO_BULLMQ.length + 1, -":meta".length));
        } while (cursor !== "0");

        let removidos = 0;
        for (const nome of filas) {
          const fila = new Queue(nome, { connection: cliente, prefix: PREFIXO_DO_BULLMQ, skipMetasUpdate: true });
          try {
            const doTenant = new Set<string>();
            for (let inicio = 0; ; inicio += LOTE_DA_FILA) {
              const trabalhos = await fila.getJobs([...ESTADOS_DOS_TRABALHOS], inicio, inicio + LOTE_DA_FILA - 1, true);
              if (trabalhos.length === 0) break;
              for (const t of trabalhos) if (t.id !== undefined && eDoTenant(t.data, tenantId)) doTenant.add(t.id);
            }
            for (const id of doTenant) {
              if ((await fila.remove(id)) === 1) removidos += 1;
              // 0 é um trabalho já aparado (saiu sozinho) ou trancado (ficou).
              else if ((await fila.getJob(id)) !== undefined) throw new TrabalhoQueFicouError();
            }
          } finally {
            await fila.close();
          }
        }
        return removidos;
      } finally {
        cliente.disconnect();
      }
    },
  };
}
