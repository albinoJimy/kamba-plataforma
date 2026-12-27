/**
 * O `LigadorDeCanal` por HTTP: o `POST /internal/channels` do GWY (KAM-016).
 *
 * O guia não troca o `code` — o *Handoff* do KAM-093 proíbe-o. Manda o que o
 * popup devolveu à rota interna do GWY, que troca, cifra, guarda no cofre e
 * subscreve; o *token* e o PIN nunca voltam por aqui. A tradução dos códigos é
 * a tabela do cabeçalho do `services/gwy/src/canais.ts`:
 *
 *     201  criado        200  repetido        429  lista_espera
 *     400, 401, 409, 502, 503 e o resto   recusado
 *
 * **O 409 é recusa e não repetição**: é o `phone_number_id` de outro tenant
 * (critério 4 do KAM-016), e a resposta não diz de quem — o guia passa a
 * `falhado` com `ligacao_recusada`.
 *
 * **Sem resposta é recusa também** (KAM-515): o GWY interno que não atende, ou que cai a
 * meio, dá `recusado` como o 502. Um erro a subir daqui deixava o guia em `es_concluido`,
 * de onde ninguém o tira, e a vaga presa. Se a ligação de uma loja nova chegou a
 * fazer-se, a tentativa seguinte recebe o 200 dela.
 *
 * **Vai com a credencial da rota** (KAM-443): a `gwy_canais_token`, no cabeçalho
 * `x-kamba-interno`. Lê-se do cofre a cada pedido, como a do lote.
 *
 * O GWY interno está na rede do compose e não é saída: o `egress.yaml` deste
 * serviço continua `destinos: []`, pela regra escrita nele.
 */

import type { LigadorDeCanal, ResultadoDaLigacao } from "@kamba/core-ts/guia";
import type { ResultadoDoEs } from "@kamba/core-ts/onboarding";

/** O cabeçalho da credencial: o `CABECALHO_DOS_CANAIS` do `services/gwy/src/canais.ts`. */
const CABECALHO_DOS_CANAIS = "x-kamba-interno";

/** O segredo da credencial, no cofre e no inventário. */
export const REF_DA_CREDENCIAL_DOS_CANAIS = "gwy_canais_token";

/** O `fetch` como porta, para os ensaios. */
export type Buscar = (url: string, init: RequestInit) => Promise<Response>;

export class LigadorPorHttp implements LigadorDeCanal {
  readonly #base: string;
  readonly #credencial: () => Promise<string>;
  readonly #buscar: Buscar;
  readonly #falhou: (erro: unknown) => void;

  constructor(
    base: string,
    credencial: () => Promise<string>,
    buscar: Buscar = fetch,
    falhou: (erro: unknown) => void = () => {},
  ) {
    this.#base = base.replace(/\/+$/, "");
    this.#credencial = credencial;
    this.#buscar = buscar;
    this.#falhou = falhou;
  }

  async ligar(entrada: ResultadoDoEs): Promise<ResultadoDaLigacao> {
    let resposta: Response;
    try {
      resposta = await this.#buscar(`${this.#base}/internal/channels`, {
        method: "POST",
        headers: { "content-type": "application/json", [CABECALHO_DOS_CANAIS]: await this.#credencial() },
        body: JSON.stringify(entrada),
      });
    } catch (erro) {
      this.#falhou(erro);
      return { desfecho: "recusado", tentativaId: null };
    }
    if (resposta.status === 429) return { desfecho: "lista_espera", tentativaId: null };
    if (resposta.status !== 200 && resposta.status !== 201) {
      return { desfecho: "recusado", tentativaId: null };
    }
    let id: unknown = null;
    try {
      id = ((await resposta.json()) as { onboarding_id?: unknown }).onboarding_id;
    } catch {
      id = null;
    }
    return {
      desfecho: resposta.status === 201 ? "criado" : "repetido",
      tentativaId: typeof id === "string" ? id : null,
    };
  }
}
