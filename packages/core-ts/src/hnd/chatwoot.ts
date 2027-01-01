/**
 * O provedor de atendimento sobre a API do Chatwoot (KAM-019).
 *
 * É a única parte deste módulo que nomeia o Chatwoot, e é de propósito: o
 * ADR-012 fixa a costura `HandoffProvider` e diz que ele é **substituível**,
 * pelo que tudo o que seja específico dele tem de caber num ficheiro que se
 * troca. Nada daqui é exportado pelo `index.ts` como tipo de domínio — o resto
 * da plataforma vê a porta, não este cliente.
 *
 * ## Três segredos e dois objectos, e a separação é o ponto
 *
 * O Chatwoot tem a **Platform API** (cria contas, utilizadores e *agent bots*)
 * e a **Application API** (fala dentro de uma conta), e esta segunda tem **dois**
 * níveis: o do utilizador da conta e o do *agent bot*. São três poderes
 * diferentes e por isso há três segredos, não um campo `token` que serve para
 * tudo:
 *
 * | Segredo | O que faz | Onde vive |
 * |---|---|---|
 * | `chatwoot_platform_token` | cria contas, utilizadores e bots | só no `ProvisionadorDoChatwoot` |
 * | `chatwoot_user_token` | cria *inboxes* e **contactos** | por conta, no cofre |
 * | `chatwoot_bot_token` | abre, fecha e escreve em conversas | por conta, no cofre |
 *
 * **E são dois objectos e não um**, porque o `docs/tecnica/08` §3.6 exige que «o
 * *token* da Platform API (poderoso) só exista no serviço de *provisioning*,
 * nunca no AGR». A primeira versão deste ficheiro tinha uma classe só, com o
 * *token* da plataforma como campo obrigatório do mesmo objecto que abre
 * conversas: qualquer processo que precisasse de abrir uma conversa tinha de o
 * ter em memória. Um parâmetro distinto não é um processo distinto.
 *
 * ## O que o spike mediu, e que nenhuma leitura tinha dado
 *
 * Os caminhos e os parâmetros desta API não constam do `E4` — o que lá está
 * confirmado é a existência dos *controllers* `accounts`, `users`,
 * `account_users` e `agent_bots`, e o facto de um `agent_bot` com `account_id`
 * nulo ser **global** (`E4` §2.2). A primeira versão deste ficheiro era, por
 * isso, *proposta*; o spike do critério 8 correu contra um Chatwoot v4.18.0
 * fixado por digest e mediu **cinco** coisas que a mudaram:
 *
 * 1. `pending → open` com o *token* do **bot** responde 200 (o **L7**, que
 *    estava NÃO VERIFICADO). O plano B — um utilizador-serviço com *token* da
 *    Application API — **não** é preciso para o estado.
 * 2. O *token* da **Platform API** responde **401** em `/api/v1/accounts/…`:
 *    «Access to this endpoint is not authorized for bots». Ele não serve os
 *    *endpoints* da conta, e a primeira versão criava o *inbox* com ele.
 * 3. Os *endpoints* da conta querem o `access_token` de um **utilizador**
 *    criado por `/platform/api/v1/users` e ligado à conta por `account_users`.
 * 4. O *agent bot* tem de ser **ligado ao *inbox*** (`set_agent_bot`), ou o
 *    `POST /conversations` responde 404 e ele não recebe os *callbacks* dele.
 * 5. O *token* do bot responde **401** a criar contactos, e a conversa quer o
 *    `source_id` de um `contact_inbox` que exista. Logo o *token* do utilizador
 *    é preciso em **tempo de execução** — é o que põe as duas colunas novas na
 *    `handoff_accounts` (emenda 1.23).
 *
 * A versão da API vai em configuração e **não** embutida, pela mesma razão que
 * o KAM-015 escreveu para a Graph: fixar uma versão num literal obriga a um
 * *commit* para a mudar, e quem a muda é quem opera.
 */

import {
  ProvedorIndisponivelError,
  type AberturaNoProvedor,
  type ClienteDoProvedor,
  type ArquivoDoProvedor,
  type ContaCriada,
  type ContaDeAtendimento,
  type DesfechoDoArquivo,
  type MirrorMessage,
  type ProvisionadorDoProvedor,
} from "./contrato.ts";
import { ATRIBUTO_DA_CONVERSA, ATRIBUTO_DO_HANDOFF } from "./eventos.ts";

/** A base por omissão, para o compose de desenvolvimento. */
export const BASE_POR_OMISSAO = "http://chatwoot.localhost:3000";

/** O *timeout* por chamada. Nosso, e *proposta*: o Chatwoot não o publica. */
export const ESPERA_MAXIMA_MS = 10_000;

/**
 * O tipo de *inbox* que se cria.
 *
 * `api` e não `whatsapp`, e é o critério 2: «nenhum *inbox* é do tipo
 * WhatsApp». O GWY é o único ponto que fala com a Meta (ADR-001) e o Chatwoot
 * é **espelho**; um *inbox* de WhatsApp aqui era um segundo caminho para o
 * mesmo número, com as credenciais da Meta do lado dele.
 *
 * O Chatwoot devolve-o como `Channel::Api`, e foi isso que o spike leu.
 */
export const TIPO_DE_INBOX = "api";

/** O `bot_type` do *agent bot*. O único que o Chatwoot aceita (`E4` §2.2). */
export const TIPO_DE_BOT = "webhook";

/**
 * O papel do utilizador da conta.
 *
 * `administrator` porque ele tem de criar *inboxes* e ligar o bot, e o papel
 * `agent` não chega para nenhuma das duas. É o **único** utilizador humano-like
 * que a plataforma cria, e existe só para o provisionamento e para os
 * contactos: as pessoas da PME entram pelo painel com contas próprias, que são
 * do KAM-091.
 */
export const PAPEL_DO_UTILIZADOR = "administrator";

/** Uma resposta do Chatwoot que não se consegue usar. */
export class RespostaInesperadaError extends Error {
  /** O código HTTP da resposta (KAM-233: o arquivo lê o 404). */
  readonly estado: number;

  constructor(caminho: string, estado: number, detalhe: string) {
    super(`${caminho} respondeu ${estado}: ${detalhe}`);
    this.name = "RespostaInesperadaError";
    this.estado = estado;
  }
}

/** O que os dois objectos precisam para falar com a API. */
export interface Transporte {
  /** A base, sem barra no fim. O Chatwoot do compose entra por aqui. */
  readonly base?: string;
  /** O `fetch` a usar. Porta para que um teste unitário não abra socket. */
  readonly buscar?: typeof fetch;
  readonly esperaMaximaMs?: number;
}

/**
 * Uma chamada à API, com *timeout* e com a tradução dos erros.
 *
 * O *token* vai no cabeçalho `api_access_token` e **nunca** no corpo, na URL
 * ou numa mensagem de erro — é a mesma regra que o cliente da Meta já segue.
 * O `detalhe` de um erro leva o corpo da resposta **truncado**: um corpo de
 * erro do Chatwoot pode citar o pedido, e o pedido leva o resumo da conversa.
 *
 * **Toda a indisponibilidade vira `ProvedorIndisponivelError`**, e é isso que
 * faz a passagem degradar em vez de falhar: uma falha de rede, um *timeout* e
 * um 5xx são a mesma coisa para quem chama — o provedor não respondeu. Um 4xx
 * **não** é: é um pedido nosso errado, e degradar por causa dele esconderia um
 * defeito atrás de uma fila que nunca drenaria.
 */
class Chamador {
  readonly #base: string;
  readonly #buscar: typeof fetch;
  readonly #espera: number;

  constructor(transporte: Transporte) {
    this.#base = (transporte.base ?? BASE_POR_OMISSAO).replace(/\/+$/, "");
    this.#buscar = transporte.buscar ?? fetch;
    this.#espera = transporte.esperaMaximaMs ?? ESPERA_MAXIMA_MS;
  }

