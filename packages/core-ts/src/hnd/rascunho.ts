/**
 * O rascunho do concierge no Chatwoot e a decisão do operador (KAM-377).
 *
 * Duas metades, nos dois sentidos da fronteira:
 *
 * 1. **O `postDraft`.** O AGR manda o rascunho e a última mensagem do cliente ao
 *    `POST /internal/rascunho` do anfitrião do HND, que os põe numa nota privada na
 *    conversa do contacto (`ClienteDoChatwoot.publicarRascunho`). A nota leva a marca do
 *    `draft_id`, e é por ela que a repetição do nó não dá uma segunda nota.
 * 2. **A decisão.** O operador responde com uma **nota privada** que começa por um comando
 *    (decisão D1 do fundador): `/aprovar`, `/editar <motivo> <texto>` ou `/rejeitar <motivo>`.
 *    O *callback* do *agent bot* traz essa nota; o HND acha o rascunho `pendente` mais
 *    recente da conversa e chama o `POST /internal/draft-decision` do AGR, com os dois
 *    cabeçalhos da retoma (`retoma.ts`). Responde ao operador com outra nota privada.
 *
 * **Uma nota privada nunca chega ao cliente** (o `lerAcontecimento` filtra-as), e o envio do
 * rascunho aprovado é do AGR, pelo `{draft_id}:send` do Outbound: este módulo não envia nada.
 *
 * Os textos das notas são para o operador e não para o cliente, e foram aprovados pelo fundador
 * a 2026-12-20 (D4).
 */

import { CABECALHO_INTERNO } from "../agr/contrato.ts";
import { ATRIBUTO_DA_CONVERSA, ATRIBUTO_DO_HANDOFF, type Corpo } from "./eventos.ts";
import { CABECALHO_DO_BOT, tenantDoThread } from "./retoma.ts";

/** A rota do AGR que recebe a decisão (KAM-114). */
export const CAMINHO_DA_DECISAO = "/internal/draft-decision";

/** O tecto de um texto: o do AGR (`TEXTO_MAXIMO`) e o do corpo de uma mensagem da Graph. */
export const TECTO_DO_TEXTO = 4_096;

/** O tecto de um pedido ao AGR, o mesmo de uma tentativa da retoma. */
export const ESPERA_DA_DECISAO_MS = 10_000;

/**
 * Os motivos de lista fechada (`maquina.MOTIVOS` do AGR e o `CHECK` da `0024`). **Proposta**,
 * calibra-se no KAM-109. Há um ensaio de paridade com a lista do AGR.
 */
export const MOTIVOS_DO_RASCUNHO = [
  "tom",
  "preco_errado",
  "stock_errado",
  "fora_de_ambito",
  "deveria_ir_a_humano",
  "outro",
] as const;
export type MotivoDoRascunho = (typeof MOTIVOS_DO_RASCUNHO)[number];

/** Os desfechos da rota (`maquina.DESFECHOS` do AGR). */
export type DesfechoDaDecisao = "decidido" | "repetido" | "recusado";

export type Comando =
  | { readonly decisao: "aprovado" }
  | { readonly decisao: "editado"; readonly motivo: MotivoDoRascunho; readonly texto: string }
  | { readonly decisao: "rejeitado"; readonly motivo: MotivoDoRascunho };

/** A marca do rascunho na nota: é por ela que a publicação é idempotente. */
export function marcaDoRascunho(draftId: string): string {
  return `[rascunho ${draftId}]`;
}

/** A nota que o operador vê (aprovada pelo fundador, D4). */
export function notaDoRascunho(r: { readonly draftId: string; readonly texto: string; readonly pergunta?: string }): string {
  return [
    "Rascunho do assistente — ainda NÃO foi enviado ao cliente.",
    ...(r.pergunta ? [`Cliente: «${r.pergunta}»`] : []),
    `Rascunho: «${r.texto}»`,
    "Para decidir, responda com uma nota privada:",
    "/aprovar",
    "/editar <motivo> <texto novo>",
    "/rejeitar <motivo>",
    `Motivos: ${MOTIVOS_DO_RASCUNHO.join(", ")}`,
    marcaDoRascunho(r.draftId),
  ].join("\n");
}

/** As notas com que o HND responde ao operador (aprovadas pelo fundador, D4). */
export const RESPOSTAS_AO_OPERADOR = {
  aprovado: "Aprovado: a mensagem vai sair para o cliente.",
  editado: "Editado: sai o texto novo.",
  rejeitado: "Rejeitado: nada sai para o cliente.",
  repetido: "Este rascunho já tinha sido decidido.",
  sem_pendente: "Não há rascunho pendente nesta conversa.",
  invalido: "Comando por perceber. Use /aprovar, /editar <motivo> <texto> ou /rejeitar <motivo>.",
  numero_livre: "Atenção: o texto editado tem um número que não está nos dados do turno.",
  falhou: "A decisão não chegou ao assistente. Tente outra vez daqui a pouco.",
} as const;

const COMANDO = /^\/(aprovar|editar|rejeitar)(?:\s+(\S+))?(?:\s+([\s\S]*))?$/;

/**
 * Lê o comando de uma nota. `null` quando a nota não é um comando (uma nota qualquer do
 * operador, que se ignora); `"invalido"` quando começa por um dos três e não se percebe.
 */
