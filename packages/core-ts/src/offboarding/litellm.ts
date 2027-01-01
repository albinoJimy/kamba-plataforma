/**
 * O adaptador do LiteLLM: a chave virtual do tenant apagada no proxy, para a
 * revogação do off-boarding (KAM-233, critério 2), e procurada e criada, para o
 * passo `chave_llm` da saga (KAM-530).
 *
 * O corpo do `/key/generate` é o do `infra/llm/chaves.py`, e o ensaio
 * confronta os dois. **O erro dele não cita a resposta**: o 400 de uma chave mal
 * formada ecoa parte dela (medido no KAM-250).
 *
 * ## Sempre pelo alias
 *
 * As chaves dos tenants nascem pelo `infra/llm/chaves.py provisionar` (KAM-030)
 * ou pela saga (`aliasDoTenant`), as duas com o alias `tenant-<uuid>`. A fase
 * `revogacao` apaga **sempre** pelo alias (`revogarDoTenant`): o identificador
 * que a saga guarda não se confronta com nada da listagem, e um 404 por ele não
 * provava que a chave do alias saiu (achado 4 da revisão adversarial). O
 * `revogar` pelo *token* fica para quem o tiver do `/key/list`. O alias é o do
 * `alias_do_tenant` do `chaves.py`, e não um segundo nome.
 *
 * ## O que se mediu na imagem fixada (`docs/evidencia/KAM-233.md` §3)
 *
 *   `POST /key/delete {"keys": [token]}`          200 `{"deleted_keys": [token]}`
 *   `POST /key/delete {"key_aliases": [alias]}`   200 `{"deleted_keys": [alias]}`
 *   o mesmo pedido outra vez                       404 `No keys found`
 *   a chave apagada, num pedido seu                401
 *
 * Daí as três regras. **Um 404 é o sucesso de uma repetição** (idempotente do
 * lado de fora): um *crash* entre o pedido e a gravação do passo repete-o. **Um
 * 200 conta só se o `deleted_keys` nomear o que se pediu**: um 200 que apagou
 * outra coisa, ou nada, levanta, em vez de dar por revogada uma chave que
 * continua a gastar o orçamento. **E nenhum dos dois basta sem a listagem**
 * (decisão do fundador de 2026-11-21, Q1 = A): depois do `DELETE`, o
 * `/key/list?return_full_object=true` por páginas, até ao `total_count`, não
 * pode ter a chave. Um 404 de um proxy que a perdeu de vista não fecha o passo
 * se ela ainda lá estiver.
 *
 * ## Um proxy sem base
 *
 * Sem base a imagem fixada não tem chaves virtuais nenhumas: o
 * `/key/generate` e o `/key/list` respondem 500 (`DB not connected`, medido no
 * §2 do mesmo anexo). Desde o KAM-247 o proxy de `staging` e `prod` tem a base
 * `kamba_litellm` (`docs/evidencia/KAM-247.md`); um que arranque sem ela dá
 * esse 500, e ele **sobe**, como qualquer outro: a fase fica parada com
 * alerta, e o passo não se dá por `sem_recurso` pela leitura de uma mensagem
 * de erro.
 */

import { ETIQUETA_DA_SAGA, type ChaveDeLlm, type PedidoDeChave, type RefExterna } from "../provisioning/contrato.ts";
import { resumoDaChave } from "../provisioning/passos.ts";

/** O alias da chave de um tenant. O mesmo do `alias_do_tenant` do `infra/llm/chaves.py`. */
export function aliasDaChaveDoTenant(tenantId: string): string {
  return `tenant-${tenantId}`;
}

/** O proxy respondeu o que a revogação não aceita. A mensagem nunca leva a chave mestra. */
export class LiteLlmRecusouError extends Error {
  override readonly name = "LiteLlmRecusouError";
  readonly estado: number;

  constructor(estado: number, razao: string) {
    super(`o LiteLLM respondeu ${estado}: ${razao}`);
    this.estado = estado;
  }
}

export interface ChaveDoLlmPeloProxyOpcoes {
  /** A base do proxy, na rede interna (`http://litellm:4000`). */
  readonly base: string;
  /** A `litellm_master_key`. Só vai no cabeçalho, e nunca a registo nem a erro. */
  readonly chaveMestra: string;
  /** O `fetch`. Por omissão, o global do Node 24. */
  readonly buscar?: typeof fetch;
}