  /** Um pedido cujo corpo **não** interessa. */
  async vazio(
    metodo: string,
    caminho: string,
    token: string,
    corpo: Readonly<Record<string, unknown>>,
  ): Promise<void> {
    await this.#enviar(metodo, caminho, token, corpo);
  }

  /**
   * Um pedido cujo corpo se lê como JSON.
   *
   * **Um corpo que não é JSON numa resposta de sucesso levanta
   * `RespostaInesperadaError` e não `ProvedorIndisponivelError`**, e a
   * distinção é a correcção de um defeito. A primeira versão fazia `json()`
   * em todas as chamadas, mesmo nas duas que ignoram o valor, e o `catch`
   * convertia o `SyntaxError` em indisponibilidade: um 200 com corpo vazio
   * fazia o `openHandoff` degradar uma passagem **cuja conversa já tinha sido
   * criada** no provedor, que é a órfã que a ordem dos passos existe para
   * evitar. Um corpo que não entendemos é um mal-entendido nosso sobre a API,
   * e uma fila que o repetisse nunca drenava.
   */
  async json<T>(
    metodo: string,
    caminho: string,
    token: string,
    corpo: Readonly<Record<string, unknown>>,
  ): Promise<T> {
    const resposta = await this.#enviar(metodo, caminho, token, corpo);
    const texto = await resposta.text();
    try {
      return JSON.parse(texto) as T;
    } catch {
      throw new RespostaInesperadaError(
        caminho,
        resposta.status,
        `corpo nao e JSON: ${texto.slice(0, 120)}`,
      );
    }
  }

  async #enviar(
    metodo: string,
    caminho: string,
    token: string,
    corpo: Readonly<Record<string, unknown>>,
  ): Promise<Response> {
    const controlador = new AbortController();
    const relogio = setTimeout(() => controlador.abort(), this.#espera);
    try {
      const resposta = await this.#buscar(`${this.#base}${caminho}`, {
        method: metodo,
        headers: {
          "content-type": "application/json",
          api_access_token: token,
        },
        // Um `GET` não leva corpo: o `fetch` do Node recusa-o (a sonda do arquivo).
        ...(metodo === "GET" ? {} : { body: JSON.stringify(corpo) }),
        signal: controlador.signal,
      });
      if (resposta.status >= 500) {
        throw new ProvedorIndisponivelError(`${caminho} respondeu ${resposta.status}`, resposta.status);
      }
      if (!resposta.ok) {
        throw new RespostaInesperadaError(
          caminho,
          resposta.status,
          (await resposta.text()).slice(0, 200),
        );
      }
      return resposta;
    } catch (erro) {
      if (erro instanceof ProvedorIndisponivelError) throw erro;
      if (erro instanceof RespostaInesperadaError) throw erro;
      // Falha de rede ou `abort` do *timeout*: o provedor não respondeu. A
      // causa leva o **caminho** e não a URL completa, que leva a base — e a
      // base pode ter credenciais num ambiente mal configurado.
      throw new ProvedorIndisponivelError(
        `${caminho}: ${erro instanceof Error ? erro.name : "erro desconhecido"}`,
      );
    } finally {
      clearTimeout(relogio);
    }
  }
}

/** O que o Chatwoot tem não bate com o que a linha ou o nome diz. **Sem ids**: o motivo é uma etiqueta fixa. */
export class ContaIncoerenteError extends Error {
  readonly motivo: "utilizador" | "bot" | "duas_contas";

  constructor(motivo: ContaIncoerenteError["motivo"]) {
    super(`a conta de atendimento nao e coerente no provedor: ${motivo}`);
    this.name = "ContaIncoerenteError";
    this.motivo = motivo;
  }
}

/** O que o `recolherConta` devolve. `criada`: a conta nasceu nesta chamada. */
export interface ContaRecolhida extends ContaCriada {
  readonly criada: boolean;
}

interface UtilizadorDoChatwoot {
  readonly id: number;
  readonly access_token: string;
  readonly accounts?: readonly { readonly id: number; readonly name: string }[];
}

interface BotDoChatwoot {
  readonly id: number;
  readonly name: string;
  readonly account_id: number | null;
  readonly access_token: string;
}

export interface ConfiguracaoDoProvisionamento extends Transporte {
  /** O *token* da **Platform API**. Só o provisionamento o tem. */
  readonly tokenDaPlataforma: string;
  /** Para onde o *agent bot* manda os *callbacks*: o nosso HND. */
  readonly urlDeSaida: string;
  /**
   * A palavra-passe do utilizador da conta, pedida ao cofre.
   *
   * **Porta e não valor**, e não é cerimónia: a Platform API exige uma
   * palavra-passe para criar um utilizador, e uma que viesse num literal deste
   * ficheiro seria a mesma em todas as contas de todas as PMEs. Quem a gera é
   * quem tem o cofre. O Chatwoot recusa com 422 se ela não tiver maiúscula e
   * dígito — medido no spike.
   */
  readonly palavraPasseDoUtilizador: () => Promise<string>;
}

/**
 * O provisionamento: cria conta, utilizador, *inbox* e bot.
 *
 * É o único objecto que tem o *token* da Platform API, e por isso o único que
 * pode criar qualquer coisa. Vive no serviço de *provisioning* (KAM-091) e
 * **não** no caminho que atende conversas.
 */
export class ProvisionadorDoChatwoot implements ProvisionadorDoProvedor {
  readonly #chamador: Chamador;
  readonly #tokenDaPlataforma: string;
  readonly #urlDeSaida: string;
  readonly #palavraPasse: () => Promise<string>;

  constructor(configuracao: ConfiguracaoDoProvisionamento) {
    this.#chamador = new Chamador(configuracao);
    this.#tokenDaPlataforma = configuracao.tokenDaPlataforma;
    this.#urlDeSaida = configuracao.urlDeSaida;
    this.#palavraPasse = configuracao.palavraPasseDoUtilizador;
  }

  /**
   * Cria conta, utilizador da conta, *inbox* de tipo `api` e *agent bot*, e
   * liga o bot ao *inbox*.
   *
   * **Sete pedidos: os seis cuja ordem o spike mediu e, no fim, a leitura do
   * `secret` do bot (KAM-333, `lerSegredoDoBot`).** Cada um depende do
   * anterior: o utilizador precisa da conta para se lhe ligar, o *inbox*
   * precisa do *token* do utilizador, o `set_agent_bot` precisa do *inbox* e
   * do bot. A primeira versão fazia três, dois deles com o *token* errado.
   *
   * **O `account_id` do bot vai sempre preenchido**, e é a asserção do critério
   * 1 («um *agent bot* com `account_id` nulo é impossível por construção»). A
   * razão está confirmada no código do Chatwoot (`E4` §2.2): um bot com
   * `account_id` nulo é **global e acessível a todas as contas** — isto é, um
   * bot de uma PME a poder ler as conversas de todas as outras.
   *
   * **Se isto falhar a meio, fica o que já foi criado.** Não há transacção do
   * lado do provedor e não a podemos inventar; o que se faz é a ordem que deixa
   * o destroço mais inofensivo — a conta e o utilizador antes do *inbox*, e o
   * bot depois do *inbox*, porque um bot ligado a nada não recebe nada, e um
   * *inbox* sem bot não encaminha nada. O que **não** se pode deixar é a linha
   * na nossa base sem os identificadores, e é por isso que quem chama só a
   * escreve depois de isto devolver.
   */
  async criarConta(tenantId: string, nomeDaLoja?: string): Promise<ContaCriada> {
    const conta = await this.#chamador.json<{ id: number }>(
      "POST",
      "/platform/api/v1/accounts",
      this.#tokenDaPlataforma,
      { name: nomeDaConta(tenantId, nomeDaLoja), locale: LINGUA_DO_ATENDIMENTO },
    );

