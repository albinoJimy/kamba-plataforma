/**
 * A saída de uma loja, do lado do lote (KAM-098): o que o painel do dono pergunta e pede, na app da rota interna.
 *
 * ```text
 * POST /interno/encerramento/estado        em que ponto está o pedido da loja
 * POST /interno/encerramento/cancelar      cancela-o, até ao D7
 * POST /interno/encerramento/gerar         pede outra geração dos dados
 * POST /interno/encerramento/pacote        o ZIP dos dados, em fluxo
 * POST /interno/encerramento/certificado   o certificado de eliminação
 * POST /interno/encerramento/entregue      por onde o dono o recebeu
 * ```
 *
 * **Todas lêem o `tenant_id` do corpo**, que o painel tira da sessão: a barreira é a credencial do lote, que
 * se confere antes (`interno.ts`), como na do comprovativo. Nenhuma abre um encerramento: isso é da `/abrir`, com as
 * duas provas. Quem tiver a credencial e um tenant pode cancelar o pedido dele ou ler-lhe o pacote.
 */

import { Readable } from "node:stream";

import { Hono, type Context } from "hono";

import {
  CANAIS_DA_ENTREGA,
  PedidoError,
  PortaSemAdaptadorError,
  cancelarPedido,
  certificadoDaSaida,
  certificadoEntregue,
  certificadosPorEntregar,
  type Certificado,
  estadoDaSaida,
  fecharOPainelSeTrocou,
  pacoteDaSaida,
  pedirNovaExportacao,
  type CanalDaEntrega,
  type CanalDaMeta,
} from "@kamba/core-ts/offboarding";
import { ObjectoInexistenteError, type StorageProvider } from "@kamba/core-ts/storage";

import type { Logger } from "@kamba/core-ts/logger";

import { CABECALHO_DO_LOTE } from "./interno.ts";
import { CAMINHO_DO_CERTIFICADO, SaidaRecusadaError, type Saida } from "../saida/contrato.ts";

type Cliente = Parameters<typeof estadoDaSaida>[0];

/** O conjunto do `kamba_batch`, só com o que aqui se usa. */
interface Ligacoes {
  connect(): Promise<{ query: unknown; release(erro?: Error): void }>;
}

/** Uma ligação só deste pedido. A que ficou a meio de uma transacção não volta ao conjunto. */
async function comUmaLigacao<T>(lote: Ligacoes, trabalho: (bd: Cliente) => Promise<T>): Promise<T> {
  const l = await lote.connect();
  let estragada: Error | undefined;
  try {
    return await trabalho(l as unknown as Cliente);
  } catch (erro) {
    estragada = erro instanceof Error ? erro : new Error("a saida falhou");
    throw erro;
  } finally {
    l.release(estragada);
  }
}

async function escreverAEntrega(o: { readonly lote: Ligacoes; readonly app: Ligacoes }, tenantId: string, canal: CanalDaEntrega, agora: Date) {
  // Primeiro o painel: se a marca falhar a seguir, nada se apagou, e a entrega volta a tentar-se.
  await comUmaLigacao(o.app, (bd) => fecharOPainelSeTrocou(bd, tenantId));
  await comUmaLigacao(o.lote, (bd) => certificadoEntregue(bd, tenantId, canal, agora));
}

export function saidaDoLote(o: {
  readonly lote: Ligacoes;
  /** O conjunto do `kamba_app`, para fechar o painel de uma loja que mudou de dono. */
  readonly app: Ligacoes;
  /** Para religar o canal num cancelamento. */
  readonly canal: CanalDaMeta;
  /** Lê-se só quando alguém pede o pacote: sem armazenamento, o resto responde. */
  readonly armazenamento: () => Pick<StorageProvider, "get">;
  readonly relogio?: () => Date;
}): Saida {
  const agora = o.relogio ?? ((): Date => new Date());

  const comLigacao = <T>(trabalho: (bd: Cliente) => Promise<T>): Promise<T> => comUmaLigacao(o.lote, trabalho);
  /** Um «não» do domínio passa a recusa. O resto sobe. */
  async function ouRecusa<T>(trabalho: (bd: Cliente) => Promise<T>): Promise<T> {
    try {
      return await comLigacao(trabalho);
    } catch (erro) {
      if (erro instanceof PedidoError) throw new SaidaRecusadaError(erro.message);
      throw erro;
    }
  }

  return {
    estado: (tenantId) => comLigacao((bd) => estadoDaSaida(bd, tenantId, agora())),
    cancelar: async (tenantId) => {
      await ouRecusa((bd) => cancelarPedido(bd, { tenantId, canal: o.canal, agora: agora() }));
    },
    gerar: (tenantId) => ouRecusa((bd) => pedirNovaExportacao(bd, tenantId, agora())),
    async pacote(tenantId) {
      const key = await comLigacao((bd) => pacoteDaSaida(bd, tenantId));
      if (key === null) return null;
      // A ligação já voltou ao conjunto: um ZIP grande não a prende.
      try {
        const corpo = await o.armazenamento().get({ tenantId }, { key, tamanho: 0, sha256: "" });
        return Readable.toWeb(Readable.from(corpo)) as ReadableStream<Uint8Array>;
      } catch (erro) {
        // A purga começou entre a pergunta e a leitura.
        if (erro instanceof ObjectoInexistenteError) return null;
        throw erro;
      }
    },
    certificado: (tenantId) => comLigacao((bd) => certificadoDaSaida(bd, tenantId)),
    entregue: (tenantId, canal) => escreverAEntrega(o, tenantId, canal, agora()),
  };
}

