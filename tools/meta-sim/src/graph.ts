/**
 * O servidor Graph falso, com cenários programáveis (KAM-024, critério 5).
 *
 * O critério enumera os cenários: «envio 200, 130429 (N vezes), 131049, 5xx,
 * mídia, submissão de templates, troca de *code*, subscrições; usado por
 * KAM-015, 016, 017 e 020». São esses, e só esses — o servidor não imita o Graph
 * inteiro, imita a superfície que esses quatro tickets usam.
 *
 * ## Duas formas de o usar, e a razão de serem duas
 *
 * `responder()` é **puro**: recebe um pedido e devolve uma resposta, sem socket
 * nenhum. É o que os testes usam, porque um teste que precise de uma porta TCP
 * livre falha em paralelo e falha no CI por razões que não têm a ver com o que
 * se está a medir.
 *
 * `ouvir()` levanta um `node:http` de verdade. É o que o KAM-015 e o KAM-020
 * precisam quando o que querem exercitar é o **cliente HTTP** deles — `fetch`,
 * *timeouts*, *retries*, o proxy de saída — e não a lógica de envio. Um cliente
 * testado só contra uma função nunca prova que trata um socket que fecha a meio.
 *
 * ## Sem dependências novas
 *
 * `node:http` e não Hono, embora o repositório já tenha Hono e o GWY o use.
 * Não é preferência: o `tools/meta-sim` está **na** *workspace* do pnpm
 * precisamente porque não acrescenta dependência nenhuma — é isso que faz o
 * `pnpm -r run typecheck` e o `pnpm -r run test` cobri-lo de graça, e é isso que
 * mantém o «versões fixadas; licenças permitidas» do DoD trivialmente
 * verdadeiro. Um router de sete rotas em `node:http` custa menos do que essa
 * promessa vale.
 *
 * ## A versão do Graph não está fixada aqui, de propósito
 *
 * Nenhum documento do repositório fixa a versão da Graph API, e inventar uma
 * («v23.0») era afirmar o que não se sabe. O servidor **aceita qualquer**
 * `/v<maior>.<menor>/` e registra a que o cliente usou: assim nunca mente sobre
 * a versão, e o dia em que o KAM-015 fixar uma, um teste pode afirmar que o
 * cliente a usa — contra o registo, que é onde essa afirmação pertence.
 */

import { createServer, type Server } from "node:http";

import { CODIGOS_CONFIRMADOS, CODIGOS_PROPOSTOS, erroDoGraph } from "./codigos.ts";
import type { Gerador } from "./semente.ts";

/** O prefixo da rota de descarga de mídia servida por este servidor. */
export const CAMINHO_DA_MIDIA = "/midia-de-ensaio";

/** Onde se lê o que o servidor recebeu (KAM-265). Fora das rotas versionadas. */
export const CAMINHO_DO_REGISTO = "/ensaio/registo";

/** A sonda do contentor (KAM-265). */
export const CAMINHO_DA_SAUDE = "/healthz";

/** Onde o servidor escuta por omissão: só nesta máquina. */
export const ENDERECO_POR_OMISSAO = "127.0.0.1";

/** A forma `/v<maior>.<menor>` de um segmento de versão. */
const VERSAO = /^v\d+\.\d+$/;

/** Um pedido ao Graph falso. */
export interface Pedido {
  readonly metodo: string;
  /** O caminho, sem consulta. */
  readonly caminho: string;
  readonly consulta: Readonly<Record<string, string>>;
  /** O corpo já em objecto, ou `null`. */
  readonly corpo: Record<string, unknown> | null;
  readonly cabecalhos: Readonly<Record<string, string>>;
  /**
   * Os bytes do corpo, tal e qual (KAM-246). O carregamento de média é
   * `multipart/form-data`, que não é JSON: o `corpo` fica `null` e o teste lê
   * os bytes daqui.
   */
  readonly bruto?: Uint8Array;
}

/** Uma resposta do Graph falso. */
export interface Resposta {
  readonly estado: number;
  /** O corpo. `Uint8Array` para a descarga de mídia; objecto para o resto. */
  readonly corpo: Record<string, unknown> | Uint8Array;
  readonly tipo?: string;
  readonly cabecalhos?: Readonly<Record<string, string>>;
}