    // O utilizador da conta. É o `access_token` **dele** que os endpoints
    // `/api/v1/accounts/…` aceitam — medido: o da plataforma dá 401.
    const utilizador = await this.#chamador.json<{
      id: number;
      access_token: string;
    }>("POST", "/platform/api/v1/users", this.#tokenDaPlataforma, {
      name: `kamba-provisioner-${tenantId}`,
      email: `kamba-${tenantId}@handoff.invalid`,
      password: await this.#palavraPasse(),
    });
    if (!utilizador.access_token) {
      throw new RespostaInesperadaError(
        "/platform/api/v1/users",
        200,
        "utilizador criado sem access_token; sem ele nao ha token de conta",
      );
    }

    await this.#chamador.vazio(
      "POST",
      `/platform/api/v1/accounts/${conta.id}/account_users`,
      this.#tokenDaPlataforma,
      { user_id: utilizador.id, role: PAPEL_DO_UTILIZADOR },
    );

    const caixa = await this.#chamador.json<{ id: number }>(
      "POST",
      `/api/v1/accounts/${conta.id}/inboxes`,
      utilizador.access_token,
      {
        name: NOME_DA_CAIXA,
        // Sem `webhook_url` (KAM-333): o *agent bot* recebe as mesmas mensagens e os mesmos
        // estados, e o *webhook* da *inbox* assinava com outro `secret`, que a API nao deixa fixar.
        channel: { type: TIPO_DE_INBOX },
      },
    );

    const bot = await this.#chamador.json<{ id: number; access_token: string }>(
      "POST",
      "/platform/api/v1/agent_bots",
      this.#tokenDaPlataforma,
      {
        name: `kamba-bot-${tenantId}`,
        // **Nunca nulo.** Ver a nota do método: um bot sem conta é global.
        account_id: conta.id,
        bot_type: TIPO_DE_BOT,
        outgoing_url: this.#urlDeSaida,
      },
    );
    if (!bot.access_token) {
      throw new RespostaInesperadaError(
        "/platform/api/v1/agent_bots",
        200,
        "bot criado sem access_token; sem ele nao se abre conversa nenhuma",
      );
    }

    // **A ligação do bot ao inbox**, que faltava e sem a qual nada funciona: o
    // `POST /conversations` dá 404 e o bot não recebe os `callbacks` do inbox.
    // Endpoint da conta, logo com o token do utilizador.
    await this.#chamador.vazio(
      "POST",
      `/api/v1/accounts/${conta.id}/inboxes/${caixa.id}/set_agent_bot`,
      utilizador.access_token,
      { agent_bot: bot.id },
    );

    const contaCriada = { accountId: conta.id, inboxId: caixa.id, botId: bot.id, providerUserId: utilizador.id };
    return {
      conta: contaCriada,
      tokenDoBot: bot.access_token,
      tokenDoUtilizador: utilizador.access_token,
      segredoDoBot: await this.lerSegredoDoBot(contaCriada, utilizador.access_token),
    };
  }

  /**
   * O `secret` do *agent bot*, com que o Chatwoot assina os *callbacks* (KAM-333).
   *
   * **O Chatwoot gera-o e ignora o que se lhe mande:** a Platform API não aceita o
   * `secret` na criação e não o devolve. A API da conta devolve-o a um administrador
   * (`PAPEL_DO_UTILIZADOR`). CONFIRMADO no v4.18.0 de *staging* a 2026-12-11.
   */
  async lerSegredoDoBot(conta: Pick<ContaDeAtendimento, "accountId" | "botId">, tokenDoUtilizador: string): Promise<string> {
    const caminho = `/api/v1/accounts/${conta.accountId}/agent_bots/${conta.botId}`;
    const lido = await this.#chamador.json<{ secret?: unknown }>("GET", caminho, tokenDoUtilizador, {});
    if (typeof lido.secret !== "string" || lido.secret.length === 0) {
      throw new RespostaInesperadaError(caminho, 200, "o bot veio sem secret; sem ele nenhum callback se verifica");
    }
    return lido.secret;
  }

  /**
   * A conta do *tenant* com os três segredos, lida do Chatwoot, **criando só o que
   * faltar** (KAM-448). Correr duas vezes não cria uma segunda conta.
   *
   * Com a conta conhecida (a linha da `handoff_accounts`), só lê. Sem ela, retoma
   * uma criação que ficou a meio pelos nomes, que derivam do *tenant*: o
   * utilizador pelo *email* (o `POST /users` devolve o que já existe, sem lhe
   * mudar a palavra-passe), a conta, a *inbox* e o bot pelo nome. CONFIRMADO no
   * código do v4.18.0; NÃO VERIFICADO contra um Chatwoot a correr.
   */
  async recolherConta(tenantId: string, conhecida: ContaDeAtendimento | null, nomeDaLoja?: string): Promise<ContaRecolhida> {
    const nome = nomeDaConta(tenantId, nomeDaLoja);
    return conhecida === null ? this.#retomarOuCriar(tenantId, nome) : this.#lerConta(conhecida, nome);
  }

  /**
   * O que quem atende lê (KAM-647): o nome da loja e a língua, numa conta que nasceu sem eles. Só escreve quando o nome
   * mudou, para não repor a língua a quem a trocou no Chatwoot.
   */
  async #acertar(conta: Pick<ContaDeAtendimento, "accountId" | "inboxId">, tem: string | undefined, nome: string, tokenDoUtilizador: string): Promise<void> {
    if (tem === nome) return;
    // A conta no fim: é o nome dela que diz que está tudo acertado, e uma volta que pare a meio repete-se inteira.
    await this.#chamador.vazio("PATCH", `/api/v1/accounts/${conta.accountId}/inboxes/${conta.inboxId}`, tokenDoUtilizador, { name: NOME_DA_CAIXA });
    await this.#plataforma("PATCH", `/accounts/${conta.accountId}`, { name: nome, locale: LINGUA_DO_ATENDIMENTO });
  }

  async #lerConta(conta: ContaDeAtendimento, nome: string): Promise<ContaRecolhida> {
    const utilizador = await this.#plataforma<UtilizadorDoChatwoot>("GET", `/users/${conta.providerUserId}`);
    const bot = await this.#plataforma<BotDoChatwoot>("GET", `/agent_bots/${conta.botId}`);
    // A linha pode apontar para o que já não é dela: gravar o segredo de outra conta
    // punha uma loja a ler as conversas de outra.
    const lida = (utilizador.accounts ?? []).find((c) => c.id === conta.accountId);
    if (lida === undefined) throw new ContaIncoerenteError("utilizador");
    if (bot.account_id !== conta.accountId) throw new ContaIncoerenteError("bot");
    const recolhida = { ...(await this.#comSegredos(conta, utilizador, bot)), criada: false };
    try {
      await this.#acertar(conta, lida.name, nome, recolhida.tokenDoUtilizador);
    } catch {
      // Só o nome e a língua ficam por acertar, e a volta seguinte tenta outra vez: quem repete isto vem repor os segredos.
    }
    return recolhida;
  }

  async #retomarOuCriar(tenantId: string, nome: string): Promise<ContaRecolhida> {
    const utilizador = await this.#plataforma<UtilizadorDoChatwoot>("POST", "/users", {
      name: `kamba-provisioner-${tenantId}`,
      email: `${nomeDaConta(tenantId)}@handoff.invalid`,
      password: await this.#palavraPasse(),
    });
    const suas = (utilizador.accounts ?? []).filter((c) => tenantDaConta(c.name) === tenantId);
    if (suas.length > 1) throw new ContaIncoerenteError("duas_contas");
    let accountId = suas[0]?.id;
    let tem = suas[0]?.name;
    let criada = false;
    if (accountId === undefined) {
      // Uma criação que parou antes de ligar o utilizador deixou a conta sem ninguém: usa-se essa.
      const soltas = await contasDoTenant(this.#chamador, this.#tokenDaPlataforma, tenantId);
      if (soltas !== null && soltas.length > 1) throw new ContaIncoerenteError("duas_contas");
      accountId = soltas?.[0]?.id;
      tem = soltas?.[0]?.name;
      if (accountId === undefined) {
        accountId = (await this.#plataforma<{ id: number }>("POST", "/accounts", { name: nome, locale: LINGUA_DO_ATENDIMENTO })).id;
        tem = nome;
        criada = true;
      }
      try {
        await this.#plataforma("POST", `/accounts/${accountId}/account_users`, {
          user_id: utilizador.id,
          role: PAPEL_DO_UTILIZADOR,
        });
      } catch (erro) {
        // Sem a lista, a tentativa seguinte não achava esta conta e criava outra: apaga-se já, que só agora se sabe qual é.
        // Com a lista boa fica: a tentativa seguinte retoma-a, e apagá-la era o que partia a lista.
        if (criada && soltas === null) {
          await this.#chamador
            .vazio("DELETE", `/platform/api/v1/accounts/${accountId}`, this.#tokenDaPlataforma, {})
            .catch(() => undefined);
        }
        throw erro;
      }
    }

    const daConta = `/api/v1/accounts/${accountId}`;
    const caixas = await this.#chamador.json<{ payload: { id: number; name: string; channel_type: string }[] }>(
      "GET", `${daConta}/inboxes`, utilizador.access_token, {},
    );
    const caixa =
      caixas.payload.find((i) => (i.name === NOME_DA_CAIXA || i.name === nomeDaConta(tenantId)) && i.channel_type === "Channel::Api") ??
      (await this.#chamador.json<{ id: number }>("POST", `${daConta}/inboxes`, utilizador.access_token, {
        name: NOME_DA_CAIXA,
        channel: { type: TIPO_DE_INBOX },
      }));

    const bots = await this.#plataforma<BotDoChatwoot[]>("GET", "/agent_bots");
    const bot =
      bots.find((b) => b.account_id === accountId && b.name === `kamba-bot-${tenantId}`) ??
      (await this.#plataforma<BotDoChatwoot>("POST", "/agent_bots", {
        name: `kamba-bot-${tenantId}`,
        account_id: accountId,
        bot_type: TIPO_DE_BOT,
        outgoing_url: this.#urlDeSaida,
      }));
    await this.#chamador.vazio("POST", `${daConta}/inboxes/${caixa.id}/set_agent_bot`, utilizador.access_token, {
      agent_bot: bot.id,
    });
    const conta = { accountId, inboxId: caixa.id, botId: bot.id, providerUserId: utilizador.id };
    const recolhida = { ...(await this.#comSegredos(conta, utilizador, bot)), criada };
    await this.#acertar(conta, tem, nome, recolhida.tokenDoUtilizador);
    return recolhida;
  }

  async #comSegredos(conta: ContaDeAtendimento, utilizador: UtilizadorDoChatwoot, bot: BotDoChatwoot): Promise<ContaCriada> {
    if (!utilizador.access_token) throw new RespostaInesperadaError("/platform/api/v1/users", 200, "utilizador sem access_token");
    if (!bot.access_token) throw new RespostaInesperadaError("/platform/api/v1/agent_bots", 200, "bot sem access_token");
    return {
      conta,
      tokenDoBot: bot.access_token,
      tokenDoUtilizador: utilizador.access_token,
      segredoDoBot: await this.lerSegredoDoBot(conta, utilizador.access_token),
    };
  }

  #plataforma<T>(metodo: string, caminho: string, corpo: Readonly<Record<string, unknown>> = {}): Promise<T> {
    return this.#chamador.json<T>(metodo, `/platform/api/v1${caminho}`, this.#tokenDaPlataforma, corpo);
  }
}

