/**
 * O rascunho do concierge no Chatwoot e a decisão do operador (KAM-377).
 *
 * Os duplos provam que o nosso código chama o que pretendíamos chamar, não que o Chatwoot o
 * aceita (a lição do `hnd.chatwoot.test.ts`): a forma das conversas do contacto e das mensagens
 * mede-se em staging, no critério 4.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import {
  ATRIBUTO_DA_CONVERSA,
  ATRIBUTO_DO_HANDOFF,
  CAMINHO_DA_DECISAO,
  ClienteDoChatwoot,
  DecisaoIndisponivelError,
  MOTIVOS_DO_RASCUNHO,
  clienteDaDecisao,
  lerComando,
  lerNotaDoOperador,
  marcaDoRascunho,
  notaDoRascunho,
  type ContaDeAtendimento,
} from "../src/hnd/index.ts";

const CONTA: ContaDeAtendimento = { accountId: 10, inboxId: 20, botId: 30, providerUserId: 40 };
const CONVERSA = "33333333-3333-4333-8333-333333333333";
const DRAFT = "a".repeat(64);
const MARCA = marcaDoRascunho(DRAFT);

interface Pedido {
  readonly metodo: string;
  readonly caminho: string;
  readonly token: string | null;
  readonly corpo: Record<string, unknown>;
}

/** Um Chatwoot em memória: o contacto existe, e as conversas e mensagens são as que se dão. */
function chatwoot(conversas: { id: number; status: string; custom_attributes: Record<string, unknown> }[], mensagens: string[] = []) {
  const pedidos: Pedido[] = [];
  const buscar = (async (url: string, opcoes: RequestInit) => {
    const caminho = new URL(url).pathname;
    const metodo = String(opcoes.method);
    const cab = opcoes.headers as Record<string, string>;
    pedidos.push({
      metodo,
      caminho,
      token: cab["api_access_token"] ?? null,
      corpo: (opcoes.body === undefined ? {} : JSON.parse(String(opcoes.body))) as Record<string, unknown>,
    });
    const json = (corpo: unknown) => new Response(JSON.stringify(corpo), { status: 200 });
    if (metodo === "POST" && caminho.endsWith("/contacts")) {
      return json({ payload: { contact: { id: 7, contact_inboxes: [{ source_id: "src-1" }] } } });
    }
    if (metodo === "GET" && caminho.endsWith("/contacts/7/conversations")) return json({ payload: conversas });
    if (metodo === "POST" && caminho.endsWith("/accounts/10/conversations")) return json({ id: 99 });
    if (metodo === "GET" && caminho.endsWith("/messages")) return json({ payload: mensagens.map((content, id) => ({ id, content })) });
    if (metodo === "POST" && caminho.endsWith("/messages")) mensagens.push(String(JSON.parse(String(opcoes.body)).content));
    return json({});
  }) as typeof fetch;
  const cliente = new ClienteDoChatwoot({
    base: "http://cw",
    buscar,
    urlDeSaida: "http://hnd/cb",
    tokenDoBot: async () => "do-bot",
    tokenDoUtilizador: async () => "do-utilizador",
  });
  const publicar = () =>
    cliente.publicarRascunho({ conta: CONTA, chaveDoContacto: "k".repeat(64), conversationId: CONVERSA, marca: MARCA, nota: `nota ${MARCA}` });
  return { pedidos, publicar };
}

const notas = (pedidos: Pedido[]) => pedidos.filter((p) => p.metodo === "POST" && p.caminho.endsWith("/messages"));