/** O desfecho de uma revogação: apagada agora, ou já não estava lá. */
export type DesfechoDaRevogacaoDaChave = "revogada" | "inexistente";

/** O que uma loja gastou do tecto da chave dela, em USD, no ciclo corrente. */
export interface OrcamentoDeUmaLoja {
  readonly tenantId: string;
  readonly gasto: number;
  readonly tecto: number;
}

/** A chave com que a plataforma classifica. O `ALIAS_DA_CHAVE_DO_SCREENING` do `infra/llm/chaves.py`. */
const ALIAS_DA_TRIAGEM = "plataforma-screening";

const ALIAS_DE_UMA_LOJA = /^tenant-([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i;

export class ChaveDoLlmPeloProxy implements ChaveDeLlm {
  readonly #base: string;
  readonly #chave: string;
  readonly #buscar: typeof fetch;

  constructor(o: ChaveDoLlmPeloProxyOpcoes) {
    this.#base = o.base.replace(/\/+$/, "");
    this.#chave = o.chaveMestra;
    this.#buscar = o.buscar ?? ((url, init) => fetch(url, init));
  }

  /** Pelo *token* que a saga registou (o `external_id` do passo `chave_llm`). */
  async revogar(token: string): Promise<void> {
    await this.#apagar("keys", token);
  }

  /** Pelo alias do tenant: o caminho da fase `revogacao`. */
  async revogarDoTenant(tenantId: string): Promise<DesfechoDaRevogacaoDaChave> {
    return this.#apagar("key_aliases", aliasDaChaveDoTenant(tenantId));
  }

  /** A chave com este alias, ou `null`. O `id` é o *token* do proxy: o resumo da chave. */
  async procurar({ alias }: Pick<PedidoDeChave, "alias">): Promise<RefExterna | null> {
    const chave = (await this.#listar()).find((k) => k["key_alias"] === alias);
    if (chave === undefined) return null;
    const token = chave["token"];
    if (typeof token !== "string" || token === "") throw new LiteLlmRecusouError(200, "a chave veio sem token");
    return { id: token, nosso: (chave["metadata"] as { origem?: unknown } | null)?.origem === ETIQUETA_DA_SAGA };
  }

  async criar(p: PedidoDeChave & { readonly valor: string }): Promise<RefExterna> {
    const resposta = await this.#buscar(`${this.#base}/key/generate`, {
      method: "POST",
      headers: { authorization: `Bearer ${this.#chave}`, "content-type": "application/json" },
      body: JSON.stringify({
        key: p.valor,
        key_alias: p.alias,
        models: MODELOS_DA_CHAVE,
        max_budget: p.orcamento,
        budget_duration: DURACAO_DO_ORCAMENTO,
        metadata: { tenant_id: p.alias.replace(/^tenant-/, ""), origem: ETIQUETA_DA_SAGA },
      }),
    });
    if (resposta.status !== 200) throw new LiteLlmRecusouError(resposta.status, "a chave nao foi criada");
    return { id: resumoDaChave(p.valor), nosso: true };
  }

  /**
   * De que loja é cada chave (KAM-537), ou `null` se o alias não é de nenhuma. A da triagem é da plataforma, e não entra.
   */
  async lojasDasChaves(): Promise<readonly (string | null)[]> {
    const outras = (await this.#listar()).filter((k) => k["key_alias"] !== ALIAS_DA_TRIAGEM);
    return outras.map((k) => ALIAS_DE_UMA_LOJA.exec(String(k["key_alias"]))?.[1] ?? null);
  }

  /**
   * O gasto de cada loja (KAM-571). Uma chave sem tecto, ou com ele a zero, não entra: a segunda está cortada de
   * propósito. **Um gasto ou um tecto que não se lê lança**: saltá-lo era calar o aviso.
   */
  async orcamentosDasLojas(): Promise<readonly OrcamentoDeUmaLoja[]> {
    const lidos: OrcamentoDeUmaLoja[] = [];
    for (const chave of await this.#listar()) {
      const tenantId = ALIAS_DE_UMA_LOJA.exec(String(chave["key_alias"]))?.[1];
      const tecto = chave["max_budget"];
      if (tenantId === undefined || tecto === null || tecto === undefined) continue;
      const gasto = chave["spend"];
      if (typeof tecto !== "number" || typeof gasto !== "number" || !Number.isFinite(tecto) || !Number.isFinite(gasto)) {
        throw new LiteLlmRecusouError(200, "uma chave veio com o spend ou o max_budget ilegível");
      }
      if (tecto <= 0) continue;
      lidos.push({ tenantId, gasto, tecto });
    }
    return lidos;
  }

  async #apagar(campo: "keys" | "key_aliases", valor: string): Promise<DesfechoDaRevogacaoDaChave> {
    const resposta = await this.#buscar(`${this.#base}/key/delete`, {
      method: "POST",
      headers: { authorization: `Bearer ${this.#chave}`, "content-type": "application/json" },
      body: JSON.stringify({ [campo]: [valor] }),
    });
    if (resposta.status === 404) {
      await this.#confirmarAusencia(campo, valor);
      return "inexistente";
    }
    if (resposta.status !== 200) {
      // O corpo não entra na mensagem: o 401 do proxy ecoa o princípio e o fim da chave.
      throw new LiteLlmRecusouError(resposta.status, "a chave nao foi revogada");
    }
    let corpo: unknown;
    try {
      corpo = await resposta.json();
    } catch {
      throw new LiteLlmRecusouError(200, "o corpo nao e JSON");
    }
    const apagadas = (corpo as { deleted_keys?: unknown } | null)?.deleted_keys;
    if (!Array.isArray(apagadas) || !apagadas.includes(valor)) {
      throw new LiteLlmRecusouError(200, "o deleted_keys nao nomeia a chave pedida");
    }
    await this.#confirmarAusencia(campo, valor);
    return "revogada";
  }

  /** A listagem não tem a chave. Lança se a tiver, ou se não a conseguir ler toda. */
  async #confirmarAusencia(campo: "keys" | "key_aliases", valor: string): Promise<void> {
    const atributo = campo === "keys" ? "token" : "key_alias";
    if ((await this.#listar()).some((k) => k[atributo] === valor)) {
      throw new LiteLlmRecusouError(200, "a chave continua no /key/list depois do /key/delete");
    }
  }

  /**
   * As chaves todas, por páginas. **Lança se não as conseguir todas**: uma lista
   * incompleta não prova ausência nenhuma (a mesma regra do `Proxy.listar` do
   * `chaves.py`).
   */
  async #listar(): Promise<readonly Record<string, unknown>[]> {
    const vistas: Record<string, unknown>[] = [];
    for (let pagina = 1; ; pagina += 1) {
      const resposta = await this.#buscar(
        `${this.#base}/key/list?return_full_object=true&size=${PAGINA_DO_KEY_LIST}&page=${pagina}`,
        { method: "GET", headers: { authorization: `Bearer ${this.#chave}` } },
      );
      if (resposta.status !== 200) throw new LiteLlmRecusouError(resposta.status, "o /key/list falhou");
      let corpo: unknown;
      try {
        corpo = await resposta.json();
      } catch {
        throw new LiteLlmRecusouError(200, "o /key/list nao devolveu JSON");
      }
      const { keys, total_count: total } = (corpo ?? {}) as { keys?: unknown; total_count?: unknown };
      if (!Array.isArray(keys) || typeof total !== "number") {
        throw new LiteLlmRecusouError(200, "o /key/list veio sem keys ou sem total_count");
      }
      vistas.push(...keys.map((k) => (k ?? {}) as Record<string, unknown>));
      if (keys.length === 0 || vistas.length >= total) {
        if (vistas.length !== total) throw new LiteLlmRecusouError(200, "o /key/list ficou incompleto");
        return vistas;
      }
    }
  }
}

/** Os grupos que a chave de uma loja pode chamar. Os `MODELOS_DA_CHAVE` do `infra/llm/chaves.py`, e porquê. */
export const MODELOS_DA_CHAVE = ["kamba-router", "kamba-chat", "kamba-chat-fallback2", "kamba-vision", "kamba-guarda"] as const;

/** O ciclo do orçamento: o `DURACAO` do `chaves.py`. */
export const DURACAO_DO_ORCAMENTO = "30d";

/**
 * Quantas chaves por página da listagem: o tecto da imagem fixada, que recusa
 * `size` acima de 100 com 422 (medido, `docs/evidencia/KAM-233.md` §3a). A
 * mesma do `Proxy.POR_PAGINA` do `chaves.py`.
 */
export const PAGINA_DO_KEY_LIST = 100;
