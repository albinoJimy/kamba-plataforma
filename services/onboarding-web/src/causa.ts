/**
 * Porque é que este serviço não chegou a outro (KAM-628).
 *
 * Os clientes HTTP do painel e do guia traduzem uma falha para «indisponível», que é o que o dono pode ler. A causa
 * perdia-se aí: um 503 ao dono não dizia se a ligação foi recusada, se passou o tempo ou se o outro lado respondeu mal.
 * Aqui escreve-se **antes** de o cliente a traduzir, à volta do `fetch`, da leitura do corpo e da credencial, e o erro
 * segue como veio: nenhum cliente muda de comportamento.
 *
 * **Só códigos de listas fechadas, um estado HTTP ou o nome de uma classe.** Nunca a mensagem de um erro, o endereço, um
 * cabeçalho ou o corpo, que é por onde vinham um telefone, um NIF ou um segredo.
 */

import { classeDe, type Logger } from "@kamba/core-ts/logger";

/** Os serviços a que este chama. É a primeira parte do `error_code`. */
export type ServicoChamado = "com" | "agr" | "lote" | "gwy";

export const OUTCOME_SEM_RESPOSTA = "servico_sem_resposta";

/** Os códigos do sistema, do TLS e do `undici` que se escrevem. Um código fora daqui escreve-se pela classe do erro. */
const CODIGOS = new Set([
  "ECONNREFUSED", "ECONNRESET", "ECONNABORTED", "EHOSTUNREACH", "ENETUNREACH", "ENOTFOUND", "EAI_AGAIN", "EPIPE",
  "ETIMEDOUT", "EADDRNOTAVAIL", "EMFILE",
  "CERT_HAS_EXPIRED", "DEPTH_ZERO_SELF_SIGNED_CERT", "ERR_TLS_CERT_ALTNAME_INVALID", "SELF_SIGNED_CERT_IN_CHAIN",
  "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
  "UND_ERR_CONNECT_TIMEOUT", "UND_ERR_HEADERS_TIMEOUT", "UND_ERR_BODY_TIMEOUT", "UND_ERR_SOCKET",
]);

/**
 * As respostas que são do pedido, e não do serviço: o dono escreveu um valor que não serve, o recurso não existe, mudou
 * entretanto ou passou um limite. O COM responde ainda 400 a um valor e 403 a um recurso de outra loja
 * (`ESTADO_POR_ERRO`), e o `gwy` 400 a um registo da Meta que não serve; nos outros, um 400 é um defeito nosso.
 */
const DO_PEDIDO: Readonly<Record<ServicoChamado, ReadonlySet<number>>> = {
  com: new Set([400, 403, 404, 409, 422, 429]),
  gwy: new Set([400, 404, 409, 422, 429]),
  agr: new Set([404, 409, 422, 429]),
  lote: new Set([404, 409, 422, 429]),
};

/** As falhas do `fetch` que não trazem um código, pela mensagem **exacta**. A mensagem nunca se escreve. */
const SEM_CODIGO: ReadonlyMap<string, string> = new Map([
  ["bad port", "porta_recusada"], // O 10080 do KAM-595.
  ["unexpected redirect", "redireccao_recusada"],
]);

/** O que o `AbortSignal` lança é um `DOMException`, e só o `name` diz qual dos dois foi. */
const DO_RELOGIO = new Set(["TimeoutError", "AbortError"]);

/** O nome da classe, que vem do código. O `name` não serve: é um campo, e quem lança pode lá pôr texto. */
function classe(erro: unknown): string {
  if (erro instanceof DOMException && DO_RELOGIO.has(erro.name)) return erro.name;
  const nome = classeDe(erro) ?? "";
  return /^(?:[A-Z][a-z]+){1,6}$/.test(nome) && nome.length <= 60 ? nome : "desconhecido";
}

/** A causa de uma falha, num código. O `fetch` diz só `TypeError`, e a razão vem no `cause`. */
export function causaDaFalha(erro: unknown): string {
  const porque: unknown = erro instanceof Error && erro.cause instanceof Error ? erro.cause : erro;
  const codigo = (porque as { code?: unknown } | null | undefined)?.code;
  if (typeof codigo === "string" && CODIGOS.has(codigo)) return codigo;
  if (typeof codigo === "string" && codigo.startsWith("HPE_")) return "resposta_sem_http";
  return (porque instanceof Error ? SEM_CODIGO.get(porque.message) : undefined) ?? classe(porque);
}

/** O mesmo corpo em *stream*, que diz se caiu a meio. Só toca no original quando alguém o lê: o `json` continua a servir. */
function seguir(corpo: ReadableStream<Uint8Array>, caiu: (erro: unknown) => void): ReadableStream<Uint8Array> {
  let leitor: ReadableStreamDefaultReader<Uint8Array> | undefined;
  return new ReadableStream<Uint8Array>({
    async pull(controlo) {
      try {
        leitor ??= corpo.getReader();
        const { done, value } = await leitor.read();
        if (done) controlo.close();
        else controlo.enqueue(value);
      } catch (erro) {
        caiu(erro);
        controlo.error(erro);
      }
    },
    cancel: (motivo) => (leitor === undefined ? corpo.cancel(motivo) : leitor.cancel(motivo)),
  }, { highWaterMark: 0 });
}

/** O `fetch` e a leitura da credencial de um serviço, com a causa de cada falha no registo. */
export function comCausa(servico: ServicoChamado, log: Pick<Logger, "warn">, pedir: typeof fetch = fetch) {
  const escrever = (causa: string): void => log.warn({ outcome: OUTCOME_SEM_RESPOSTA, error_code: `${servico}.${causa}` });

  const buscar: typeof fetch = async (endereco, opcoes) => {
    let r: Response;
    try {
      r = await pedir(endereco, opcoes);
    } catch (erro) {
      escrever(causaDaFalha(erro));
      throw erro;
    }
    const doPedido = DO_PEDIDO[servico].has(r.status);
    if (!r.ok && !doPedido) {
      escrever(`http_${r.status}`);
      return r;
    }
    // Uma recusa que não se lê não veio de quem decide: é uma rota que falta, ou outro programa a responder.
    const doCorpo = (erro: unknown): void => escrever(r.ok ? `corpo.${causaDaFalha(erro)}` : `http_${r.status}`);
    for (const ler of ["json", "arrayBuffer"] as const) {
      const original = r[ler].bind(r) as () => Promise<unknown>;
      const comRegisto = async (): Promise<unknown> => {
        let lido: unknown;
        try {
          lido = await original();
        } catch (erro) {
          doCorpo(erro);
          throw erro;
        }
        // O COM diz em `erro` o que recusou, e em `error` que nem percebeu o pedido. O segundo é defeito nosso.
        if (servico === "com" && !r.ok && typeof (lido as { error?: unknown } | null)?.error === "string") escrever(`http_${r.status}`);
        return lido;
      };
      Object.defineProperty(r, ler, { value: comRegisto });
    }
    if (r.body !== null) Object.defineProperty(r, "body", { value: seguir(r.body, doCorpo) });
    return r;
  };

  /** Uma credencial que o cofre não dá também é não chegar ao outro serviço. */
  const credencial = (ler: () => Promise<string>) => async (): Promise<string> => {
    try {
      return await ler();
    } catch (erro) {
      escrever(`credencial.${causaDaFalha(erro)}`);
      throw erro;
    }
  };

  return { buscar, credencial };
}