/** Como se distingue um cliente de outro sem dizer quem é: quatro letras da chave opaca (KAM-647, ADR-010). *Proposta*. */
export const nomeDoContacto = (chaveDoContacto: string): string => `Cliente ${chaveDoContacto.slice(0, 4).toUpperCase()}`;

const MARCA_DA_CONTA = "kamba-";
const ENTRE_O_NOME_E_A_MARCA = " · ";
/** O que cabe do nome da loja. *Proposta*. */
const MAXIMO_DO_NOME_DA_LOJA = 80;
/** Português europeu no `languages.rb` do v4.18.0 (CONFIRMADO na imagem). Uma pessoa pode escolher outra no perfil dela. */
export const LINGUA_DO_ATENDIMENTO = "pt";
/** O nome da *inbox*, que quem atende lê na coluna do lado: uma conta só tem esta. */
export const NOME_DA_CAIXA = "WhatsApp";

/**
 * O nome da conta de um *tenant*: o da loja, para quem atende a reconhecer, e no fim a marca com o identificador. **É pela
 * marca**, e não pelo nome da loja, que se retoma e se desfaz uma criação a meio: duas lojas podem ter o mesmo nome.
 */
export function nomeDaConta(tenantId: string, nomeDaLoja = ""): string {
  const legivel = [...nomeDaLoja.replace(/[\s\p{Cc}\p{Cf}]+/gu, " ").trim()].slice(0, MAXIMO_DO_NOME_DA_LOJA).join("").trim();
  return `${legivel === "" ? "" : `${legivel}${ENTRE_O_NOME_E_A_MARCA}`}${MARCA_DA_CONTA}${tenantId}`;
}

/** O *tenant* de uma conta pelo nome dela, ou `null`. Vale a última marca: o que a loja escreveu no nome vem antes. */
export function tenantDaConta(nome: string): string | null {
  const marca = nome.split(ENTRE_O_NOME_E_A_MARCA).at(-1) ?? "";
  return marca.startsWith(MARCA_DA_CONTA) ? marca.slice(MARCA_DA_CONTA.length) : null;
}

type ContaComNome = { readonly id: number; readonly name: string };

/** Quanto se espera antes de ler a lista outra vez, para um 500 de passagem não passar por lista partida. ***Proposta***. */
const ESPERA_ENTRE_LEITURAS_MS = 500;
/** Os números seguidos sem conta ao fim dos quais já não há mais. *Proposta*. */
export const CONTAS_EM_FALTA_ATE_PARAR = 100;
/** Quantas leituras se dão ao Chatwoot para acabar de apagar uma conta: 10 s. Medido vazio: menos de 1 s. ***Proposta***. */
const LEITURAS_ATE_DESAPARECER = 20;

const esperar = (ms: number): Promise<void> => new Promise((pronto) => setTimeout(pronto, ms));

/**
 * As contas deste *tenant*, na lista de todas, ou `null` se a lista estiver **partida**: apagar uma conta deixa no
 * Chatwoot a permissão dela, e daí em diante a lista responde 500 para sempre, seja qual for a loja. CONFIRMADO no
 * v4.18.0 a 2026-12-30: a primeira loja desfeita impedia todas as seguintes de nascer. Só dois 500 seguidos contam, e
 * outra falha qualquer sobe.
 *
 * shortcut: com a lista partida não se vê uma conta que ficou sem utilizador (o processo morreu entre os dois pedidos, ou
 * a resposta do primeiro perdeu-se). Fica vazia no Chatwoot, sem *inbox* nem conversas, e a loja nasce com outra; revê-se
 * se o Chatwoot passar a limpar a permissão.
 */
async function contasDoTenant(chamador: Chamador, token: string, tenantId: string): Promise<readonly ContaComNome[] | null> {
  return (await listaDeContas(chamador, token))?.filter((c) => tenantDaConta(c.name) === tenantId) ?? null;
}

async function listaDeContas(chamador: Chamador, token: string): Promise<readonly ContaComNome[] | null> {
  for (let leitura = 1; ; leitura += 1) {
    try {
      return (await chamador.json<readonly ContaComNome[]>("GET", "/platform/api/v1/accounts", token, {})).map(({ id, name }) => ({ id, name }));
    } catch (erro) {
      if (!(erro instanceof ProvedorIndisponivelError) || erro.estado !== 500) throw erro;
      if (leitura === 2) return null;
      await esperar(ESPERA_ENTRE_LEITURAS_MS);
    }
  }
}

/** O único estado para que se arquiva. Um valor fora do `enum` do Chatwoot dá 500 (medido). */
export const ESTADO_DA_CONTA_ARQUIVADA = "suspended";