describe("publicarRascunho (decisão D2)", () => {
  it("sem conversa do concierge, abre-a com o atributo, poe-na em open e deixa a nota privada", async () => {
    const c = chatwoot([{ id: 5, status: "open", custom_attributes: { [ATRIBUTO_DO_HANDOFF]: "h1" } }]);
    assert.equal(await c.publicar(), "99");
    const criada = c.pedidos.find((p) => p.metodo === "POST" && p.caminho.endsWith("/accounts/10/conversations"));
    assert.deepEqual(criada?.corpo["custom_attributes"], { [ATRIBUTO_DA_CONVERSA]: CONVERSA });
    assert.equal(criada?.token, "do-bot");
    assert.ok(c.pedidos.some((p) => p.caminho.endsWith("/conversations/99/toggle_status") && p.corpo["status"] === "open"));
    const [nota] = notas(c.pedidos);
    assert.equal(nota?.caminho, "/api/v1/accounts/10/conversations/99/messages");
    assert.equal(nota?.corpo["private"], true);
    assert.match(String(nota?.corpo["content"]), /\[rascunho a{64}\]/);
  });

  it("com a conversa do concierge aberta, escreve nela e nao abre outra", async () => {
    const c = chatwoot([{ id: 5, status: "open", custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } }], ["outra coisa"]);
    assert.equal(await c.publicar(), "5");
    assert.equal(c.pedidos.filter((p) => p.metodo === "POST" && p.caminho.endsWith("/accounts/10/conversations")).length, 0);
    assert.equal(notas(c.pedidos)[0]?.caminho, "/api/v1/accounts/10/conversations/5/messages");
  });

  it("idempotente por draft_id: a nota ja la esta, e nao se publica outra", async () => {
    const c = chatwoot([{ id: 5, status: "open", custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } }], [`x ${MARCA}`]);
    assert.equal(await c.publicar(), "5");
    assert.equal(notas(c.pedidos).length, 0);
  });

  it("duas publicacoes seguidas do mesmo rascunho dao uma nota (o duplo guarda as notas)", async () => {
    const c = chatwoot([{ id: 5, status: "open", custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } }]);
    await c.publicar();
    await c.publicar();
    assert.equal(notas(c.pedidos).length, 1);
  });

  it("a repeticao que acha a conversa pending abre-a aos agentes antes da nota", async () => {
    const c = chatwoot([{ id: 5, status: "pending", custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } }]);
    await c.publicar();
    const abrir = c.pedidos.findIndex((p) => p.caminho.endsWith("/conversations/5/toggle_status"));
    assert.ok(abrir >= 0 && abrir < c.pedidos.indexOf(notas(c.pedidos)[0] as Pedido));
  });

  it("uma conversa resolved nao serve: abre-se outra", async () => {
    const c = chatwoot([{ id: 5, status: "resolved", custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } }]);
    assert.equal(await c.publicar(), "99");
  });
});

describe("a nota e o comando (decisão D1)", () => {
  it("a nota leva a pergunta, o rascunho e a marca", () => {
    const nota = notaDoRascunho({ draftId: DRAFT, texto: "Custa 1500 Kz.", pergunta: "Quanto custa?" });
    assert.match(nota, /Quanto custa\?/);
    assert.match(nota, /Custa 1500 Kz\./);
    assert.ok(nota.endsWith(MARCA));
    assert.doesNotMatch(notaDoRascunho({ draftId: DRAFT, texto: "t" }), /Cliente:/);
  });

  it("le os tres comandos e recusa o resto", () => {
    assert.deepEqual(lerComando("/aprovar"), { decisao: "aprovado" });
    assert.deepEqual(lerComando("  /rejeitar tom "), { decisao: "rejeitado", motivo: "tom" });
    assert.deepEqual(lerComando("/editar preco_errado Custa 1200 Kz.\nObrigado"), {
      decisao: "editado",
      motivo: "preco_errado",
      texto: "Custa 1200 Kz.\nObrigado",
    });
    for (const invalido of ["/aprovar tom", "/rejeitar", "/rejeitar nao_existe", "/rejeitar tom e mais", "/editar tom", "/editar x texto"]) {
      assert.equal(lerComando(invalido), "invalido", invalido);
    }
    for (const nada of ["uma nota qualquer", "/aprovarx", "aprovar"]) assert.equal(lerComando(nada), null, nada);
  });

  it("os motivos sao os do AGR (paridade com maquina.MOTIVOS)", () => {
    const fonte = readFileSync(new URL("../../../services/agr/src/kamba_agr/concierge/maquina.py", import.meta.url), "utf8");
    const bloco = /MOTIVOS: Final = \(([^)]*)\)/.exec(fonte)?.[1] ?? "";
    assert.deepEqual([...bloco.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]), [...MOTIVOS_DO_RASCUNHO]);
  });
});