export function lerComando(conteudo: string): Comando | "invalido" | null {
  const texto = conteudo.trim();
  if (!/^\/(aprovar|editar|rejeitar)\b/.test(texto)) return null;
  const m = COMANDO.exec(texto);
  if (m === null) return "invalido";
  const [, verbo, motivo, resto] = m;
  const resto_ = (resto ?? "").trim();
  if (verbo === "aprovar") return motivo === undefined ? { decisao: "aprovado" } : "invalido";
  if (!(MOTIVOS_DO_RASCUNHO as readonly string[]).includes(motivo ?? "")) return "invalido";
  if (verbo === "rejeitar") {
    return resto_ === "" ? { decisao: "rejeitado", motivo: motivo as MotivoDoRascunho } : "invalido";
  }
  if (resto_ === "" || resto_.length > TECTO_DO_TEXTO) return "invalido";
  return { decisao: "editado", motivo: motivo as MotivoDoRascunho, texto: resto_ };
}

/** Uma nota privada de um agente numa conversa do concierge. */
export interface NotaDoOperador {
  /** O `id` da conversa no provedor, para responder. */
  readonly externalId: string;
  /** O `conversation_id` KAMBÁ, do atributo da conversa. */
  readonly conversationId: string;
  readonly conteudo: string;
  /** O `id` da nota no provedor: o rascunho decidido tem de ter sido publicado antes dela. */
  readonly mensagemId: number | null;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function objecto(v: unknown): Corpo | null {
  return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Corpo) : null;
}

/**
 * A nota do operador num *callback* já autenticado, ou `null`.
 *
 * Só `message_created`, privada, `outgoing`, de um utilizador e **não** do *agent bot* (as
 * nossas próprias notas também chegam aqui, e responder-lhes era um ciclo), numa conversa com
 * o atributo do concierge e **sem** o da passagem.
 */
export function lerNotaDoOperador(corpo: Corpo): NotaDoOperador | null {
  if (corpo["event"] !== "message_created") return null;
  if (corpo["private"] !== true || corpo["message_type"] !== "outgoing") return null;
  const remetente = objecto(corpo["sender"]);
  if (remetente === null || remetente["type"] === "agent_bot") return null;
  const conversa = objecto(corpo["conversation"]) ?? {};
  const atributos = objecto(conversa["custom_attributes"]) ?? {};
  const conversationId = atributos[ATRIBUTO_DA_CONVERSA];
  if (typeof conversationId !== "string" || !UUID.test(conversationId)) return null;
  if (atributos[ATRIBUTO_DO_HANDOFF] !== undefined) return null;
  const id = conversa["id"];
  const externalId = typeof id === "number" ? String(id) : typeof id === "string" ? id : "";
  const conteudo = corpo["content"];
  if (externalId === "" || typeof conteudo !== "string") return null;
  return { externalId, conversationId, conteudo, mensagemId: typeof corpo["id"] === "number" ? corpo["id"] : null };
}

/** O pedido ao AGR: os campos da rota e mais nenhum. */
export interface PedidoDeDecisao {
  readonly threadId: string;
  readonly draftId: string;
  readonly comando: Comando;
}

export interface OpcoesDaDecisao {
  readonly agr: string;
  /** `x-kamba-interno`, lida a cada pedido (o segredo roda). */
  readonly credencial: () => Promise<string> | string;
  /** `x-kamba-hnd-bot`: o `secret` do *agent bot* do *tenant* (§3.32). */
  readonly segredoDoBot: (tenantId: string) => Promise<string> | string;
  readonly buscar?: typeof fetch;
}

/** O AGR não tratou a decisão (rede, 401, 400, 503, 5xx): o operador repete. */
export class DecisaoIndisponivelError extends Error {
  /** O código HTTP, ou `null` quando foi a rede (o `codigoDoErro` lê-o). */
  readonly estado: number | null;
  constructor(motivo: string, estado: number | null = null) {
    super(`o AGR nao tratou a decisao do rascunho (${motivo})`);
    this.name = "DecisaoIndisponivelError";
    this.estado = estado;
  }
}

/**
 * Fecha as opções num `decidir(pedido)`. **Uma tentativa**: quem repete é o operador, que vê a
 * nota `falhou`, e a repetição é segura porque o CAS do AGR é idempotente por `draft_id`.
 */
export function clienteDaDecisao(
  opcoes: OpcoesDaDecisao,
): (pedido: PedidoDeDecisao) => Promise<{ desfecho: DesfechoDaDecisao; numeroLivre: boolean }> {
  return async (pedido) => {
    const tenantId = tenantDoThread(pedido.threadId);
    if (tenantId === null) throw new DecisaoIndisponivelError("thread_id_sem_tenant");
    const { comando } = pedido;
    const corpo: Record<string, string> = {
      thread_id: pedido.threadId,
      draft_id: pedido.draftId,
      decisao: comando.decisao,
      ...(comando.decisao === "aprovado" ? {} : { motivo: comando.motivo }),
      ...(comando.decisao === "editado" ? { texto: comando.texto } : {}),
    };
    let resposta: Response;
    try {
      resposta = await (opcoes.buscar ?? fetch)(`${opcoes.agr}${CAMINHO_DA_DECISAO}`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          [CABECALHO_INTERNO]: await opcoes.credencial(),
          [CABECALHO_DO_BOT]: await opcoes.segredoDoBot(tenantId),
        },
        body: JSON.stringify(corpo),
        signal: AbortSignal.timeout(ESPERA_DA_DECISAO_MS),
      });
    } catch (erro) {
      throw new DecisaoIndisponivelError((erro as Error).name || "rede");
    }
    const lido = (await resposta.json().catch(() => null)) as Record<string, unknown> | null;
    const desfecho = lido?.["outcome"];
    if (resposta.status === 404 && desfecho === "recusado") return { desfecho, numeroLivre: false };
    if (resposta.status === 200 && (desfecho === "decidido" || desfecho === "repetido")) {
      return { desfecho, numeroLivre: lido?.["numero_livre"] === true };
    }
    throw new DecisaoIndisponivelError(`http_${resposta.status}`, resposta.status);
  };
}