/** A sonda que confirma que a base é um Chatwoot, antes de ler um 404 como «a conta já não está». */
export const CAMINHO_DA_SONDA = "/api";

export interface ConfiguracaoDoArquivo extends Transporte {
  /** O *token* da **Platform API**. Nunca é registado. */
  readonly tokenDaPlataforma: string;
}

/**
 * O arquivo da conta (KAM-233): `PATCH /platform/api/v1/accounts/<id>` com
 * `status: suspended`. Medido na imagem fixada (`docs/evidencia/KAM-233.md`
 * §5): 200 e o estado no corpo, 200 outra vez numa repetição, 404 numa conta
 * que não existe, e a conta suspensa a recusar com 401 a API dela, a *inbox*
 * incluída. O arquivo **não apaga nada**: quem apaga é o `apagarConta`, na purga
 * do D30 (KAM-332), porque o `DELETE` da conta destrói as conversas.
 */
export class ArquivoDoChatwoot implements ArquivoDoProvedor {
  readonly #chamador: Chamador;
  readonly #tokenDaPlataforma: string;

  constructor(configuracao: ConfiguracaoDoArquivo) {
    this.#chamador = new Chamador(configuracao);
    this.#tokenDaPlataforma = configuracao.tokenDaPlataforma;
  }

  async arquivarConta(accountId: number): Promise<DesfechoDoArquivo> {
    const caminho = `/platform/api/v1/accounts/${accountId}`;
    let conta: { status?: unknown };
    try {
      conta = await this.#chamador.json<{ status?: unknown }>("PATCH", caminho, this.#tokenDaPlataforma, {
        status: ESTADO_DA_CONTA_ARQUIVADA,
      });
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError) || erro.estado !== 404) throw erro;
      // A conta já não está lá: não há nada a arquivar (idempotente do lado de
      // fora). **Mas só se a base for um Chatwoot**: uma base errada, ou um proxy
      // à frente, dava 404 em todos os caminhos, e a conta ficava activa com o
      // passo escrito `inexistente` (achado 5 da revisão adversarial do
      // KAM-233). A `/api` é a sonda do *compose* (o `healthcheck` do serviço);
      // se ela também falha, o erro sobe.
      await this.#chamador.json<unknown>("GET", CAMINHO_DA_SONDA, this.#tokenDaPlataforma, {});
      return "inexistente";
    }
    if (conta.status !== ESTADO_DA_CONTA_ARQUIVADA) {
      throw new RespostaInesperadaError(caminho, 200, "a conta nao ficou suspensa");
    }
    return "arquivada";
  }

  /**
   * As contas de um *tenant*, achadas pelo utilizador dele e, se a lista responder, também pelo nome (KAM-530).
   *
   * O `POST /users` devolve o utilizador que já tem este *email*. Vai **sem palavra-passe**: se ele não existir, o
   * Chatwoot recusa com 422 em vez de o criar. `listaPartida` diz que uma conta sem utilizador podia estar lá e não se via.
   */
  async contasDaLoja(tenantId: string): Promise<{ readonly contas: readonly number[]; readonly listaPartida: boolean }> {
    let suas: readonly ContaComNome[] = [];
    try {
      const utilizador = await this.#chamador.json<UtilizadorDoChatwoot>("POST", "/platform/api/v1/users", this.#tokenDaPlataforma, {
        name: `kamba-provisioner-${tenantId}`,
        email: `${nomeDaConta(tenantId)}@handoff.invalid`,
      });
      suas = (utilizador.accounts ?? []).filter((c) => tenantDaConta(c.name) === tenantId);
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError) || erro.estado !== 422) throw erro;
    }
    const soltas = await contasDoTenant(this.#chamador, this.#tokenDaPlataforma, tenantId);
    return { contas: [...new Set([...suas, ...(soltas ?? [])].map((c) => c.id))], listaPartida: soltas === null };
  }

  /**
   * As contas que esta aplicação criou, todas (KAM-537). A lista do Chatwoot v4.18.0 responde 500 para sempre depois de
   * se apagar uma conta: aí perguntam-se uma a uma, pelo número, a partir do 1.
   *
   * Lido no código dele (`platform_controller.rb`): uma que não existe dá 404, e uma que não é desta aplicação dá 401.
   *
   * shortcut: pára ao fim de `CONTAS_EM_FALTA_ATE_PARAR` números seguidos sem conta, acima da maior que `conhecidas` traz, e
   * faz um pedido por número; rever quando houver milhares de contas, ou quando o Chatwoot corrigir a lista.
   */
  async todasAsContas(conhecidas: readonly number[]): Promise<readonly ContaComNome[]> {
    const lista = await listaDeContas(this.#chamador, this.#tokenDaPlataforma);
    if (lista !== null) return lista;
    // O 404 só quer dizer «não existe» se a base for um Chatwoot.
    await this.#chamador.json<unknown>("GET", CAMINHO_DA_SONDA, this.#tokenDaPlataforma, {});
    const achadas: ContaComNome[] = [];
    let ultima = conhecidas.reduce((a, b) => Math.max(a, b), 0);
    for (let id = 1; id <= ultima + CONTAS_EM_FALTA_ATE_PARAR; id += 1) {
      try {
        const { name } = await this.#chamador.json<ContaComNome>("GET", `/platform/api/v1/accounts/${id}`, this.#tokenDaPlataforma, {});
        achadas.push({ id, name });
      } catch (erro) {
        if (!(erro instanceof RespostaInesperadaError) || (erro.estado !== 404 && erro.estado !== 401)) throw erro;
        if (erro.estado === 404) continue;
      }
      ultima = Math.max(ultima, id);
    }
    return achadas;
  }

  /** O nome de uma conta, ou `null` se já não existe. */
  async nomeDe(accountId: number): Promise<string | null> {
    try {
      return (await this.#chamador.json<ContaComNome>("GET", `/platform/api/v1/accounts/${accountId}`, this.#tokenDaPlataforma, {})).name;
    } catch (erro) {
      if (erro instanceof RespostaInesperadaError && erro.estado === 404) return null;
      throw erro;
    }
  }

  /**
   * Só volta quando a conta já não existe. O `DELETE` responde 200 e quem apaga é um *job* do Chatwoot: com os
   * *jobs* dele parados, a conta ficava viva e dava-se por apagada.
   */
  async esperarQueDesapareca(accountId: number): Promise<void> {
    for (let leitura = 1; (await this.nomeDe(accountId)) !== null; leitura += 1) {
      if (leitura === LEITURAS_ATE_DESAPARECER) {
        throw new RespostaInesperadaError(`/platform/api/v1/accounts/${accountId}`, 200, "a conta ainda nao desapareceu");
      }
      await esperar(ESPERA_ENTRE_LEITURAS_MS);
    }
  }

  /**
   * A conta apagada, com as conversas dela (KAM-332, critério 6): a purga do D30.
   *
   * `DELETE /platform/api/v1/accounts/<id>` com o *token* da Platform API. Medido na
   * v4.18.0 (`docs/evidencia/KAM-530.md`): **o 200 só diz que o pedido ficou na
   * fila**, e quem apaga é um *job* do Chatwoot. Quem precisa da conta fora chama
   * a seguir o `esperarQueDesapareca`.
   *
   * O 404 conta como «já não existe» **só com duas confirmações**: a sonda diz
   * que a base é um Chatwoot (achado 5 do KAM-233), e a leitura da própria conta,
   * na família da rota do `PATCH` medido, também dá 404. Uma imagem que não
   * encaminhasse o `DELETE` respondia 404 a ele e 200 à leitura: a unidade
   * falha, em vez de dar por apagadas conversas que ficaram (revisão adversarial).
   */
  async apagarConta(accountId: number): Promise<"apagada" | "inexistente"> {
    try {
      await this.#chamador.vazio("DELETE", `/platform/api/v1/accounts/${accountId}`, this.#tokenDaPlataforma, {});
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError) || erro.estado !== 404) throw erro;
      await this.#chamador.json<unknown>("GET", CAMINHO_DA_SONDA, this.#tokenDaPlataforma, {});
      try {
        await this.#chamador.json<unknown>("GET", `/platform/api/v1/accounts/${accountId}`, this.#tokenDaPlataforma, {});
      } catch (lida) {
        if (lida instanceof RespostaInesperadaError && lida.estado === 404) return "inexistente";
        throw lida;
      }
      throw erro;
    }
    return "apagada";
  }
}