/** Os cenários de envio que o critério nomeia. */
export const CENARIOS_DE_ENVIO = [
  "ok",
  "debito_excedido",
  "limite_por_utilizador",
  "erro_servidor",
  "indisponivel",
] as const;
export type CenarioDeEnvio = (typeof CENARIOS_DE_ENVIO)[number];

/**
 * KAM-346: os destinatários fictícios a quem a Graph recusa **sempre** o envio, com um erro
 * definitivo. Servem as jornadas do cliente (`db/tests_jornadas`), que correm o servidor como
 * processo e não o podem `programar`; fora deles o plano decide, como antes. Pelo telefone
 * (`to`) e pelo BSUID (`recipient`): um contacto sem BSUID não tem telefone legível e a saída
 * recusa-o antes da rede (`NO_RECIPIENT`, `resposta/destinatario.ts`), por isso a jornada usa o BSUID.
 */
export const DESTINATARIOS_RECUSADOS: Readonly<Record<string, number>> = {
  "999100000131": CODIGOS_PROPOSTOS.destinatarioNaoPermitido,
  "999100000010": CODIGOS_PROPOSTOS.semPermissao,
  "AO.000000000000999100000131": CODIGOS_PROPOSTOS.destinatarioNaoPermitido,
  "AO.000000000000999100000010": CODIGOS_PROPOSTOS.semPermissao,
};

/** O plano programável. Tudo opcional; por omissão, tudo responde 200. */
export interface Plano {
  /**
   * O cenário do envio, e quantas vezes antes de voltar ao 200.
   *
   * `{ cenario: "debito_excedido", vezes: 3 }` é literalmente o critério 1 do
   * KAM-015 («Resposta 130429 do servidor falso 3× seguida de 200»). `vezes`
   * ausente significa **sempre**, que é o que o cenário «Meta em baixo» precisa.
   */
  readonly envio?: {
    readonly cenario: CenarioDeEnvio;
    readonly vezes?: number;
    /**
     * O estado HTTP do `debito_excedido`. **NÃO VERIFICADO**, e por isso é
     * parâmetro.
     *
     * Nenhuma fonte deste repositório dá o estado HTTP do `130429`: o
     * `../docs/tecnica/01` §16 e o `E1` §5 dão o **código** e mais nada. O
     * servidor responde `429` por omissão porque é o que a semântica do código
     * sugere, mas há relato de a Cloud API devolver `400` com
     * `error.code: 130429` no corpo — e a diferença não é académica: um cliente
     * que ramifique por `status === 429` passa os testes e **nunca repete em
     * produção**.
     *
     * A regra para o KAM-015 está escrita aqui e não num comentário distante:
     * **ramifica pelo `error.code`, não pelo estado HTTP.** Este parâmetro
     * existe para que o teste dele possa provar que o faz, programando os dois.
     */
    readonly estadoHttp?: number;
  };
  /** O estado com que um template submetido fica. Por omissão, `PENDING`. */
  readonly template?: { readonly estado: string; readonly categoria?: string };
  /** O que a Meta responde ao registo de um número (KAM-548): o código dela, por esta ordem. Sem ele, só o PIN conta. */
  readonly registo?: { readonly codigo: number; readonly vezes?: number };
  /** `invalido` faz a troca de *code* falhar. */
  readonly code?: "ok" | "invalido";
  /**
   * A mídia. `expirada` faz a descarga dar 404 **com** a metainformação a
   * responder 200 — que é o caso real: a URL de mídia expira (`01` §5.4), e um
   * cliente que guarde a URL em vez de a pedir outra vez falha exactamente aqui.
   */
  readonly midia?: {
    readonly bytes?: Uint8Array;
    readonly mimeType?: string;
    readonly expirada?: boolean;
  };
  /** A base absoluta das URLs de mídia. Por omissão, a do servidor. */
  readonly base?: string;
}

/** O registo de um pedido atendido, para os testes afirmarem o que foi enviado. */
export interface Registo {
  readonly pedido: Pedido;
  readonly resposta: Resposta;
  /** A versão do segmento `/vNN.N/`, ou `null` se o caminho não a tinha. */
  readonly versao: string | null;
}

