/**
 * Um Chatwoot e um projecto Doppler em memória, para os ensaios do KAM-448.
 *
 * O Chatwoot guarda estado: um duplo que respondesse sempre o mesmo não via uma
 * segunda conta. As formas são as lidas no código do v4.18.0 (ver o
 * `recolherConta`), e um duplo não prova que o Chatwoot verdadeiro as aceita.
 */

import {
  EnvSecretProvider,
  cofreDeEscritaDoAtendimento,
  type CofreDeUmProjecto,
  type PedidoHttp,
  type PedidoHttpDeEscrita,
} from "../src/secrets/index.ts";

export class ChatwootFalso {
  readonly contas: { id: number; name: string; locale?: string | undefined; utilizadores: number[] }[] = [];
  readonly utilizadores: { id: number; email: string; token: string }[] = [];
  readonly caixas: { id: number; conta: number; name: string; channel_type: string; bot: number | null }[] = [];
  readonly bots: { id: number; name: string; account_id: number | null; token: string; segredo: string; saida: string }[] = [];
  readonly pedidos: string[] = [];
  /** O pedido que falha, como `POST /inboxes`: parte uma ligação a meio. */
  falhaEm: string | null = null;
  /** As permissões que as contas apagadas deixaram: com uma, a lista das contas responde 500. */
  permissoesOrfas = 0;
  /** Quantas vezes a lista responde 500 de passagem, com ela boa. */
  quinhentosNaLista = 0;
  /** Quantas leituras uma conta apagada ainda responde: quem apaga é um *job*, e o `DELETE` responde antes. */
  leiturasAteDesaparecer = 0;
  /** As contas que outra aplicação criou: existem, e respondem 401 à nossa. */
  readonly alheias = new Set<number>();
  readonly #condenadas = new Map<number, number>();
  #seguinte: number;

  constructor(primeiroId = 1) {
    this.#seguinte = primeiroId;
  }

  /** Todos os segredos que este Chatwoot conhece, para os procurar onde não podem estar. */
  segredos(): string[] {
    return [...this.utilizadores.map((u) => u.token), ...this.bots.flatMap((b) => [b.token, b.segredo])];
  }

  readonly buscar = (async (url: string, o: RequestInit) => {
    const caminho = new URL(url).pathname;
    const metodo = String(o.method);
    const dito = `${metodo} ${caminho.replace(/^\/(platform\/)?api\/v1/, "").replace(/\/\d+/g, "")}`;
    this.pedidos.push(dito);
    const corpo = (o.body === undefined ? {} : JSON.parse(String(o.body))) as Record<string, unknown>;
    if (dito === this.falhaEm) return new Response("avaria", { status: 422 });
    const resposta = this.#responder(metodo, caminho, corpo);
    if (typeof resposta === "number") return new Response("{}", { status: resposta });
    return resposta === undefined ? new Response("{}", { status: 404 }) : new Response(JSON.stringify(resposta), { status: 200 });
  }) as unknown as typeof fetch;