describe("lerNotaDoOperador", () => {
  const nota = {
    event: "message_created",
    private: true,
    message_type: "outgoing",
    content: "/aprovar",
    sender: { id: 3, type: "user" },
    conversation: { id: 5, custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA } },
  };

  it("le a nota privada de um agente na conversa do concierge", () => {
    assert.deepEqual(lerNotaDoOperador(nota), { externalId: "5", conversationId: CONVERSA, conteudo: "/aprovar", mensagemId: null });
    assert.equal(lerNotaDoOperador({ ...nota, id: 42 })?.mensagemId, 42);
  });

  it("ignora as nossas notas, as publicas e as da passagem", () => {
    assert.equal(lerNotaDoOperador({ ...nota, sender: { id: 1, type: "agent_bot" } }), null);
    assert.equal(lerNotaDoOperador({ ...nota, private: false }), null);
    assert.equal(lerNotaDoOperador({ ...nota, message_type: "incoming" }), null);
    assert.equal(
      lerNotaDoOperador({ ...nota, conversation: { id: 5, custom_attributes: { [ATRIBUTO_DA_CONVERSA]: CONVERSA, [ATRIBUTO_DO_HANDOFF]: "h" } } }),
      null,
    );
    assert.equal(lerNotaDoOperador({ ...nota, conversation: { id: 5, custom_attributes: {} } }), null);
  });
});

describe("clienteDaDecisao", () => {
  const THREAD = `11111111-1111-4111-8111-111111111111:22222222-2222-4222-8222-222222222222`;

  function agr(estado: number, corpo: unknown) {
    const pedidos: { url: string; cabecalhos: Record<string, string>; corpo: Record<string, unknown> }[] = [];
    const decidir = clienteDaDecisao({
      agr: "http://agr",
      credencial: () => "interna",
      segredoDoBot: (t) => `bot-${t.slice(0, 4)}`,
      buscar: (async (url: string, opcoes: RequestInit) => {
        pedidos.push({ url, cabecalhos: opcoes.headers as Record<string, string>, corpo: JSON.parse(String(opcoes.body)) });
        return new Response(JSON.stringify(corpo), { status: estado });
      }) as typeof fetch,
    });
    return { pedidos, decidir };
  }

  it("aprovar, editar e rejeitar levam os campos certos e os dois cabecalhos", async () => {
    const a = agr(200, { outcome: "decidido", numero_livre: false });
    await a.decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "aprovado" } });
    await a.decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "editado", motivo: "tom", texto: "Novo" } });
    await a.decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "rejeitado", motivo: "outro" } });
    assert.equal(a.pedidos[0]?.url, `http://agr${CAMINHO_DA_DECISAO}`);
    assert.deepEqual(a.pedidos[0]?.corpo, { thread_id: THREAD, draft_id: DRAFT, decisao: "aprovado" });
    assert.deepEqual(a.pedidos[1]?.corpo, { thread_id: THREAD, draft_id: DRAFT, decisao: "editado", motivo: "tom", texto: "Novo" });
    assert.deepEqual(a.pedidos[2]?.corpo, { thread_id: THREAD, draft_id: DRAFT, decisao: "rejeitado", motivo: "outro" });
    assert.equal(a.pedidos[0]?.cabecalhos["x-kamba-interno"], "interna");
    assert.equal(a.pedidos[0]?.cabecalhos["x-kamba-hnd-bot"], "bot-1111");
  });

  it("le o numero livre, o repetido e o recusado, e levanta no resto", async () => {
    assert.deepEqual(await agr(200, { outcome: "decidido", numero_livre: true }).decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "aprovado" } }), {
      desfecho: "decidido",
      numeroLivre: true,
    });
    assert.equal((await agr(200, { outcome: "repetido" }).decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "aprovado" } })).desfecho, "repetido");
    assert.equal((await agr(404, { outcome: "recusado" }).decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "aprovado" } })).desfecho, "recusado");
    for (const estado of [400, 401, 503, 500]) {
      await assert.rejects(agr(estado, {}).decidir({ threadId: THREAD, draftId: DRAFT, comando: { decisao: "aprovado" } }), DecisaoIndisponivelError);
    }
  });
});