/** Uma entrada do registo lido por HTTP (KAM-265). Sem cabeçalhos nem consulta. */
export interface EntradaDoRegisto {
  readonly metodo: string;
  readonly caminho: string;
  readonly versao: string | null;
  /** O `wamid` que a resposta deu, ou `null` se não foi um envio aceite. */
  readonly mensagem: string | null;
  readonly estado: number;
  /** O mapa JSON enviado. De um corpo que não o é (a média), só o tipo e os octetos. */
  readonly corpo: unknown;
}

/** O que fica no lugar de uma credencial, no registo lido por HTTP. */
export const CREDENCIAL_OMITIDA = "[omitida]";

/** Os nomes que levam credencial, em minúsculas. O `code` só o é na troca do `oauth`: num template é o idioma. */
const CREDENCIAIS = ["access_token", "client_secret"];

/** Todas as cadeias dentro de um valor. */
function cadeias(valor: unknown): readonly string[] {
  if (typeof valor === "string") return [valor];
  return typeof valor === "object" && valor !== null ? Object.values(valor).flatMap(cadeias) : [];
}

/** As cadeias guardadas sob um dos nomes, a qualquer profundidade. */
function sob(valor: unknown, nomes: readonly string[]): readonly string[] {
  if (typeof valor !== "object" || valor === null) return [];
  return Object.entries(valor).flatMap(([nome, v]) =>
    nomes.includes(nome.toLowerCase()) ? cadeias(v) : sob(v, nomes),
  );
}

function semCredenciais(valor: unknown, credenciais: readonly string[]): unknown {
  if (typeof valor === "string") {
    return credenciais.reduce((texto, c) => texto.replaceAll(c, CREDENCIAL_OMITIDA), valor);
  }
  if (Array.isArray(valor)) return valor.map((v) => semCredenciais(v, credenciais));
  if (typeof valor === "object" && valor !== null) {
    return Object.fromEntries(
      Object.entries(valor).map(([k, v]) => [
        semCredenciais(k, credenciais) as string,
        semCredenciais(v, credenciais),
      ]),
    );
  }
  return valor;
}

/** As credenciais que um pedido trouxe ou a resposta cunhou, em claro. */
function credenciaisDe({ pedido, resposta }: Registo): readonly string[] {
  const nomes = pedido.caminho.endsWith("/oauth/access_token") ? [...CREDENCIAIS, "code"] : CREDENCIAIS;
  const cabecalhos = sob(pedido.cabecalhos, ["authorization"]);
  return [
    ...cabecalhos,
    // O que vem depois do esquema (`Bearer <token>`).
    ...cabecalhos.map((valor) => valor.replace(/^\S+\s+/, "")),
    ...sob(pedido.consulta, nomes),
    ...sob(pedido.corpo, nomes),
    ...(resposta.corpo instanceof Uint8Array ? [] : sob(resposta.corpo, nomes)),
  ]
    .filter((c) => c !== "")
    // No caminho, a credencial vem como o URL a escreve.
    .flatMap((c) => [c, encodeURIComponent(c)]);
}

function corpoParaLer(pedido: Pedido): unknown {
  if (pedido.corpo !== null || pedido.bruto === undefined) return pedido.corpo;
  const tipo = (pedido.cabecalhos["content-type"] ?? "").split(";")[0] ?? "";
  return { tipo, octetos: pedido.bruto.byteLength };
}

function wamidDe(resposta: Resposta): string | null {
  const mensagens = resposta.corpo instanceof Uint8Array ? null : resposta.corpo.messages;
  const id: unknown = Array.isArray(mensagens) ? (mensagens[0] as { id?: unknown } | undefined)?.id : null;
  return typeof id === "string" ? id : null;
}

function segmentos(caminho: string): readonly string[] {
  return caminho.split("/").filter((s) => s.length > 0);
}

/**
 * O Graph falso.
 *
 * O estado é todo interno e mutável — contagem de envios, subscrições,
 * templates, mídia — porque é isso que um servidor é. O que não é mutável é o
 * **plano**: `programar` substitui-o por inteiro, e não há meia-alteração que
 * deixe o servidor num estado que ninguém pediu.
 */