  #utilizador(u: { id: number; token: string }) {
    const accounts = this.contas.filter((c) => c.utilizadores.includes(u.id)).map(({ id, name }) => ({ id, name }));
    return { id: u.id, access_token: u.token, accounts };
  }

  #bot(b: ChatwootFalso["bots"][number]) {
    return { id: b.id, name: b.name, account_id: b.account_id, access_token: b.token };
  }

  /** Como o v4.18.0: a permissão da conta fica, e a lista parte-se com ela. */
  #apagar(id: number): void {
    const onde = this.contas.findIndex((c) => c.id === id);
    if (onde < 0) return;
    this.permissoesOrfas += 1;
    this.contas.splice(onde, 1);
  }

  #responder(metodo: string, caminho: string, corpo: Record<string, unknown>): unknown {
    const id = () => this.#seguinte++;
    if (caminho === "/api") return { version: "4.18.0" };
    const daPlataforma = /^\/platform\/api\/v1\/(.*)$/.exec(caminho)?.[1];
    if (daPlataforma !== undefined) {
      const [tipo, qual, sub] = daPlataforma.split("/");
      if (tipo === "users" && metodo === "POST") {
        let u = this.utilizadores.find((x) => x.email === corpo["email"]);
        if (u === undefined) {
          if (corpo["password"] === undefined) return 422;
          const novo = id();
          u = { id: novo, email: String(corpo["email"]), token: `valor-do-utilizador-${novo}` };
          this.utilizadores.push(u);
        }
        return this.#utilizador(u);
      }
      if (tipo === "users") {
        const u = this.utilizadores.find((x) => x.id === Number(qual));
        return u && this.#utilizador(u);
      }
      if (tipo === "accounts" && sub === "account_users") {
        this.contas.find((c) => c.id === Number(qual))?.utilizadores.push(Number(corpo["user_id"]));
        return {};
      }
      if (tipo === "accounts" && metodo === "PATCH") {
        const c = this.contas.find((x) => x.id === Number(qual));
        return c && Object.assign(c, corpo);
      }
      if (tipo === "accounts" && metodo === "DELETE") {
        if (!this.contas.some((c) => c.id === Number(qual))) return undefined;
        this.#condenadas.set(Number(qual), this.leiturasAteDesaparecer);
        if (this.leiturasAteDesaparecer === 0) this.#apagar(Number(qual));
        return {};
      }
      if (tipo === "accounts" && metodo === "GET" && qual !== undefined) {
        if (this.alheias.has(Number(qual))) return 401;
        const faltam = this.#condenadas.get(Number(qual));
        if (faltam === 0) this.#apagar(Number(qual));
        else if (faltam !== undefined) this.#condenadas.set(Number(qual), faltam - 1);
        return this.contas.find((c) => c.id === Number(qual));
      }
      if (tipo === "accounts" && metodo === "GET" && (this.permissoesOrfas > 0 || this.quinhentosNaLista-- > 0)) return 500;
      if (tipo === "accounts" && metodo === "GET") return this.contas.map(({ id: i, name }) => ({ id: i, name }));
      if (tipo === "accounts") {
        const conta = { id: id(), name: String(corpo["name"]), locale: corpo["locale"] as string | undefined, utilizadores: [] };
        this.contas.push(conta);
        return { id: conta.id };
      }
      if (tipo === "agent_bots" && metodo === "POST") {
        const novo = id();
        const bot = {
          id: novo, name: String(corpo["name"]), account_id: Number(corpo["account_id"]),
          token: `valor-do-bot-${novo}`, segredo: `valor-do-segredo-${novo}`, saida: String(corpo["outgoing_url"]),
        };
        this.bots.push(bot);
        return this.#bot(bot);
      }
      if (tipo === "agent_bots" && qual === undefined) return this.bots.map((b) => this.#bot(b));
      const b = this.bots.find((x) => x.id === Number(qual));
      return b && this.#bot(b);
    }
    const [, conta, tipo, qual, sub] = /^\/api\/v1\/accounts\/(\d+)\/(\w+)(?:\/(\d+))?(?:\/(\w+))?$/.exec(caminho) ?? [];
    if (tipo === "agent_bots") {
      const b = this.bots.find((x) => x.id === Number(qual) && x.account_id === Number(conta));
      return b && { id: b.id, secret: b.segredo };
    }
    if (tipo === "inboxes" && sub === "set_agent_bot") {
      this.caixas.find((c) => c.id === Number(qual))!.bot = Number(corpo["agent_bot"]);
      return {};
    }
    if (tipo === "inboxes" && metodo === "PATCH") {
      const caixa = this.caixas.find((c) => c.id === Number(qual) && c.conta === Number(conta));
      return caixa && Object.assign(caixa, corpo);
    }
    if (tipo === "inboxes" && metodo === "GET") return { payload: this.caixas.filter((c) => c.conta === Number(conta)) };
    if (tipo === "inboxes") {
      const caixa = { id: id(), conta: Number(conta), name: String(corpo["name"]), channel_type: "Channel::Api", bot: null };
      this.caixas.push(caixa);
      return { id: caixa.id };
    }
    return undefined;
  }
}

/** Um projecto Doppler em memória: o que se grava é o que se lê, pelo nome que vai no fio. */
export class ProjectoFalso {
  readonly segredos: Record<string, string> = {};
  readonly escritas: string[] = [];
  emBaixo = false;

  readonly ler = async (p: PedidoHttp) => {
    if (this.emBaixo) return { status: 503, corpo: "" };
    const corpo = p.url.includes("/secrets/names") ? { names: Object.keys(this.segredos) } : this.segredos;
    return { status: 200, corpo: JSON.stringify(corpo) };
  };

  readonly escrever = async (p: PedidoHttpDeEscrita) => {
    if (this.emBaixo) return { status: 503, corpo: "" };
    if (p.metodo === "DELETE") {
      const nome = new URL(p.url).searchParams.get("name") ?? "";
      this.escritas.push(`-${nome}`);
      if (!(nome in this.segredos)) return { status: 404, corpo: "{}" };
      delete this.segredos[nome];
      return { status: 204, corpo: "" };
    }
    const novos = (JSON.parse(p.corpo) as { secrets: Record<string, string> }).secrets;
    this.escritas.push(...Object.keys(novos).map((n) => `+${n}`));
    Object.assign(this.segredos, novos);
    return { status: 200, corpo: "{}" };
  };

  /** O cofre da ligação sobre este projecto, pela montagem de produção. */
  async cofre(): Promise<CofreDeUmProjecto> {
    const cofre = await cofreDeEscritaDoAtendimento({
      base: new EnvSecretProvider({ ambiente: "prod", env: { KAMBA_SECRET_DOPPLER_ATENDIMENTO_ESCRITA: "chave-de-ensaio" } }),
      env: {},
      transporte: this.ler,
      transporteDeEscrita: this.escrever,
    });
    if (cofre === null) throw new Error("sem cofre");
    return cofre;
  }

  /** Os nomes que há, sem o prefixo, por ordem. */
  nomes(): string[] {
    return Object.keys(this.segredos).map((n) => n.replace("KAMBA_SECRET_", "")).sort();
  }
}

/** Os nomes no cofre dos três segredos de uma loja, como o `ProjectoFalso.nomes` os dá. */
export function nomesDaLoja(tenantId: string): string[] {
  const sufixo = tenantId.replaceAll("-", "_").toUpperCase();
  return ["CHATWOOT_BOT_SECRET", "CHATWOOT_BOT_TOKEN", "CHATWOOT_USER_TOKEN"].map((f) => `${f}__${sufixo}`);
}