/** Quantas conversas uma volta apaga em cada loja. ***Proposta***: as que ficam vão na volta seguinte. */
export const MAXIMO_POR_VOLTA = 1_000;

/**
 * As conversas paradas de uma conta, e o fim delas (KAM-564), com o *token* do utilizador da conta: apagar
 * uma conversa é de administrador, e o do *bot* responde 401.
 *
 * O `DELETE` responde logo e quem apaga é um *job* do Chatwoot, com as mensagens e os anexos. Por isso
 * lêem-se primeiro as que há a apagar e só depois se apaga: a lista não muda entre as duas coisas.
 * CONFIRMADO contra a v4.18.0 fixada (`docs/evidencia/KAM-564.md`).
 */
export class PurgaDoChatwoot {
  readonly #chamador: Chamador;

  constructor(transporte: Transporte) {
    this.#chamador = new Chamador(transporte);
  }

  /** As conversas sem actividade desde antes de `limite`, da mais parada para a mais recente. */
  async paradas(accountId: number, token: string, limite: Date): Promise<readonly { readonly id: number; readonly parada: Date }[]> {
    const caminho = `/api/v1/accounts/${accountId}/conversations`;
    const achadas = new Map<number, Date>();
    for (let pagina = 1; achadas.size < MAXIMO_POR_VOLTA; pagina += 1) {
      const lida = await this.#chamador.json<{ data?: { payload?: { id?: unknown; last_activity_at?: unknown }[] } }>(
        "GET", `${caminho}?status=all&assignee_type=all&sort_by=last_activity_at_asc&page=${pagina}`, token, {},
      );
      const linhas = lida.data?.payload;
      if (!Array.isArray(linhas)) throw new RespostaInesperadaError(caminho, 200, "a lista de conversas veio sem payload");
      const antes = achadas.size;
      for (const { id, last_activity_at: hora } of linhas) {
        // Sem hora não se sabe se está parada, e apagar não se desfaz.
        if (typeof id !== "number" || typeof hora !== "number" || hora <= 0) {
          throw new RespostaInesperadaError(caminho, 200, "uma conversa veio sem id ou sem last_activity_at");
        }
        if (hora * 1_000 < limite.getTime()) achadas.set(id, new Date(hora * 1_000));
      }
      // Uma página que não trouxe nenhuma nova é o fim das paradas (ou da lista).
      if (achadas.size === antes) break;
    }
    return [...achadas].slice(0, MAXIMO_POR_VOLTA).map(([id, parada]) => ({ id, parada }));
  }

  /**
   * Apaga a conversa, se continuar parada desde antes de `limite`: entre a lista e a vez dela pode ter chegado uma
   * mensagem. `false` se já não há o que apagar. Um 404 é uma que o *job* de outra volta já levou.
   *
   * shortcut: uma mensagem que chegue entre esta leitura e o *job* do Chatwoot (segundos) sai com a conversa; revê-se
   * se o Chatwoot passar a aceitar uma condição no `DELETE`.
   */
  async apagarConversa(accountId: number, token: string, id: number, limite: Date): Promise<boolean> {
    const caminho = `/api/v1/accounts/${accountId}/conversations/${id}`;
    try {
      const { last_activity_at: hora } = await this.#chamador.json<{ last_activity_at?: unknown }>("GET", caminho, token, {});
      if (typeof hora !== "number" || hora <= 0) throw new RespostaInesperadaError(caminho, 200, "a conversa veio sem last_activity_at");
      if (hora * 1_000 >= limite.getTime()) return false;
      await this.#chamador.vazio("DELETE", caminho, token, {});
      return true;
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError) || erro.estado !== 404) throw erro;
      return false;
    }
  }

  /**
   * Apaga um só cliente (KAM-576): as conversas do contacto com esta chave opaca, e depois o contacto. **`true` só
   * quando o Chatwoot já não o tem**: ele apaga as conversas numa fila, e quem chama volta até não haver nenhuma.
   */
  async apagarContacto(accountId: number, token: string, chaveDoContacto: string): Promise<boolean> {
    const conta = `/api/v1/accounts/${accountId}`;
    const id = await this.#contactoCom(conta, token, chaveDoContacto);
    if (id === null) return true;
    const caminho = `${conta}/contacts/${id}/conversations`;
    const { payload } = await this.#chamador.json<{ payload?: { id?: unknown }[] }>("GET", caminho, token, {});
    if (!Array.isArray(payload)) throw new RespostaInesperadaError(caminho, 200, "as conversas do contacto vieram sem payload");
    if (payload.length === 0) {
      await this.#apagarSeExistir(`${conta}/contacts/${id}`, token);
      return (await this.#contactoCom(conta, token, chaveDoContacto)) === null;
    }
    for (const { id: conversa } of payload) {
      if (typeof conversa !== "number") throw new RespostaInesperadaError(caminho, 200, "uma conversa veio sem id");
      await this.#apagarSeExistir(`${conta}/conversations/${conversa}`, token);
    }
    return false;
  }

  /** A pesquisa é um `LIKE`: só conta a chave **igual** (a nota do `#origemDoContacto`). */
  async #contactoCom(conta: string, token: string, chaveDoContacto: string): Promise<number | null> {
    const caminho = `${conta}/contacts/search?q=${encodeURIComponent(chaveDoContacto)}`;
    const { payload } = await this.#chamador.json<{ payload?: { id?: unknown; identifier?: unknown }[] }>("GET", caminho, token, {});
    if (!Array.isArray(payload)) throw new RespostaInesperadaError("/contacts/search", 200, "a pesquisa veio sem payload");
    const achado = payload.find((c) => c.identifier === chaveDoContacto);
    if (achado === undefined) return null;
    if (typeof achado.id !== "number") throw new RespostaInesperadaError("/contacts/search", 200, "o contacto veio sem id");
    return achado.id;
  }

  async #apagarSeExistir(caminho: string, token: string): Promise<void> {
    try {
      await this.#chamador.vazio("DELETE", caminho, token, {});
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError) || erro.estado !== 404) throw erro;
    }
  }
}

export interface Configuracao extends Transporte {
  /** O *token* do *agent bot* de uma conta. Nunca é registado. */
  readonly tokenDoBot: (conta: ContaDeAtendimento) => Promise<string>;
  /**
   * O *token* do utilizador da conta. Nunca é registado.
   *
   * Existe porque o do bot responde 401 a criar contactos, e a conversa quer um
   * contacto que exista. São duas portas e não uma por isso: os dois alcances
   * são diferentes e trocá-los dá 401 numa direcção e poder a mais na outra.
   */
  readonly tokenDoUtilizador: (conta: ContaDeAtendimento) => Promise<string>;
  /** Para onde o *agent bot* manda os *callbacks*: o nosso HND. */
  readonly urlDeSaida: string;
}

/**
 * O cliente de execução: abre, espelha e fecha.
 *
 * **Não tem o *token* da Platform API**, e é isso que o distingue do
 * provisionamento: um processo que atenda conversas não pode criar contas.
 */
export class ClienteDoChatwoot implements ClienteDoProvedor {
  readonly #chamador: Chamador;
  readonly #tokenDoBot: (conta: ContaDeAtendimento) => Promise<string>;
  readonly #tokenDoUtilizador: (conta: ContaDeAtendimento) => Promise<string>;
  readonly #urlDeSaida: string;

  constructor(configuracao: Configuracao) {
    this.#chamador = new Chamador(configuracao);
    this.#tokenDoBot = configuracao.tokenDoBot;
    this.#tokenDoUtilizador = configuracao.tokenDoUtilizador;
    this.#urlDeSaida = configuracao.urlDeSaida;
  }