export class GraphFalso {
  #plano: Plano;
  readonly #g: Gerador;
  #envios = 0;
  #carregamentos = 0;
  readonly #registo: Registo[] = [];
  #registosDeNumero = 0;
  readonly #pins = new Map<string, string>();
  readonly #subscritos = new Map<string, Set<string>>();
  readonly #templates = new Map<string, Record<string, unknown>>();
  readonly #midias = new Map<string, { bytes: Uint8Array; mimeType: string }>();
  #base: string;

  constructor(g: Gerador, plano: Plano = {}) {
    this.#g = g;
    this.#plano = plano;
    this.#base = plano.base ?? "http://graph-de-ensaio.localhost";
  }

  /**
   * Substitui o plano, e **volta a contagem de envios a zero**.
   *
   * O zero é uma correcção da revisão adversarial. O `vezes` do cenário conta
   * envios, e a primeira versão contava-os desde sempre: um servidor que já
   * tivesse atendido um envio de aquecimento — ou que fosse reutilizado entre
   * casos, que é para isso que o `reiniciarContagens` existe — dava `429, 429,
   * 200` a um `{ debito_excedido, vezes: 3 }` em vez de `429, 429, 429, 200`.
   * O teste do *backoff* do KAM-015 passava a afirmar duas tentativas em vez de
   * três e ficava verde a medir outra coisa.
   *
   * `programar` significa «começa este cenário agora», e é o que faz o `vezes`
   * querer dizer o que o seu JSDoc diz. O registo e as subscrições **não** se
   * limpam: esses são história do servidor, não do cenário.
   */
  programar(plano: Plano): void {
    this.#plano = plano;
    this.#envios = 0;
    this.#carregamentos = 0;
    if (plano.base !== undefined) this.#base = plano.base;
  }

  /** Volta a contagem de envios a zero. Para reutilizar o servidor entre casos. */
  reiniciarContagens(): void {
    this.#envios = 0;
    this.#carregamentos = 0;
  }

  /** Tudo o que o servidor atendeu, pela ordem. */
  get registo(): readonly Registo[] {
    return this.#registo;
  }

  /**
   * O registo, na forma que sai por HTTP (KAM-265): sem cabeçalhos, sem consulta
   * e sem nenhuma credencial que este servidor tenha visto, em entrada nenhuma.
   * O *token* em claro existe no `registo`, que fica dentro do processo.
   */
  registoParaLer(): readonly EntradaDoRegisto[] {
    // As mais compridas primeiro: uma que contenha outra não deixa resto.
    const credenciais = [...new Set(this.#registo.flatMap(credenciaisDe))].sort((a, b) => b.length - a.length);
    return this.#registo.map(({ pedido, resposta, versao }) => {
      const caminho = semCredenciais(pedido.caminho, credenciais) as string;
      return {
        metodo: pedido.metodo,
        caminho,
        versao,
        // O `wamid` leva o número do caminho em base64: se havia lá uma credencial, vai com ela.
        mensagem: caminho === pedido.caminho ? wamidDe(resposta) : CREDENCIAL_OMITIDA,
        estado: resposta.estado,
        corpo: semCredenciais(corpoParaLer(pedido), credenciais),
      };
    });
  }

  /** Quantos envios atendeu, incluindo os que recusou. */
  get envios(): number {
    return this.#envios;
  }

  /** Quantos carregamentos de média atendeu (`POST /<pnid>/media`, KAM-246). */
  get carregamentos(): number {
    return this.#carregamentos;
  }

  /** Os bytes de uma média carregada ou oferecida, pelo `id`; `undefined` se não existe. */
  midia(id: string): { readonly bytes: Uint8Array; readonly mimeType: string } | undefined {
    return this.#midias.get(id);
  }