/** O endereço do `onboarding-web` na rede `app`. É o do KAM-531. */
export const VARIAVEL_DO_WEB = "KAMBA_ONBOARDING_WEB_URL";

/** Pede ao `onboarding-web`, que tem a chave do email e a caixa, que mande um certificado. */
export type MandarCertificado = (tenantId: string, documento: Certificado) => Promise<"enviado" | "sem_email">;

export function certificadoPeloWeb(o: { readonly base: string; readonly credencial: string; readonly buscar?: typeof fetch }): MandarCertificado {
  return async (tenantId, documento) => {
    const r = await (o.buscar ?? fetch)(`${o.base}${CAMINHO_DO_CERTIFICADO}`, {
      method: "POST",
      headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: o.credencial },
      body: JSON.stringify({ tenant_id: tenantId, documento }),
      redirect: "error",
      // Acima do tecto da caixa, que é de 15 s: desistir antes dava por não mandado o que saiu.
      signal: AbortSignal.timeout(30_000),
    });
    if (r.status === 200) return "enviado";
    if (r.status === 409) return "sem_email";
    throw new Error(`http_${r.status}`);
  };
}

/**
 * Uma volta das entregas (critério 8). Uma loja que falhe não segura as outras, e volta a tentar-se daí a horas. Se o email
 * sai e a marca não, o dono recebe-o duas vezes: é o mesmo documento, e o contrário era dizer que recebeu sem ter recebido.
 * Sem email, o dono ainda o descarrega no painel, e o alerta da fase parada chama uma pessoa.
 */
export async function entregarCertificados(o: {
  readonly lote: Ligacoes;
  readonly app: Ligacoes;
  readonly mandar: MandarCertificado;
  readonly log: Pick<Logger, "info" | "warn">;
  readonly relogio?: () => Date;
}): Promise<void> {
  const agora = o.relogio ?? ((): Date => new Date());
  const falhou = (motivo: string): void => o.log.warn({ outcome: "certificado_por_entregar", error_code: motivo });
  const nome = (erro: unknown): string => (erro instanceof Error ? erro.name : "desconhecido");
  try {
    for (const { tenantId, documento } of await comUmaLigacao(o.lote, (bd) => certificadosPorEntregar(bd, agora()))) {
      try {
        if ((await o.mandar(tenantId, documento)) === "sem_email") {
          falhou("sem_email");
          continue;
        }
        await escreverAEntrega(o, tenantId, "email", agora());
        o.log.info({ outcome: "certificado_entregue" });
      } catch (erro) {
        falhou(nome(erro));
      }
    }
  } catch (erro) {
    falhou(nome(erro));
  }
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Monta-as na app interna. Sem a saída, respondem 503. As funções vão no fim: o X-01 dá a cada rota a última declarada antes dela. */
export function rotasDaSaida(saida: Saida | null): Hono {
  const app = new Hono();

  app.post("/interno/encerramento/estado", (c) => comLoja(c, saida, async (s, t) => c.json({ saida: await s.estado(t) }, 200)));
  app.post("/interno/encerramento/cancelar", (c) =>
    comLoja(c, saida, async (s, t) => {
      await s.cancelar(t);
      return c.json({ feito: true }, 200);
    }),
  );
  app.post("/interno/encerramento/gerar", (c) =>
    comLoja(c, saida, async (s, t) => {
      await s.gerar(t);
      return c.json({ feito: true }, 200);
    }),
  );
  app.post("/interno/encerramento/pacote", (c) =>
    comLoja(c, saida, async (s, t) => {
      const zip = await s.pacote(t);
      if (zip === null) return c.json({ erro: "nao_encontrado" }, 404);
      return c.body(zip, 200, { "content-type": "application/zip", "cache-control": "no-store" });
    }),
  );
  app.post("/interno/encerramento/certificado", (c) =>
    comLoja(c, saida, async (s, t) => c.json({ certificado: await s.certificado(t) }, 200)),
  );
  app.post("/interno/encerramento/entregue", (c) =>
    comLoja(c, saida, async (s, t, corpo) => {
      const canal = corpo["canal"];
      if (!(CANAIS_DA_ENTREGA as readonly unknown[]).includes(canal)) return c.json({ erro: "pedido" }, 400);
      await s.entregue(t, canal as CanalDaEntrega);
      return c.json({ feito: true }, 200);
    }),
  );

  return app;
}

/** A loja do corpo, e as recusas iguais em todas. */
async function comLoja(
  c: Context,
  saida: Saida | null,
  trabalho: (saida: Saida, tenantId: string, corpo: Record<string, unknown>) => Promise<Response>,
): Promise<Response> {
  const lido: unknown = await c.req.json().catch(() => null);
  const corpo = (typeof lido === "object" && lido !== null ? lido : {}) as Record<string, unknown>;
  const tenantId = String(corpo["tenant_id"] ?? "").toLowerCase();
  if (!UUID.test(tenantId)) return c.json({ erro: "pedido" }, 400);
  if (saida === null) return c.json({ erro: "indisponivel" }, 503);
  try {
    return await trabalho(saida, tenantId, corpo);
  } catch (erro) {
    if (erro instanceof SaidaRecusadaError) return c.json({ erro: "estado" }, 409);
    if (erro instanceof PortaSemAdaptadorError) return c.json({ erro: "indisponivel" }, 503);
    throw erro;
  }
}