  /**
   * O `source_id` do contacto nesta caixa, com o *token* do utilizador (o do bot
   * responde 401 aqui). Cria o contacto; se ele já existe — o segundo pedido de
   * humano do mesmo cliente —, o Chatwoot responde 422 «Identifier has already
   * been taken» (medido em staging, KAM-376) e procura-se o que lá está.
   */
  async #origemDoContacto(abertura: Pick<AberturaNoProvedor, "conta" | "chaveDoContacto">): Promise<{ origem: string; contactoId: number | null }> {
    const token = await this.#tokenDoUtilizador(abertura.conta);
    const conta = `/api/v1/accounts/${abertura.conta.accountId}`;
    let recusa: string;
    try {
      // A forma da resposta é `payload.contact`, medida no spike — ler `payload`
      // directamente dá um objecto sem `contact_inboxes`.
      const contacto = await this.#chamador.json<{
        payload: { contact: { id?: number; contact_inboxes?: { source_id?: string }[] } };
      }>("POST", `${conta}/contacts`, token, {
        inbox_id: abertura.conta.inboxId,
        // O `identifier` é a chave opaca. Nada de telefone, nada de nome: o
        // provedor não precisa de saber quem é para mostrar a conversa.
        identifier: abertura.chaveDoContacto,
        // KAM-647: sem nada aqui, todas as conversas liam-se iguais na lista. Sai da mesma chave, e não diz quem é.
        name: nomeDoContacto(abertura.chaveDoContacto),
      });
      const origem = contacto.payload?.contact?.contact_inboxes?.[0]?.source_id;
      if (!origem) {
        throw new RespostaInesperadaError(
          "/contacts",
          200,
          "contacto criado sem contact_inboxes[0].source_id, e e esse que a " +
            "conversa aponta",
        );
      }
      return { origem, contactoId: contacto.payload.contact.id ?? null };
    } catch (erro) {
      if (!(erro instanceof RespostaInesperadaError && erro.estado === 422)) throw erro;
      recusa = erro.message;
    }
    // A pesquisa é um `LIKE '%q%'` sobre o `identifier`, entre outros campos:
    // fica só o contacto cuja chave é **igual**, e a ligação dele a esta caixa.
    // shortcut: le so a primeira pagina (15) e a chave vai no URL e nos erros; vale
    // porque a chave e um sha256 hex (so o contacto certo a contem, e ja sai como
    // `identifier`); revê-se se a chave deixar de ser um hash.
    const caminho = `${conta}/contacts/search?q=${encodeURIComponent(abertura.chaveDoContacto)}&include_contact_inboxes=true`;
    const achados = await this.#chamador.json<{
      payload?: { id?: number; identifier?: string; contact_inboxes?: { source_id?: string; inbox?: { id?: number } }[] }[];
    }>("GET", caminho, token, {});
    const achado = achados.payload?.find((c) => c.identifier === abertura.chaveDoContacto);
    const origem = achado?.contact_inboxes?.find((ci) => ci.inbox?.id === abertura.conta.inboxId)?.source_id;
    if (!origem) {
      // shortcut: um contacto que existe sem ligacao a esta caixa nao se liga aqui
      // (POST .../contact_inboxes), porque a caixa de um tenant nao muda; revê-se se mudar.
      throw new RespostaInesperadaError(
        "/contacts/search",
        200,
        `a criacao recusou (${recusa.slice(0, 160)}) e a pesquisa nao achou o contacto ligado a esta caixa`,
      );
    }
    return { origem, contactoId: achado?.id ?? null };
  }

  /**
   * Cria o contacto, a conversa e deixa a nota privada. O `status: "open"` do pedido não
   * vinga numa caixa com *bot* activo, que cria `pending`: é o `abrirAosAgentes`, pelo *job*
   * `aberta`, que a põe em `open` (KAM-333).
   *
   * **O `pending → open` com o *token* do bot está CONFIRMADO** pelo spike do
   * critério 8 — 200, com `"current_status":"open"` no corpo —, e é por isso
   * que o plano B (um utilizador-serviço com *token* da Application API) não é
   * preciso e fica arquivado. O que o spike mudou aqui foi outra coisa: **o
   * contacto**, que tem de existir antes da conversa.
   *
   * O `handoffId` vai nos `custom_attributes`, que é por onde o `openHandoff`
   * «procura a conversa por atributo» (critério 4). É do lado deles e segue a
   * convenção deles: `handoffId` em *camelCase*, como o critério escreve.
   *
   * **A chave do contacto é opaca e não é o nosso `contact_id`.** Ver a nota do
   * `PedidoDeHandoff`: a primeira versão mandava o nosso identificador no
   * `source_id`, o que era uma fuga contra o ADR-010 e, de qualquer modo, um
   * 404 — o provedor quer um `source_id` que ele próprio emitiu.
   */
  async abrirConversa(abertura: AberturaNoProvedor): Promise<string> {
    const { origem, contactoId } = await this.#origemDoContacto(abertura);

    const token = await this.#tokenDoBot(abertura.conta);
    // KAM-379: no `reabrir` de uma passagem `degraded`, a tentativa anterior pode ter criado a
    // conversa e falhado na nota. Reencontra-se pelo atributo em vez de criar uma segunda.
    // shortcut: so reencontra a conversa ja visivel na lista; um POST que estourou o tecto e o
    // Chatwoot concluiu depois ainda pode dar segunda conversa; revê-se se staging medir duplicados.
    let conversa: { id: number } | undefined = abertura.reencontrar
      ? await this.#conversaDoContacto(abertura.conta, contactoId, ATRIBUTO_DO_HANDOFF, abertura.handoffId)
      : undefined;
    const criada = conversa === undefined;
    if (conversa === undefined) {
      conversa = await this.#chamador.json<{ id: number }>(
        "POST",
        `/api/v1/accounts/${abertura.conta.accountId}/conversations`,
        token,
        {
          inbox_id: abertura.conta.inboxId,
          source_id: origem,
          status: "open",
          custom_attributes: { [ATRIBUTO_DO_HANDOFF]: abertura.handoffId },
        },
      );
    }
    // A nota privada com o resumo. **Depois** da conversa e não no mesmo
    // pedido: se esta falhar, a conversa existe e alguém a atende sem o
    // resumo — o contrário (resumo sem conversa) não serve a ninguém. E é
    // `vazio`: o corpo não interessa, e lê-lo como JSON fazia um 200 mal
    // formado degradar uma passagem já aberta.
    try {
      await this.#chamador.vazio(
        "POST",
        `/api/v1/accounts/${abertura.conta.accountId}/conversations/${conversa.id}/messages`,
        token,
        { content: abertura.resumo, message_type: "outgoing", private: true },
      );
    } catch (erro) {
      // KAM-379: na primeira abertura, uma recusa fecha a passagem do nosso lado (KAM-378) e o id
      // não volta; a conversa criada fecha-se lá, em vez de ficar órfã à vista dos agentes. No
      // `reabrir` não se fecha: a passagem continua `degraded`, a fila repete e reencontra-a, e o
      // eco `resolved` de um fecho nosso fechá-la-ia como resolvida por um humano que não houve.
      // Uma indisponibilidade deixa-a sempre aberta. Nunca se fecha a que já existia.
      // shortcut: o fecho e melhor-esforco e sem registo (o cliente nao tem logger); se falhar, a
      // orfa fica como antes do KAM-379; revê-se se o painel mostrar conversas sem passagem.
      if (criada && !abertura.reencontrar && !(erro instanceof ProvedorIndisponivelError)) {
        await this.fecharConversa(abertura.conta, String(conversa.id)).catch(() => undefined);
      }
      // A recusa sobe em qualquer caso: é o erro que o `openHandoff` regista. Uma nota que chegou a
      // ser escrita mas cuja resposta se perdeu repete-se na reabertura (resumo duplicado, sem dano).
      throw erro;
    }
    return String(conversa.id);
  }

  /**
   * A conversa do contacto com `atributo = valor` que não está `resolved`, ou nenhuma (KAM-377,
   * KAM-379). Com o *token* do utilizador; sem `contactoId` não há onde procurar.
   *
   * shortcut: lê só a lista que o Chatwoot devolve (as conversas mais recentes do contacto, num
   * número que não verificámos); revê-se se um contacto juntar mais conversas do que cabem nela.
   */
  async #conversaDoContacto(
    conta: ContaDeAtendimento,
    contactoId: number | null,
    atributo: string,
    valor: string,
  ): Promise<{ id: number; status: string | undefined } | undefined> {
    if (contactoId === null) return undefined;
    const token = await this.#tokenDoUtilizador(conta);
    const lidas = await this.#chamador.json<{
      payload?: { id?: number; status?: string; custom_attributes?: Record<string, unknown> }[];
    }>("GET", `/api/v1/accounts/${conta.accountId}/contacts/${contactoId}/conversations`, token, {});
    if (lidas.payload !== undefined && !Array.isArray(lidas.payload)) {
      throw new RespostaInesperadaError("/contacts/{id}/conversations", 200, "payload nao e uma lista");
    }
    const achada = (lidas.payload ?? []).find(
      (c) => typeof c.id === "number" && c.custom_attributes?.[atributo] === valor && c.status !== "resolved",
    );
    return achada === undefined ? undefined : { id: achada.id as number, status: achada.status };
  }

  /**
   * Publica o rascunho do concierge como nota privada (KAM-377, decisões D1 e D2 do fundador).
   *
   * **Uma conversa por conversa KAMBÁ**, achada pelo atributo `kambaConversationId` entre as do
   * contacto que não estão `resolved`, e aberta se não houver. **Idempotente por `draftId`**: a
   * nota leva a marca do rascunho e, se uma mensagem da conversa já a tem, não se publica outra.
   * A ordem é a do `abrirConversa`: uma conversa sem nota recupera-se na repetição seguinte, que a
   * acha pelo atributo.
   *
   * Duas publicações da mesma conversa ao mesmo tempo serializam-se na tranca do anfitrião
   * (`SQL_TRANCAR_RASCUNHO`, `hnd_servidor.ts`).
   *
   * shortcut: le so a primeira pagina das conversas do contacto e das mensagens (as mais recentes),
   * pelo que uma repeticao depois de muitas mensagens pode dar segunda nota; reve-se se o KAM-109
   * medir conversas do concierge com mais de uma pagina.
   */
  async publicarRascunho(r: {
    readonly conta: ContaDeAtendimento;
    readonly chaveDoContacto: string;
    readonly conversationId: string;
    readonly marca: string;
    readonly nota: string;
  }): Promise<string> {
    // O nome difere do `abrirConversa` de propósito: as mutações do gate 8 ancoram no texto dele.
    const { origem: fonte, contactoId } = await this.#origemDoContacto(r);
    const token = await this.#tokenDoBot(r.conta);
    const conta = `/api/v1/accounts/${r.conta.accountId}`;
    const achada = await this.#conversaDoContacto(r.conta, contactoId, ATRIBUTO_DA_CONVERSA, r.conversationId);
    let id = achada?.id;
    const estado = achada?.status;
    if (id === undefined) {
      const criada = await this.#chamador.json<{ id: number }>("POST", `${conta}/conversations`, token, {
        inbox_id: r.conta.inboxId,
        source_id: fonte,
        status: "open",
        custom_attributes: { [ATRIBUTO_DA_CONVERSA]: r.conversationId },
      });
      id = criada.id;
      // Numa caixa com *bot* a conversa nasce `pending` (ver `abrirAosAgentes`).
      await this.abrirAosAgentes(r.conta, String(id));
    } else {
      // Revisão adversarial: a repetição que acha a conversa criada sem o `pending → open`
      // (o processo caiu entre os dois) deixava a nota escondida nos «Pendentes».
      if (estado === "pending") await this.abrirAosAgentes(r.conta, String(id));
      if ((await this.mensagens(r.conta, String(id))).some((m) => m.content.includes(r.marca))) {
        return String(id);
      }
    }
    await this.nota(r.conta, String(id), r.nota);
    return String(id);
  }

  /**
   * As mensagens mais recentes de uma conversa, com o *token* do utilizador (KAM-377): a marca do
   * rascunho procura-se aqui, na publicação e na decisão. Só o `id` e o texto.
   */
  async mensagens(conta: ContaDeAtendimento, conversa: string): Promise<{ id: number; content: string }[]> {
    const token = await this.#tokenDoUtilizador(conta);
    const lidas = await this.#chamador.json<{ payload?: { id?: number; content?: string | null }[] }>(
      "GET",
      `/api/v1/accounts/${conta.accountId}/conversations/${conversa}/messages`,
      token,
      {},
    );
    return (lidas.payload ?? []).flatMap((m) =>
      typeof m.id === "number" && typeof m.content === "string" ? [{ id: m.id, content: m.content }] : [],
    );
  }

  /**
   * Espelha uma mensagem numa conversa que já existe.
   *
   * O `wamid` vai em `source_id`, que é o campo que o Chatwoot usa para
   * de-duplicar do lado dele. A nossa de-duplicação é a da fila (o `jobId` é o
   * `wamid`); esta é a segunda rede, e as duas são precisas por razões
   * diferentes — a fila protege-nos de reenviar, o `source_id` protege-nos de
   * um reenvio que a fila já esqueceu.
   *
   * **O `externalId` é um argumento**, e é a correcção do defeito: a primeira
   * versão punha o `wamid` no URL, onde vai o identificador da **conversa**.
   */
  async espelhar(
    conta: ContaDeAtendimento,
    externalId: string,
    m: MirrorMessage,
  ): Promise<void> {
    const token = await this.#tokenDoBot(conta);
    await this.#chamador.vazio(
      "POST",
      `/api/v1/accounts/${conta.accountId}/conversations/${externalId}/messages`,
      token,
      {
        content: m.texto,
        message_type: m.direccao === "entrada" ? "incoming" : "outgoing",
        source_id: m.wamid,
        content_attributes: { wa_type: m.waType },
      },
    );
  }

  /**
   * Uma nota privada na conversa, para o agente e nunca para o cliente (KAM-343): o
   * aviso de que a resposta dele não saiu porque a janela de 24 h fechou.
   */
  async nota(conta: ContaDeAtendimento, conversa: string, texto: string): Promise<void> {
    const token = await this.#tokenDoBot(conta);
    await this.#chamador.vazio(
      "POST",
      `/api/v1/accounts/${conta.accountId}/conversations/${conversa}/messages`,
      token,
      { content: texto, message_type: "outgoing", private: true },
    );
  }

  /**
   * `pending → open`, com o *token* do bot (KAM-333). O `status: "open"` da criação não
   * chega: o `Conversation#set_active_bot_conversation` do Chatwoot 4.18 põe `pending` a
   * qualquer conversa nova de uma caixa com *bot* activo (CONFIRMADO no código instalado e
   * em *staging* a 2026-12-13), e a conversa só aparecia no separador «Pendentes».
   */
  async abrirAosAgentes(conta: ContaDeAtendimento, externalId: string): Promise<void> {
    const token = await this.#tokenDoBot(conta);
    await this.#chamador.vazio(
      "POST",
      `/api/v1/accounts/${conta.accountId}/conversations/${externalId}/toggle_status`,
      token,
      { status: "open" },
    );
  }

  async fecharConversa(conta: ContaDeAtendimento, externalId: string): Promise<void> {
    const token = await this.#tokenDoBot(conta);
    await this.#chamador.vazio(
      "POST",
      `/api/v1/accounts/${conta.accountId}/conversations/${externalId}/toggle_status`,
      token,
      { status: "resolved" },
    );
  }

  /** A URL de saída configurada, para quem precise de a conferir. */
  get urlDeSaida(): string {
    return this.#urlDeSaida;
  }
}