  /** Os `subscribed_apps` de um WABA. */
  subscricoes(wabaId: string): readonly string[] {
    return [...(this.#subscritos.get(wabaId) ?? [])];
  }

  /** Registra uma mídia e devolve o seu `id`, para o KAM-020 a ir buscar. */
  oferecerMidia(bytes: Uint8Array, mimeType: string): string {
    const id = this.#g.texto(24, "0123456789");
    this.#midias.set(id, { bytes, mimeType });
    return id;
  }

  #fbtrace(): string {
    return this.#g.texto(22, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789");
  }

  /** Atende um pedido. Puro quanto ao transporte; muda o estado do servidor. */
  responder(pedido: Pedido): Resposta {
    // As duas rotas do próprio servidor não são pedidos à Graph: não se registam.
    if (pedido.metodo === "GET" && pedido.caminho === CAMINHO_DA_SAUDE) {
      return { estado: 200, corpo: { status: "ok" } };
    }
    if (pedido.metodo === "GET" && pedido.caminho === CAMINHO_DO_REGISTO) {
      return { estado: 200, corpo: { pedidos: this.registoParaLer() } };
    }
    const partes = segmentos(pedido.caminho);
    const versao = partes[0] !== undefined && VERSAO.test(partes[0]) ? partes[0] : null;
    const resposta = this.#encaminhar(pedido, partes, versao);
    this.#registo.push({ pedido, resposta, versao });
    return resposta;
  }

  #encaminhar(pedido: Pedido, partes: readonly string[], versao: string | null): Resposta {
    // A descarga de mídia não leva versão: a URL que a Meta devolve é um
    // *lookaside* próprio, e tratá-la como rota versionada era inventar.
    if (pedido.caminho.startsWith(CAMINHO_DA_MIDIA)) {
      return this.#descarregar(partes[partes.length - 1] ?? "");
    }
    if (versao === null) {
      return {
        estado: 404,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          `caminho sem segmento de versao: ${pedido.caminho}`,
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    const resto = partes.slice(1);

    if (resto[0] === "oauth" && resto[1] === "access_token") return this.#trocarCode(pedido);
    if (resto.length === 2 && resto[1] === "messages") return this.#enviar(pedido, resto[0] ?? "");
    if (resto.length === 2 && resto[1] === "media" && pedido.metodo === "POST") return this.#carregar(pedido);
    if (resto.length === 2 && resto[1] === "message_templates") {
      return this.#template(pedido, resto[0] ?? "");
    }
    if (resto.length === 2 && resto[1] === "subscribed_apps") {
      return this.#subscrever(pedido, resto[0] ?? "");
    }
    if (resto.length === 2 && resto[1] === "register") return this.#registarNumero(pedido, resto[0] ?? "");
    if (resto.length === 1 && pedido.metodo === "GET") return this.#metaDaMidia(resto[0] ?? "");

    return {
      estado: 404,
      corpo: erroDoGraph(
        CODIGOS_PROPOSTOS.erroInterno,
        `rota nao simulada: ${pedido.metodo} ${pedido.caminho}`,
        this.#fbtrace(),
      ) as unknown as Record<string, unknown>,
    };
  }

  /**
   * `POST /<versao>/<phone_number_id>/messages`.
   *
   * O cenário consome-se por ordem: as primeiras `vezes` chamadas levam o erro
   * e as seguintes levam 200. É assim e não ao contrário porque é o que o
   * KAM-015 precisa de provar — «130429 3× seguida de 200: *backoff*
   * exponencial com *jitter*, 3 tentativas, 1 mensagem entregue, 0 duplicados».
   */
  #enviar(pedido: Pedido, phoneNumberId: string): Resposta {
    this.#envios += 1;
    const plano = this.#plano.envio;
    const dentroDoLimite = plano !== undefined && (plano.vezes === undefined || this.#envios <= plano.vezes);
    const cenario: CenarioDeEnvio = dentroDoLimite && plano !== undefined ? plano.cenario : "ok";

    if (cenario === "debito_excedido") {
      return {
        // 429 por omissão, e configurável: ver `Plano.envio.estadoHttp`.
        estado: plano?.estadoHttp ?? 429,
        corpo: erroDoGraph(
          CODIGOS_CONFIRMADOS.debitoExcedido,
          "Rate limit hit",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
        // `Retry-After` **quando existir** é o que o `01` §16 manda respeitar;
        // o servidor dá-o para que o cliente o possa honrar, e o teste do
        // KAM-015 pode programar um cenário sem ele para provar o *backoff* cego.
        cabecalhos: { "retry-after": "1" },
      };
    }
    if (cenario === "limite_por_utilizador") {
      return {
        estado: 400,
        corpo: erroDoGraph(
          CODIGOS_CONFIRMADOS.limitePorUtilizador,
          "This message was not delivered to maintain healthy ecosystem engagement.",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    if (cenario === "erro_servidor" || cenario === "indisponivel") {
      return {
        estado: cenario === "indisponivel" ? 503 : 500,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          "An unknown error occurred",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }

    const destino = pedido.corpo?.recipient ?? pedido.corpo?.to;
    const para = typeof destino === "string" ? destino : "";
    const recusa = DESTINATARIOS_RECUSADOS[para];
    if (recusa !== undefined) {
      return {
        estado: 400,
        corpo: erroDoGraph(recusa, "Recipient refused by the fake Graph (KAM-346)", this.#fbtrace()) as unknown as Record<
          string,
          unknown
        >,
      };
    }
    return {
      estado: 200,
      corpo: {
        messaging_product: "whatsapp",
        contacts: [{ input: para, wa_id: para }],
        // O `wamid` que a Meta devolve é o que o KAM-015 guarda para casar com
        // os `statuses` que chegam depois. A forma é a do `identificadores.ts`.
        messages: [{ id: `wamid.${Buffer.from(`${phoneNumberId}|${this.#g.texto(16, "0123456789abcdef")}`, "utf8").toString("base64url")}` }],
      },
    };
  }

  /**
   * `POST /<versao>/<phone_number_id>/media` (KAM-246): o carregamento de uma
   * imagem antes de a enviar pelo `id`.
   *
   * Guarda o corpo **inteiro** (o `multipart/form-data`) sob o `id` devolvido,
   * para o teste confirmar que os bytes do ficheiro chegaram tal e qual. Sem o
   * cabeçalho do `multipart`, recusa: um carregamento em JSON não é a forma que
   * a Meta documenta (os limites de tamanho e de tipo são NÃO VERIFICADO no
   * `E1`, e por isso o servidor não os simula).
   */
  #carregar(pedido: Pedido): Resposta {
    this.#carregamentos += 1;
    const tipo = pedido.cabecalhos["content-type"] ?? "";
    if (!tipo.startsWith("multipart/form-data") || pedido.bruto === undefined) {
      return {
        estado: 400,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          "Upload media must be multipart/form-data",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    const id = this.#g.texto(16, "0123456789");
    this.#midias.set(id, { bytes: pedido.bruto, mimeType: tipo });
    return { estado: 200, corpo: { id } };
  }

  /** `POST /<versao>/<waba_id>/message_templates` e o `GET` da lista. */
  #template(pedido: Pedido, wabaId: string): Resposta {
    if (pedido.metodo === "GET") {
      return { estado: 200, corpo: { data: [...this.#templates.values()] } };
    }
    if (pedido.metodo !== "POST") return this.#metodoErrado(pedido);
    const nome = typeof pedido.corpo?.name === "string" ? pedido.corpo.name : "sem_nome";
    const categoria =
      this.#plano.template?.categoria ??
      (typeof pedido.corpo?.category === "string" ? pedido.corpo.category : "UTILITY");
    const registo = {
      id: this.#g.texto(15, "0123456789"),
      status: this.#plano.template?.estado ?? "PENDING",
      category: categoria,
      name: nome,
      waba_id: wabaId,
    };
    this.#templates.set(nome, registo);
    return { estado: 200, corpo: registo };
  }

  /**
   * `GET /<versao>/oauth/access_token?code=...`.
   *
   * A troca de *code* do Embedded Signup (KAM-016). O *token* devolvido é de
   * ensaio e di-lo no próprio valor: um *token* opaco num registo de teste é
   * indistinguível de um real, e o scan de segredos do KAM-002 tem de poder
   * separar os dois sem heurística.
   */
  #trocarCode(pedido: Pedido): Resposta {
    if ((this.#plano.code ?? "ok") === "invalido" || pedido.consulta.code === undefined) {
      return {
        estado: 400,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          "Invalid verification code format.",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    return {
      estado: 200,
      corpo: {
        access_token: `ensaio-token-${this.#g.texto(32, "0123456789abcdef")}`,
        token_type: "bearer",
      },
    };
  }

  /** `POST`/`GET`/`DELETE /<versao>/<waba_id>/subscribed_apps` (KAM-016). */
  #subscrever(pedido: Pedido, wabaId: string): Resposta {
    const conjunto = this.#subscritos.get(wabaId) ?? new Set<string>();
    if (pedido.metodo === "POST") {
      // O corpo da subscrição leva os campos; o KAM-016 subscreve os onze, e o
      // servidor guarda-os para que o teste possa afirmar **quais**, e não só
      // que a chamada aconteceu.
      const campos = pedido.corpo?.subscribed_fields;
      const lista =
        typeof campos === "string"
          ? campos.split(",").map((c) => c.trim())
          : Array.isArray(campos)
            ? campos.filter((c): c is string => typeof c === "string")
            : [];
      for (const campo of lista) conjunto.add(campo);
      this.#subscritos.set(wabaId, conjunto);
      return { estado: 200, corpo: { success: true } };
    }
    if (pedido.metodo === "GET") {
      return {
        estado: 200,
        corpo: {
          data: [
            {
              whatsapp_business_api_data: { id: wabaId },
              subscribed_fields: [...conjunto],
            },
          ],
        },
      };
    }
    if (pedido.metodo === "DELETE") {
      this.#subscritos.delete(wabaId);
      return { estado: 200, corpo: { success: true } };
    }
    return this.#metodoErrado(pedido);
  }

  /** O PIN em vigor de um número, ou `undefined` se nunca se registou. */
  pinDoNumero(phoneNumberId: string): string | undefined {
    return this.#pins.get(phoneNumberId);
  }

  /** Um número que já tem confirmação em dois passos, ou, com `null`, a quem o dono a desligou. */
  porPin(phoneNumberId: string, pin: string | null): void {
    if (pin === null) this.#pins.delete(phoneNumberId);
    else this.#pins.set(phoneNumberId, pin);
  }

  /** `POST /<versao>/<phone_number_id>/register` (KAM-548): o primeiro PIN fica, e outro dá 133005. */
  #registarNumero(pedido: Pedido, phoneNumberId: string): Resposta {
    if (pedido.metodo !== "POST") return this.#metodoErrado(pedido);
    this.#registosDeNumero += 1;
    const programado = this.#plano.registo;
    const recusar = (codigo: number): Resposta => ({
      estado: 400,
      corpo: erroDoGraph(codigo, "registo recusado", this.#fbtrace()) as unknown as Record<string, unknown>,
    });
    if (programado !== undefined && this.#registosDeNumero <= (programado.vezes ?? Infinity)) return recusar(programado.codigo);
    const pin = pedido.corpo?.pin;
    if (pedido.corpo?.messaging_product !== "whatsapp" || typeof pin !== "string" || !/^\d{6}$/.test(pin)) return recusar(100);
    if ((this.#pins.get(phoneNumberId) ?? pin) !== pin) return recusar(133005);
    this.#pins.set(phoneNumberId, pin);
    return { estado: 200, corpo: { success: true } };
  }

  /** `GET /<versao>/<media_id>`: a metainformação, com a URL que expira. */
  #metaDaMidia(id: string): Resposta {
    const midia = this.#midias.get(id);
    if (midia === undefined) {
      return {
        estado: 404,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          `Unsupported get request. Object with ID '${id}' does not exist`,
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    return {
      estado: 200,
      corpo: {
        id,
        url: `${this.#base}${CAMINHO_DA_MIDIA}/${id}`,
        mime_type: this.#plano.midia?.mimeType ?? midia.mimeType,
        sha256: this.#g.texto(64, "0123456789abcdef"),
        file_size: midia.bytes.byteLength,
        messaging_product: "whatsapp",
      },
    };
  }

  /** A descarga em si. `expirada` dá 404, que é o caso real que se tem de tratar. */
  #descarregar(id: string): Resposta {
    const midia = this.#midias.get(id);
    if (midia === undefined || (this.#plano.midia?.expirada ?? false)) {
      return {
        estado: 404,
        corpo: erroDoGraph(
          CODIGOS_PROPOSTOS.erroInterno,
          "The media URL has expired or does not exist.",
          this.#fbtrace(),
        ) as unknown as Record<string, unknown>,
      };
    }
    const bytes = this.#plano.midia?.bytes ?? midia.bytes;
    return { estado: 200, corpo: bytes, tipo: this.#plano.midia?.mimeType ?? midia.mimeType };
  }

  #metodoErrado(pedido: Pedido): Resposta {
    return {
      estado: 405,
      corpo: erroDoGraph(
        CODIGOS_PROPOSTOS.erroInterno,
        `metodo nao simulado: ${pedido.metodo}`,
        this.#fbtrace(),
      ) as unknown as Record<string, unknown>,
    };
  }

  /**
   * Levanta um `node:http` na porta dada (0 = o SO escolhe) e devolve como o
   * fechar.
   *
   * Porta 0 por omissão: um teste que fixe a porta falha quando dois testes
   * correm ao mesmo tempo, e o CI corre-os ao mesmo tempo.
   *
   * Escuta em `127.0.0.1`. Outro endereço é opção explícita (KAM-265): dentro do
   * *compose* de dev, o contentor tem de escutar na rede dele.
   */
  async ouvir(
    porta = 0,
    endereco: string = ENDERECO_POR_OMISSAO,
  ): Promise<{ porta: number; base: string; fechar: () => Promise<void> }> {
    const servidor: Server = createServer((req, res) => {
      const pedacos: Buffer[] = [];
      req.on("data", (p: Buffer) => pedacos.push(p));
      req.on("end", () => {
        // Concatenado, e não resolvido: um `//` é um caminho, e resolvido lançava e matava o processo.
        const url = new URL(`http://interno${req.url ?? "/"}`);
        const bruto = Buffer.concat(pedacos);
        const texto = bruto.toString("utf8");
        let corpo: Record<string, unknown> | null = null;
        if (texto.length > 0) {
          try {
            const lido: unknown = JSON.parse(texto);
            corpo = typeof lido === "object" && lido !== null ? (lido as Record<string, unknown>) : null;
          } catch {
            // Um corpo que não é JSON não é erro deste servidor: o Graph
            // aceita `form-urlencoded` em algumas rotas, e o que interessa aos
            // testes é a rota e os parâmetros de consulta.
            corpo = null;
          }
        }
        const cabecalhos: Record<string, string> = {};
        for (const [nome, valor] of Object.entries(req.headers)) {
          if (typeof valor === "string") cabecalhos[nome] = valor;
        }
        const resposta = this.responder({
          metodo: req.method ?? "GET",
          caminho: url.pathname,
          consulta: Object.fromEntries(url.searchParams),
          corpo,
          cabecalhos,
          ...(bruto.length > 0 ? { bruto: new Uint8Array(bruto) } : {}),
        });
        if (resposta.corpo instanceof Uint8Array) {
          res.writeHead(resposta.estado, {
            "content-type": resposta.tipo ?? "application/octet-stream",
            ...resposta.cabecalhos,
          });
          res.end(Buffer.from(resposta.corpo));
          return;
        }
        res.writeHead(resposta.estado, {
          "content-type": "application/json",
          ...resposta.cabecalhos,
        });
        res.end(JSON.stringify(resposta.corpo));
      });
    });

    await new Promise<void>((resolver, rejeitar) => {
      servidor.once("error", rejeitar);
      servidor.listen(porta, endereco, resolver);
    });
    const ligado = servidor.address();
    const escolhida = typeof ligado === "object" && ligado !== null ? ligado.port : porta;
    // `0.0.0.0` é onde se escuta, e não um destino.
    const base = `http://${endereco === "0.0.0.0" ? ENDERECO_POR_OMISSAO : endereco}:${escolhida}`;
    if (this.#plano.base === undefined) this.#base = base;
    return {
      porta: escolhida,
      base,
      fechar: () =>
        new Promise<void>((resolver, rejeitar) => {
          servidor.close((erro) => (erro === undefined || erro === null ? resolver() : rejeitar(erro)));
        }),
    };
  }
}
